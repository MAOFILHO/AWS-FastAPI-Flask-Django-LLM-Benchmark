import os

import httpx
from django.urls import path
from ninja import Header
from ninja.errors import HttpError

from .common import ChatRequest, ChatResponse, make_api, retrieve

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


urlpatterns = [path("", api.urls)]
