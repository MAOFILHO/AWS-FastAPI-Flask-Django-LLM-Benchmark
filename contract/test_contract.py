"""Runs against whichever Variant is currently reachable as http://app:8000."""

import json
from pathlib import Path

import httpx
import pytest
import yaml
from jsonschema import validate

SPEC = yaml.safe_load((Path(__file__).parent / "openapi.yaml").read_text())
client = httpx.Client(base_url="http://app:8000", timeout=40)


def check(response, status, path="/v1/chat", method="post"):
    assert response.status_code == status
    assert response.headers["content-type"].split(";")[0] == "application/json"
    schema = SPEC["paths"][path][method]["responses"][str(status)]["content"]["application/json"]["schema"]
    validate(response.json(), {**schema, "components": SPEC["components"]})


def test_healthz():
    check(client.get("/healthz"), 200, "/healthz", "get")


def test_chat_returns_answer_and_best_documents():
    r = client.post("/v1/chat", json={"message": "Invoices this month: payment or refunds?"})
    check(r, 200)
    assert r.json()["answer"] == "This is a canned answer from the mock model."
    assert r.json()["sources"] == ["billing", "refunds"]


def test_ties_go_to_the_earlier_document():
    r = client.post("/v1/chat", json={"message": "zzz"})
    check(r, 200)
    assert r.json()["sources"] == ["refunds", "shipping"]


def test_request_id_reaches_the_mock():
    def delay(rid):
        r = client.post("/v1/chat", json={"message": "hi"}, headers={"X-Request-Id": rid})
        check(r, 200)
        return r.json()["llm_delay_ms"]

    assert delay("seed-a") == delay("seed-a") != delay("seed-b")


def test_message_length_limit():
    check(client.post("/v1/chat", json={"message": "x" * 4000}), 200)
    check(client.post("/v1/chat", json={"message": "x" * 4001}), 422)


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b"null", b"{}", b'{"message": ""}', b'{"message": 5}', b'{"message": null}'])
def test_invalid_bodies(body):
    r = client.post("/v1/chat", content=body, headers={"Content-Type": "application/json"})
    check(r, 422)
    assert r.json() == {"detail": "invalid request"}


def test_upstream_failure():
    r = client.post("/v1/chat", json={"message": "hi"}, headers={"X-Request-Id": "mock-fail"})
    check(r, 502)
    assert r.json() == {"detail": "upstream error"}


def read_events(response):
    """Parse a server-sent event stream into (name, data) pairs."""
    events, name, data = [], "message", []
    for line in response.iter_lines():
        if line == "":
            if data:
                events.append((name, json.loads("\n".join(data))))
            name, data = "message", []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
    return events


def stream(message, request_id=None):
    headers = {"X-Request-Id": request_id} if request_id else {}
    return client.stream("GET", "/v1/chat/stream", params={"message": message}, headers=headers)


def test_stream_sends_tokens_then_done():
    with stream("Invoices this month: payment or refunds?", "stream-1") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].split(";")[0] == "text/event-stream"
        events = read_events(r)
    names = [name for name, _ in events]
    assert names[-1] == "done" and set(names[:-1]) == {"message"} and len(names) > 1
    for _, data in events[:-1]:
        validate(data, {"$ref": "#/components/schemas/Token", "components": SPEC["components"]})
    assert "".join(data["token"] for _, data in events[:-1]).startswith("This is a canned answer")
    done = events[-1][1]
    validate(done, {"$ref": "#/components/schemas/StreamDone", "components": SPEC["components"]})
    assert done["sources"] == ["billing", "refunds"]


def test_stream_forwards_request_id():
    with stream("hi", "stream-seed") as r:
        streamed = read_events(r)[-1][1]["llm_delay_ms"]
    chat = client.post("/v1/chat", json={"message": "hi"}, headers={"X-Request-Id": "stream-seed"})
    assert streamed == chat.json()["llm_delay_ms"]


@pytest.mark.parametrize("params", [{}, {"message": ""}, {"message": "x" * 4001}])
def test_stream_rejects_invalid_message(params):
    r = client.get("/v1/chat/stream", params=params)
    check(r, 422, "/v1/chat/stream", "get")
    assert r.json() == {"detail": "invalid request"}


def test_stream_reports_upstream_failure():
    r = client.get("/v1/chat/stream", params={"message": "hi"}, headers={"X-Request-Id": "mock-fail"})
    check(r, 502, "/v1/chat/stream", "get")
    assert r.json() == {"detail": "upstream error"}
