"""Runs against whichever Variant is currently reachable as http://app:8000."""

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
