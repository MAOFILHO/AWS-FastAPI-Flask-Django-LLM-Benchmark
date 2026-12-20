import json
import os
import re
from pathlib import Path

import httpx
from flask import Flask, request
from pydantic import BaseModel, Field, ValidationError

DOCUMENTS = [
    (doc["id"], doc["text"], set(re.findall(r"\w+", doc["text"].lower())))
    for doc in json.loads(Path(os.environ["DOCUMENTS_PATH"]).read_text())
]

app = Flask(__name__)

# Gunicorn imports this module in each worker, so every process has its own client.
llm = httpx.Client(
    base_url=os.environ["LLM_URL"],
    timeout=30,
    limits=httpx.Limits(max_connections=1000, max_keepalive_connections=1000),
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


def retrieve(message: str) -> list[tuple[str, str]]:
    words = set(re.findall(r"\w+", message.lower()))
    ranked = sorted(DOCUMENTS, key=lambda doc: len(words & doc[2]), reverse=True)
    return [(doc_id, text) for doc_id, text, _ in ranked[:2]]


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/v1/chat")
def chat():
    try:
        body = ChatRequest.model_validate(request.get_json(silent=True))
    except ValidationError:
        return {"detail": "invalid request"}, 422
    docs = retrieve(body.message)
    context = "\n".join(text for _, text in docs)
    try:
        reply = llm.post(
            "/v1/completions",
            json={"prompt": f"{context}\n\n{body.message}"},
            headers={"X-Request-Id": request.headers.get("X-Request-Id", "")},
        )
        reply.raise_for_status()
    except httpx.HTTPError:
        return {"detail": "upstream error"}, 502
    completion = reply.json()
    return {
        "answer": completion["text"],
        "sources": [doc_id for doc_id, _ in docs],
        "llm_delay_ms": completion["delay_ms"],
    }
