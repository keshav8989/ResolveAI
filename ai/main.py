"""Run from ai/ with uvicorn main:app. Single-user local interview sandbox."""

import base64
import io
import re
from contextlib import asynccontextmanager
from threading import Lock
import os
from uuid import UUID
from typing import Literal
from langgraph.types import Command

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi import Header
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

load_dotenv()
import rag
from agent import graph, TRACK, compare_photo, likely_match

dist = rag.ROOT / "frontend" / "dist"
lock = Lock()


@asynccontextmanager
async def lifespan(app):
    for path in rag.files():
        rag.index_pdf(path.name, path.read_bytes())
    yield


app = FastAPI(lifespan=lifespan)


class Request(BaseModel):
    thread: UUID
    question: str = Field(default="", max_length=1500)
    photo: str = Field(default="", max_length=4000000)


class Decision(BaseModel):
    thread: UUID
    interruptId: str = Field(min_length=1, max_length=100)
    orderId: str = Field(min_length=1, max_length=40)
    decision: Literal["confirm", "cancel", "photo"]
    photo: str = Field(default="", max_length=4000000)


def response(state, pause=None):
    result = {
        k: state.get(k) for k in ("answer", "order", "trace", "sources", "evidence")
    }
    if pause:
        result["pending"] = {**pause.value, "interruptId": pause.id}
        result["trace"] = result["trace"] + [
            "LangGraph paused · waiting for your decision"
            if pause.value.get("stage") == "confirm"
            else "LangGraph paused · photo required"
        ]
    return result


@app.post("/api/decision")
def decide(req: Decision, x_groq_key: str = Header(default="")):
    cfg = {"configurable": {"thread_id": str(req.thread)}}
    with lock:
        state = graph.get_state(cfg)
        pause = next(iter(state.interrupts), None)
        if (
            not pause
            or pause.id != req.interruptId
            or pause.value["orderId"] != req.orderId
        ):
            raise HTTPException(
                409,
                "This confirmation is no longer active. Open a new chat to check the order.",
            )
        stage = pause.value.get("stage", "photo")
        choice = req.decision
        if choice == "photo":
            if stage != "photo" or not req.photo:
                raise HTTPException(400, "Attach a clear photo of this product first.")
            key = os.getenv("GROQ_API_KEY") or x_groq_key.strip()
            if not key:
                raise HTTPException(401, "Add a Groq key to check this photo.")
            photo = jpeg(req.photo)
            try:
                report = compare_photo(state.values["order"], photo, key)
            except Exception:
                raise HTTPException(
                    502,
                    "Photo check failed. Check the Groq key and vision access, then retry.",
                )
            if not likely_match(report):
                raise HTTPException(
                    422,
                    "The photo could not be matched to this item. Try a clear view of the full product.",
                )
            choice = {"report": report}
        elif choice == "confirm" and stage != "confirm":
            raise HTTPException(409, "A matching product photo is required before Yes.")
        result = graph.invoke(Command(resume=choice), cfg)
        return response(result, next(iter(result.get("__interrupt__", ())), None))


def jpeg(raw):
    try:
        with Image.open(io.BytesIO(base64.b64decode(raw, validate=True))) as picture:
            if picture.width * picture.height > 16000000 or picture.format not in [
                "JPEG",
                "PNG",
                "WEBP",
            ]:
                raise ValueError()
            picture.thumbnail((1200, 1200))
            out = io.BytesIO()
            ImageOps.exif_transpose(picture).convert("RGB").save(out, "JPEG")
            return base64.b64encode(out.getvalue()).decode()
    except Exception:
        raise HTTPException(400, "Choose a smaller, valid product image.")


@app.get("/api/info")
def info():
    return {
        "online": bool(os.getenv("GROQ_API_KEY")),
        "files": [p.name for p in rag.files()],
    }


@app.post("/api/documents")
def upload(file: UploadFile):
    name = file.filename or ""
    if not re.fullmatch(r"[\w -][\w .()-]{0,90}\.pdf", name, re.I):
        raise HTTPException(400, "Use a short filename ending in .pdf.")
    name = name[:-4] + ".pdf"
    raw = file.file.read(5000001)
    if len(raw) > 5000000:
        raise HTTPException(400, "PDF exceeds 5 MB.")
    with lock:
        if name.lower() in [p.name.lower() for p in rag.files()]:
            raise HTTPException(409, "Filename already in use.")
        try:
            if not rag.index_pdf(name, raw):
                raise HTTPException(409, "This document is already indexed.")
        except HTTPException:
            raise
        except ValueError as e:
            raise HTTPException(
                400, str(e)[:120] if str(e).startswith("Use ") else "Invalid PDF."
            )
        except Exception:
            raise HTTPException(
                400, "Indexing failed. Check that this is a readable text PDF."
            )
        (rag.UPLOADS / name).write_bytes(raw)
    return info()


@app.post("/api/chat")
def chat(req: Request, x_groq_key: str = Header(default="")):
    question = req.question.strip()
    if not question:
        raise HTTPException(400, "Enter a question.")
    key = os.getenv("GROQ_API_KEY") or x_groq_key.strip()
    if not key and (req.photo or not TRACK.fullmatch(question)):
        raise HTTPException(401, "Add your Groq API key in Model settings.")
    cfg = {"configurable": {"thread_id": str(req.thread)}}
    context = {"groq_key": key, "photo": jpeg(req.photo) if req.photo else ""}
    with lock:
        try:
            current = graph.get_state(cfg)
            if current.interrupts:
                return response(current.values, current.interrupts[0])
            result = graph.invoke({"question": question}, cfg, context=context)
        except Exception as err:
            if getattr(err, "status_code", 0) == 401:
                raise HTTPException(
                    401, "Groq rejected the key. Replace it in Model settings."
                )
            if getattr(err, "status_code", 0) == 429:
                raise HTTPException(
                    429, "Groq rate limit reached. Wait a moment and retry."
                )
            raise HTTPException(
                502, "Groq request failed. Check your key, connection and model access."
            )
    return response(result, next(iter(result.get("__interrupt__", ())), None))


@app.get("/")
def home():
    if not (dist / "index.html").exists():
        return HTMLResponse("Build frontend first with npm run build.", 503)
    return HTMLResponse(
        (dist / "index.html")
        .read_text(encoding="utf-8")
        .replace('<html lang="en"', '<html lang="en" data-api="true"')
    )


app.mount("/policies-extra", StaticFiles(directory=rag.UPLOADS))
app.mount("/", StaticFiles(directory=dist, check_dir=False))
