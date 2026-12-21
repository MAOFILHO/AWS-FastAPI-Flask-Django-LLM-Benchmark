import json
import os
import re
from pathlib import Path

from ninja import NinjaAPI, Schema
from ninja.errors import HttpError, ValidationError
from pydantic import Field

DOCUMENTS = [
    (doc["id"], doc["text"], set(re.findall(r"\w+", doc["text"].lower())))
    for doc in json.loads(Path(os.environ["DOCUMENTS_PATH"]).read_text())
]


class ChatRequest(Schema):
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(Schema):
    answer: str
    sources: list[str]
    llm_delay_ms: float


def sse(data: dict, event: str | None = None) -> str:
    return (f"event: {event}\n" if event else "") + f"data: {json.dumps(data)}\n\n"


def retrieve(message: str) -> list[tuple[str, str]]:
    words = set(re.findall(r"\w+", message.lower()))
    ranked = sorted(DOCUMENTS, key=lambda doc: len(words & doc[2]), reverse=True)
    return [(doc_id, text) for doc_id, text, _ in ranked[:2]]


def make_api() -> NinjaAPI:
    api = NinjaAPI(docs_url=None)

    @api.exception_handler(ValidationError)
    def invalid_request(request, exc):
        return api.create_response(request, {"detail": "invalid request"}, status=422)

    @api.exception_handler(HttpError)
    def http_error(request, exc):
        # Ninja answers unparseable JSON with 400; the Contract treats it like any invalid body.
        if exc.status_code == 400:
            return invalid_request(request, exc)
        return api.create_response(request, {"detail": str(exc)}, status=exc.status_code)

    return api
