# LLM Backend Benchmark

When a backend spends most of each request waiting on an LLM, does the **concurrency model** matter more than the **web framework**?

> **Status: first slice.** Two of six Variants and one of three scenarios exist. There are no Published Runs yet, so no numbers here should be quoted.

Terms such as Variant, Added Latency and Capacity are defined in [GLOSSARY.md](GLOSSARY.md). Design decisions are in [docs/adr](docs/adr).

## What exists

| Variant | Framework | Concurrency model | Server |
|---|---|---|---|
| `fastapi-eventloop` | FastAPI | event loop | Uvicorn, 2 workers |
| `flask-threads` | Flask | threads | Gunicorn gthread, 2 workers × 40 threads |

Each gets 2 CPUs. Both satisfy [contract/openapi.yaml](contract/openapi.yaml) and call the same seeded Mock LLM, whose delays are log-normal (median 800 ms, p99 6 s, capped at 15 s).

A run passes when p95 Added Latency is at most 250 ms and errors are at most 0.1%. Requests k6 could not start count as errors.

## Run it

Needs Docker with Compose, and Python 3.11+.

```sh
# Contract tests, for one Variant at a time
docker compose --profile '*' up -d --build flask-threads
docker compose --profile test run --rm --no-deps contract-tests
docker compose --profile '*' down

# Benchmark (about 2.5 minutes per Variant and rate)
python3 bench/run.py --variants mock --rates 1000    # check the load generator first
python3 bench/run.py --variants fastapi-eventloop flask-threads

# Chart
python3 -m venv .venv && .venv/bin/pip install -r bench/requirements.txt
.venv/bin/python bench/chart.py results/dev
```

## Deliberate settings

- **Two processes for everyone.** Gunicorn's docs suggest 2 × cores + 1; equal counts keep the concurrency model as the main difference.
- **40 threads per worker**, matching FastAPI's default thread pool. Set `THREADS` to change it.
- **1,000 `httpx` connections per worker.** The default of 100 would silently throttle event loop Variants.

## Finding: the default HTTP client is the bottleneck

With plain `httpx`, `fastapi-eventloop` uses both CPUs and fails at 150 requests/s because httpx's connection pool rescans every open connection on each request. The app now uses the `httpx-aiohttp` transport, which keeps the `httpx` API (see [ADR 0003](docs/adr/0003-aiohttp-transport-for-async-variants.md)).

## Not tested

Databases, real retrieval (documents are a small in-memory list), parallel LLM calls, MCP, Django REST Framework and Granian.

## AI assistance

The code was written with Claude Code. The hypothesis, methodology and conclusions are the author's.
