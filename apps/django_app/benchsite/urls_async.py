import json
import os

import aiohttp
import httpx
from django.http import StreamingHttpResponse
from django.urls import path
from httpx_aiohttp import AiohttpTransport
from ninja import Header, Query
from ninja.errors import HttpError

from .common import ChatRequest, ChatResponse, make_api, retrieve, sse

# Django has no startup hook for ASGI, so the client is created at import. Uvicorn runs one
# event loop per worker, and the aiohttp session is created lazily inside it (ADR 0003).
llm = httpx.AsyncClient(
    base_url=os.environ["LLM_URL"],
    timeout=30,
    transport=AiohttpTransport(
        client=lambda: aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=1000))
    ),
)
api = make_api()


@api.get("/healthz")
async def healthz(request):
    return {"status": "ok"}


@api.post("/v1/chat", response=ChatResponse)
async def chat(request, body: ChatRequest, x_request_id: str = Header("")):
    docs = retrieve(body.message)
    context = "\n".join(text for _, text in docs)
    try:
        reply = await llm.post(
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
async def chat_stream(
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
        upstream = await llm.send(upstream_request, stream=True)
    except httpx.HTTPError:
        raise HttpError(502, "upstream error")
    if upstream.is_error:
        await upstream.aclose()
        raise HttpError(502, "upstream error")

    async def events():
        try:
            async for line in upstream.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = json.loads(line[6:])
                if "token" in data:
                    yield sse({"token": data["token"]})
                elif data.get("done"):
                    sources = [doc_id for doc_id, _ in docs]
                    yield sse({"sources": sources, "llm_delay_ms": data["delay_ms"]}, "done")
        finally:
            await upstream.aclose()

    return StreamingHttpResponse(events(), content_type="text/event-stream")


urlpatterns = [path("", api.urls)]
