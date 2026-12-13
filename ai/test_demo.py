"""Local integration checks. No Groq account or network access required."""

import base64
import json
import os
from tempfile import mkdtemp
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

os.environ["RESOLVE_DATA"] = mkdtemp()
os.environ["GROQ_API_KEY"] = ""
from main import app, jpeg, rag

thread = str(uuid4())
key = "gsk_mock_only_secret_for_checkpoint_test"
image = base64.b64encode((rag.PUBLIC / "products/runner.jpg").read_bytes()).decode()
calls = []
verdict = "Mismatch. Shoes and headphones."


def fake(secret, task, payload):
    assert secret == key
    calls.append(task)
    if task == "router":
        return json.dumps(dict(action="policy", query=payload["question"]))
    if task == "vision":
        assert len(payload) == 3 and all(m["type"] == "image_url" for m in payload[1:])
        return verdict
    assert payload["passages"]
    return "Test answer [1]."


with TestClient(app) as client:

    def turn(q, authenticated=True, photo="", tid=thread, status=200):
        resp = client.post(
            "/api/chat",
            json={"thread": tid, "question": q, "photo": photo},
            headers={"X-Groq-Key": key} if authenticated else {},
        )
        assert resp.status_code == status, resp.text
        return resp.json()

    def decide(pending, decision, tid=thread, status=200, photo="", authenticated=True):
        data = dict(
            thread=tid,
            interruptId=pending["interruptId"],
            orderId=pending["orderId"],
            decision=decision,
            photo=photo,
        )
        resp = client.post(
            "/api/decision",
            json=data,
            headers={"X-Groq-Key": key}
            if authenticated and decision == "photo"
            else {},
        )
        assert resp.status_code == status, resp.text
        return resp.json()

    for question in (
        "Return ORD102",
        "What does the warranty cover?",
        "Track ORD102 and explain shipping fees",
    ):
        turn(question, False, status=401)
    turn("Track ORD102", False, image, status=401)
    assert "headphones" in turn("Track ORD102", False)["answer"]
    assert "ORD102" in turn("Track it", False)["answer"]
    assert not turn("Track it", False, tid=str(uuid4()))["order"]
    with patch("agent.ask", side_effect=RuntimeError("offline")):
        turn("Return ORD102", status=502)
    with patch("agent.ask", side_effect=fake):
        res = turn("What is the return window?")
        assert res["sources"][0]["file"] == "Returns.pdf"
        assert calls == ["router", "answer"]
        for source in rag.passages:
            assert "June" not in source["text"]
        assert rag.collection.count() == 24
        identity = turn("which product is this")
        assert "Studio headphones" in identity["answer"] and not identity["sources"]
        before = calls.count("answer")
        check = turn("Can I return it?")
        assert "2 days left" in check["answer"] and "registered" not in check["answer"]
        assert check["sources"] == [rag.window_rule]
        assert "Mismatch" in turn("Check my photo", photo=image)["evidence"]
        res = turn("return it")
        from agent import db

        def registered(oid):
            return db.execute(
                "SELECT requested FROM orders WHERE id=?", (oid,)
            ).fetchone()[0]

        assert not registered("ORD102") and "2 days left" in res["answer"]
        pause = res["pending"]
        assert pause["orderId"] == "ORD102"
        assert turn("yes")["pending"] == pause and not registered("ORD102")
        decide(pause, "confirm", tid=str(uuid4()), status=409)
        decide({**pause, "orderId": "ORD110"}, "confirm", status=409)
        decide(pause, "maybe", status=422)
        assert "Cancelled" in decide(pause, "cancel")["answer"] and not registered(
            "ORD102"
        )
        decide(pause, "confirm", status=409)
        pause2 = turn("start the return")["pending"]
        assert pause2["interruptId"] != pause["interruptId"]
        decide(pause, "confirm", status=409)
        assert pause2["stage"] == "photo"
        decide(pause2, "confirm", status=409)
        decide(pause2, "photo", status=400)
        decide(pause2, "photo", photo="garbage", status=400)
        decide(pause2, "photo", photo=image, authenticated=False, status=401)
        decide(pause2, "photo", photo=image, status=422)
        verdict = "Unclear. Photo too dark."
        decide(pause2, "photo", photo=image, status=422)
        with patch("agent.ask", side_effect=RuntimeError("offline")):
            decide(pause2, "photo", photo=image, status=502)
        assert not registered("ORD102")
        verdict = "Likely match. Both show the same model."

        def proof(card, tid=thread):
            result = decide(card, "photo", tid, photo=image)
            assert result["pending"]["stage"] == "confirm"
            assert result["pending"]["interruptId"] != card["interruptId"]
            return result["pending"]

        confirmation = proof(pause2)
        assert not registered("ORD102")
        decide(pause2, "confirm", status=409)
        decide(confirmation, "photo", status=400, photo=image)
        assert "Cancelled" in decide(confirmation, "cancel")["answer"]
        assert not registered("ORD102")
        next_card = proof(turn("return it")["pending"])
        assert "we’ll process your return for ORD102" in decide(next_card, "confirm")[
            "answer"
        ] and registered("ORD102")
        print(
            "Missing, invalid, mismatched, unclear and failed photo checks blocked. Two pauses verified."
        )
        decide(pause2, "confirm", status=409)
        assert "already exists" in turn("Return ORD102")["answer"]
        assert calls.count("answer") == before
        turn("Track ORD110", False)
        a = turn("return it")
        assert "5 days left" in a["answer"] and a["pending"]["amount"] == 21999
        tid2 = str(uuid4())
        b = turn("return ORD110", tid=tid2)
        assert not registered("ORD110")
        a["pending"] = proof(a["pending"])
        b["pending"] = proof(b["pending"], tid2)
        n = len(calls)
        assert (
            "we’ll process your return for ORD110"
            in decide(a["pending"], "confirm")["answer"]
        )
        assert "already exists" in decide(b["pending"], "confirm", tid2)["answer"]
        assert n == len(calls)
        print(
            "Interrupt, cancel, retry, replay, cross-thread and duplicate checks passed."
        )
        for days, message in [
            (0, "Delivered today."),
            (6, "1 day left"),
            (7, "last eligible day"),
            (8, "closed"),
            (-1, "in transit"),
        ]:
            with db:
                db.execute(
                    "UPDATE orders SET days=?,requested=0 WHERE id='ORD104'", (days,)
                )
            res = turn("Return ORD104")
            assert message in res["answer"] and res["sources"] == [rag.window_rule]
            assert not registered("ORD104")
            if 0 <= days <= 7:
                decide(proof(res["pending"]), "confirm")
            else:
                assert "pending" not in res
            stored = db.execute(
                "SELECT requested FROM orders WHERE id='ORD104'"
            ).fetchone()[0]
            assert stored == int(0 <= days <= 7)
        turn("Track ORD102", False)
        print(
            "Return days, product lookup, single citation and no side effects on questions passed."
        )
        assert "already exists" in turn("Refund it")["answer"]
        assert "closed" in turn("Return ORD101")["answer"]
        assert "in transit" in turn("Return ORD103")["answer"]
        print("Policy, memory, vision and mock returns passed.")
    sample = (rag.PUBLIC / "policies/Shipping.pdf").read_bytes()
    assert (
        client.post(
            "/api/documents", files={"file": ("duplicate.pdf", sample)}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/documents", files={"file": ("bad.pdf", b"invalid")}
        ).status_code
        == 400
    )
    for f in rag.DATA.glob("groq-*.sqlite*"):
        content = f.read_bytes()
        assert (
            key.encode() not in content and jpeg(image)[50:250].encode() not in content
        )
    print("Key gate, failed calls, PDF checks and checkpoint privacy passed.")
