import json
import os
import re
from pathlib import Path

import httpx
from flask import Flask, Response, request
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


def sse(data: dict, event: str | None = None) -> str:
    return (f"event: {event}\n" if event else "") + f"data: {json.dumps(data)}\n\n"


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


@app.get("/v1/chat/stream")
def chat_stream():
    try:
        query = ChatRequest.model_validate(request.args.to_dict())
    except ValidationError:
        return {"detail": "invalid request"}, 422
    docs = retrieve(query.message)
    context = "\n".join(text for _, text in docs)
    upstream_request = llm.build_request(
        "POST",
        "/v1/completions",
        json={"prompt": f"{context}\n\n{query.message}", "stream": True},
        headers={"X-Request-Id": request.headers.get("X-Request-Id", "")},
    )
    try:
        upstream = llm.send(upstream_request, stream=True)
    except httpx.HTTPError:
        return {"detail": "upstream error"}, 502
    if upstream.is_error:
        upstream.close()
        return {"detail": "upstream error"}, 502

    def events():
        try:
            for line in upstream.iter_lines():
                if not line.startswith("data: "):
                    continue
                data = json.loads(line[6:])
                if "token" in data:
                    yield sse({"token": data["token"]})
                elif data.get("done"):
                    sources = [doc_id for doc_id, _ in docs]
                    yield sse({"sources": sources, "llm_delay_ms": data["delay_ms"]}, "done")
        finally:
            upstream.close()

    return Response(events(), mimetype="text/event-stream")
