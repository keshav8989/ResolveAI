"""Support graph. Only an exact order lookup can run without Groq."""

import base64
import json
import os
import re
import sqlite3
from typing import TypedDict
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from langgraph.graph import StateGraph, START, END
from rag import DATA, PUBLIC, retrieve, window_rule

prompts = json.loads((PUBLIC.parent / "prompts.json").read_text(encoding="utf-8"))
TRACK = re.compile(r"track (ord[- ]?\d+|it)[.!]?", re.I)
RETURN = re.compile(
    r"(?:please )?(?:(?:return|refund) (?:ord[- ]?\d+|it|this(?: (?:item|order|product))?)|(?:start|initiate|request) (?:a |the |my )?return(?: (?:for )?(?:ord[- ]?\d+|it|this))?)[.!]?",
    re.I,
)

IDENTIFY = re.compile(
    r"(what|which) (product|item) (is (this|it|that|ord[- ]?\d+)|did i (buy|order))[?.!]?",
    re.I,
)
CHECK_WINDOW = re.compile(
    r"(can (i|we) (still )?return (this|it|that|ord[- ]?\d+)( (item|product|order))?|is (it|this|ord[- ]?\d+) (still )?(returnable|eligible for (a )?return))[?.!]?",
    re.I,
)
db = sqlite3.connect(DATA / "groq-store.sqlite", check_same_thread=False)
db.execute(
    "CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,name,image,price,days,requested DEFAULT 0)"
)
db.executemany(
    "INSERT OR IGNORE INTO orders(id,name,image,price,days) VALUES (?,?,?,?,?)",
    json.loads((PUBLIC / "orders.json").read_text(encoding="utf-8")),
)
db.commit()


class State(TypedDict, total=False):
    question: str
    history: list
    oid: str
    action: str
    query: str
    order: list
    answer: str
    sources: list
    evidence: str
    trace: list
    pending: bool


def ask(key, task, content):
    if not key:
        raise PermissionError("Groq API key required")
    vision = task == "vision"
    model = ChatGroq(
        api_key=key,
        model=os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
        if vision
        else os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        max_retries=0,
        timeout=25,
        temperature=0.2,
        **({} if vision else {"reasoning_effort": "low"}),
    )
    if task == "router":
        model = model.bind(response_format={"type": "json_object"})
    reply = model.invoke(
        [
            SystemMessage(content=prompts[task]),
            HumanMessage(content=content if vision else json.dumps(content)),
        ]
    )
    if not reply.text.strip():
        raise ValueError("Empty model reply")
    return reply.text.strip()


def route(s, runtime: Runtime):
    q = s["question"]
    oid = re.search(r"\bORD[- ]?(\d+)\b", q, re.I)
    history = s.get("history", [])
    trace = ["Conversation restored" if history else "New conversation"]
    opts = runtime.context
    query = q
    register = RETURN.fullmatch(q)
    if opts.get("photo"):
        action = "refund" if register else "photo"
    elif TRACK.fullmatch(q):
        action = "track"
    else:
        result = json.loads(
            ask(
                opts["groq_key"],
                "router",
                {"history": [t[0] for t in history[-4:]], "question": q},
            )
        )
        # Groq can only choose read-only actions. Registration requires an explicit command.
        if register:
            action = "refund"
        elif IDENTIFY.fullmatch(q):
            action = "track"
        elif CHECK_WINDOW.fullmatch(q) or result.get("action") == "eligibility":
            action = "eligibility"
        elif result.get("action") == "track" and not re.search(
            r"policy|refund|warranty|return|cost|fee|how long", q, re.I
        ):
            action = "track"
        else:
            action = "policy"
        query = q + " " + str(result.get("query", ""))
        trace.append("Groq routing · " + action)
    return dict(
        oid="ORD" + oid[1] if oid else s.get("oid", ""),
        history=history,
        trace=trace,
        pending=False,
        query=query,
        action=action,
        order=[],
        sources=[],
        answer="",
        evidence="",
    )


def compare_photo(order, photo, key, question="Compare this return photo."):
    _, name, image, _, _ = order
    ref = base64.b64encode(
        (PUBLIC / "products" / (image + ".jpg")).read_bytes()
    ).decode()
    parts = [{"type": "text", "text": "Catalog item: " + name + ". " + question}]
    parts.extend(
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}
        for img in [ref, photo]
    )
    return ask(key, "vision", parts)


def likely_match(report):
    return bool(re.match(r"^likely match(?:[.:,!\s–—-]|$)", report.strip(), re.I))


def lookup(s, runtime: Runtime):
    row = db.execute(
        "SELECT id,name,image,price,days FROM orders WHERE id=?", (s["oid"],)
    ).fetchone()
    trace = s["trace"] + ["Order lookup"]
    if not row:
        return dict(
            answer="Choose an order or include its ID, for example ORD102.",
            trace=trace,
            oid="",
        )
    oid, name, image, _, days = row
    unit = "day" if abs(days) == 1 else "days"
    status = f"due in {-days} {unit}" if days < 0 else f"delivered {days} {unit} ago"
    opts = runtime.context
    evidence = ""
    if opts.get("photo") and s["action"] == "photo":
        evidence = compare_photo(row, opts["photo"], opts["groq_key"], s["question"])
        trace.append("Groq Vision compared two photos")
    return dict(
        answer=f"{oid} · {name} — {status}.",
        order=list(row),
        trace=trace,
        evidence=evidence,
    )


