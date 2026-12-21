import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import aiohttp
import httpx
from httpx_aiohttp import AiohttpTransport
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

DOCUMENTS = [
    (doc["id"], doc["text"], set(re.findall(r"\w+", doc["text"].lower())))
    for doc in json.loads(Path(os.environ["DOCUMENTS_PATH"]).read_text())
]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    answer: str
    sources: list[str]
    llm_delay_ms: float


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(
        base_url=os.environ["LLM_URL"],
        timeout=30,
        # httpx's default pool was the bottleneck at 150 req/s; see ADR 0003.
        transport=AiohttpTransport(
            client=lambda: aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=1000)
            )
        ),
    ) as client:
        app.state.llm = client
        yield


app = FastAPI(lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": "invalid request"}, status_code=422)


def sse(data: dict, event: str | None = None) -> str:
    return (f"event: {event}\n" if event else "") + f"data: {json.dumps(data)}\n\n"


def retrieve(message: str) -> list[tuple[str, str]]:
    words = set(re.findall(r"\w+", message.lower()))
    ranked = sorted(DOCUMENTS, key=lambda doc: len(words & doc[2]), reverse=True)
    return [(doc_id, text) for doc_id, text, _ in ranked[:2]]


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/chat")
async def chat(
    body: ChatRequest,
    request: Request,
    x_request_id: Annotated[str, Header()] = "",
) -> ChatResponse:
    docs = retrieve(body.message)
    context = "\n".join(text for _, text in docs)
    try:
        reply = await request.app.state.llm.post(
            "/v1/completions",
            json={"prompt": f"{context}\n\n{body.message}"},
            headers={"X-Request-Id": x_request_id},
        )
        reply.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(502, "upstream error")
    completion = reply.json()
    return ChatResponse(
        answer=completion["text"],
        sources=[doc_id for doc_id, _ in docs],
        llm_delay_ms=completion["delay_ms"],
    )


@app.get("/v1/chat/stream")
async def chat_stream(
    message: Annotated[str, Query(min_length=1, max_length=4000)],
    request: Request,
    x_request_id: Annotated[str, Header()] = "",
) -> StreamingResponse:
    docs = retrieve(message)
    context = "\n".join(text for _, text in docs)
    llm = request.app.state.llm
    upstream_request = llm.build_request(
        "POST",
        "/v1/completions",
        json={"prompt": f"{context}\n\n{message}", "stream": True},
        headers={"X-Request-Id": x_request_id},
    )
    try:
        upstream = await llm.send(upstream_request, stream=True)
    except httpx.HTTPError:
        raise HTTPException(502, "upstream error")
    if upstream.is_error:
        await upstream.aclose()
        raise HTTPException(502, "upstream error")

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

    return StreamingResponse(events(), media_type="text/event-stream")
