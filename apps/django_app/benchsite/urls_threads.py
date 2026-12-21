import json
import os

import httpx
from django.http import StreamingHttpResponse
from django.urls import path
from ninja import Header, Query
from ninja.errors import HttpError

from .common import ChatRequest, ChatResponse, make_api, retrieve, sse

# Gunicorn imports this module in each worker, so every process has its own client.
llm = httpx.Client(
    base_url=os.environ["LLM_URL"],
    timeout=30,
    limits=httpx.Limits(max_connections=1000, max_keepalive_connections=1000),
)
api = make_api()


@api.get("/healthz")
def healthz(request):
    return {"status": "ok"}


@api.post("/v1/chat", response=ChatResponse)
def chat(request, body: ChatRequest, x_request_id: str = Header("")):
    docs = retrieve(body.message)
    context = "\n".join(text for _, text in docs)
    try:
        reply = llm.post(
            "/v1/completions",
            json={"prompt": f"{context}\n\n{body.message}"},
            headers={"X-Request-Id": x_request_id},
        )
        reply.raise_for_status()
    except httpx.HTTPError:
        raise HttpError(502, "upstream error")
    completion = reply.json()
    return {
        "answer": completion["text"],
        "sources": [doc_id for doc_id, _ in docs],
        "llm_delay_ms": completion["delay_ms"],
    }


@api.get("/v1/chat/stream")
def chat_stream(
    request,
    message: str = Query(..., min_length=1, max_length=4000),
    x_request_id: str = Header(""),
):
    docs = retrieve(message)
    context = "\n".join(text for _, text in docs)
    upstream_request = llm.build_request(
        "POST",
        "/v1/completions",
        json={"prompt": f"{context}\n\n{message}", "stream": True},
        headers={"X-Request-Id": x_request_id},
    )
    try:
        upstream = llm.send(upstream_request, stream=True)
    except httpx.HTTPError:
        raise HttpError(502, "upstream error")
    if upstream.is_error:
        upstream.close()
        raise HttpError(502, "upstream error")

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

    return StreamingHttpResponse(events(), content_type="text/event-stream")


urlpatterns = [path("", api.urls)]