def search(s):
    docs = retrieve(s["query"])
    return dict(
        sources=docs, trace=s["trace"] + [f"Chroma retrieved {len(docs)} passages"]
    )


def respond(s, runtime: Runtime):
    passages = [
        [i, d["file"], d["page"], d["text"]] for i, d in enumerate(s["sources"], 1)
    ]
    answer = ask(
        runtime.context["groq_key"],
        "answer",
        dict(
            history=[t[0] for t in s["history"][-4:]],
            question=s["question"],
            passages=passages,
        ),
    )
    return dict(answer=answer, trace=s["trace"] + ["Groq generated the answer"])


def return_window(s):
    """Check eligibility without changing the order."""
    pending = False
    oid, _, _, _, days = s["order"]
    limit = window_rule["windowDays"]
    left = limit - days
    status = (
        "Delivered today."
        if days == 0
        else f"Delivered {days} {'day' if days == 1 else 'days'} ago."
    )
    if days < 0:
        answer = f"{oid} is still in transit. You can request a return after delivery."
    elif left < 0:
        answer = f"{status} The {limit}-day return window has closed."
    else:
        result = f"{oid} is within the {limit}-day return window."
        if db.execute("SELECT requested FROM orders WHERE id=?", (oid,)).fetchone()[0]:
            result = f"A mock return already exists for {oid}."
        elif s["action"] == "refund":
            pending = True
            result = f"{oid} is eligible for a return."
        remaining = (
            "Today is the last eligible day."
            if left == 0
            else f"{left} {'day' if left == 1 else 'days'} left in the {limit}-day window."
        )
        answer = f"{result} {status} {remaining}"
    return dict(
        pending=pending,
        answer=answer + " [1]",
        sources=[window_rule],
        trace=s["trace"] + ["Checked Returns.pdf against the delivery record", answer],
    )


def confirm_return(s):
    """First pause. Only a validated comparison result enters the checkpoint."""
    oid, name, _, price, _ = s["order"]
    proof = interrupt(
        {"stage": "photo", "orderId": oid, "product": name, "amount": price}
    )
    if proof == "cancel":
        return dict(
            pending=False,
            answer=f"Cancelled. No new return was registered for {oid}.",
            sources=[],
            trace=s["trace"] + ["LangGraph resumed · cancelled before photo"],
        )
    if not isinstance(proof, dict) or not likely_match(proof.get("report", "")):
        raise ValueError("A matching product photo is required.")
    return dict(
        evidence=proof["report"],
        trace=s["trace"] + ["Groq Vision compared the return photo with the catalog"],
    )


def finalize_return(s):
    """Second pause. No write until the customer explicitly chooses Yes."""
    oid, name, _, price, _ = s["order"]
    if not likely_match(s["evidence"]):
        raise ValueError("A matching product photo is required.")
    decision = interrupt(
        {"stage": "confirm", "orderId": oid, "product": name, "amount": price}
    )
    if decision == "cancel":
        answer = f"Cancelled. No new return was registered for {oid}."
    elif decision == "confirm":
        # Check the latest record too, in case a second chat already confirmed.
        with db:
            changed = db.execute(
                "UPDATE orders SET requested=1 WHERE id=? AND requested=0 AND days BETWEEN 0 AND ? AND price=? AND name=?",
                (oid, window_rule["windowDays"], price, name),
            ).rowcount
        row = db.execute("SELECT requested FROM orders WHERE id=?", (oid,)).fetchone()
        if changed:
            answer = f"OK, we’ll process your return for {oid} ({name}). This is a demo request."
        elif row and row[0]:
            answer = f"A mock return already exists for {oid}."
        else:
            answer = f"The order changed. Check {oid} again before starting a return."
    else:
        raise ValueError("Unknown return decision")
    return dict(
        pending=False,
        answer=answer,
        sources=[],
        trace=s["trace"] + ["LangGraph resumed · " + decision, answer],
    )


def remember(s):
    return {
        "history": (
            s["history"] + [[s["question"], s["answer"] + " " + s["evidence"]]]
        )[-8:]
    }


builder = StateGraph(State)
for node in (
    route,
    lookup,
    search,
    respond,
    return_window,
    confirm_return,
    finalize_return,
    remember,
):
    builder.add_node(node)
builder.add_edge(START, "route")
builder.add_conditional_edges(
    "route", lambda s: "search" if s["action"] == "policy" else "lookup"
)
builder.add_conditional_edges(
    "lookup",
    lambda s: (
        "return_window"
        if s["action"] in ("refund", "eligibility") and s["order"]
        else "remember"
    ),
)
builder.add_edge("search", "respond")
builder.add_edge("respond", "remember")
builder.add_conditional_edges(
    "return_window", lambda s: "confirm_return" if s["pending"] else "remember"
)
builder.add_conditional_edges(
    "confirm_return", lambda s: "finalize_return" if s["pending"] else "remember"
)
builder.add_edge("finalize_return", "remember")
builder.add_edge("remember", END)
graph = builder.compile(
    checkpointer=SqliteSaver(
        sqlite3.connect(DATA / "groq-memory.sqlite", check_same_thread=False)
    )
)
