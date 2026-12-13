"""Text PDFs -> overlapping chunks -> vectors -> local Chroma -> cited excerpts."""

import hashlib
import io
import json
import os
import re
from pathlib import Path

import chromadb

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend" / "public"
DATA = Path(os.getenv("RESOLVE_DATA", ROOT / "ai" / "data"))
DATA.mkdir(exist_ok=True, parents=True)
UPLOADS = DATA / "policies"
UPLOADS.mkdir(exist_ok=True)

passages = json.loads((PUBLIC / "policies/index.json").read_text(encoding="utf-8"))
window_rule = next(
    d for d in passages if d["file"] == "Returns.pdf" and "windowDays" in d
)
client = chromadb.PersistentClient(path=str(DATA / "vectors"))
collection = client.get_or_create_collection(
    "groq_documents_v2", metadata={"hnsw:space": "cosine"}
)


def term_vector(text):
    """Hash local terms into sparse vectors for cosine search."""
    vector = [0.0] * 4096
    for token in re.findall(r"\w+", text.lower()):
        if (
            token
            in "what which this that how when the can my you your and are does for long much is about do in of it".split()
        ):
            continue
        token = token.removesuffix("s")
        if token in ("fee", "price", "charge"):
            token = "cost"
        index = int(hashlib.sha256(token.encode()).hexdigest()[:6], 16)
        vector[index % len(vector)] += 1
    return vector


def index_pdf(name, raw):
    digest = hashlib.sha256(raw).hexdigest()
    if collection.get(where={"digest": digest}, limit=1)["ids"]:
        return False
    texts, metadata = [], []
    # The handbook generator checks each complete rule against its rendered PDF.
    # Keep that rule intact so a chunk boundary cannot separate a condition from a deadline.
    chunks = [(p["page"], p["text"]) for p in passages if p["file"] == name]
    if not chunks:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted or len(reader.pages) > 30:
            raise ValueError("Use an unlocked PDF with at most 30 pages.")
        splitter = RecursiveCharacterTextSplitter(chunk_size=400, chunk_overlap=55)
        for i, page in enumerate(reader.pages, 1):
            chunks.extend(
                (i, text) for text in splitter.split_text(page.extract_text() or "")
            )
    for page_number, text in chunks:
        texts.append(text)
        metadata.append({"file": name, "page": page_number, "digest": digest})
    if not texts or len(texts) > 180:
        raise ValueError("Use a shorter PDF with selectable text.")
    vectors = [term_vector(name[:-4] + " " + t) for t in texts]
    # Replace the stale version when a bundled PDF is updated.
    collection.delete(where={"file": name})
    collection.upsert(
        ids=[f"{digest}-{i}" for i in range(len(texts))],
        documents=texts,
        metadatas=metadata,
        embeddings=vectors,
    )
    return True


def files():
    return sorted((PUBLIC / "policies").glob("*.pdf")) + sorted(UPLOADS.glob("*.pdf"))


def retrieve(query):
    vector = term_vector(query)
    hits = collection.query(query_embeddings=[vector], n_results=3)
    return [
        {"file": meta["file"], "page": meta["page"], "text": text}
        for meta, text, distance in zip(
            hits["metadatas"][0], hits["documents"][0], hits["distances"][0]
        )
        if distance < 0.9999
    ]
