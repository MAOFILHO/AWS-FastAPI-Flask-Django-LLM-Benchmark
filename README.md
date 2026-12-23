# FastAPI vs Flask vs Django: LLM Backend Benchmark

[![Checks](https://github.com/MAOFILHO/AWS-FastAPI-Flask-Django-LLM-Benchmark/actions/workflows/checks.yml/badge.svg)](https://github.com/MAOFILHO/AWS-FastAPI-Flask-Django-LLM-Benchmark/actions/workflows/checks.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE) [![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)](apps/fastapi_app/Dockerfile) [![FastAPI 0.168.3](https://img.shields.io/badge/FastAPI-0.168.3-009688?logo=fastapi&logoColor=white)](apps/fastapi_app/requirements.txt) [![Django 6.1.4](https://img.shields.io/badge/Django-6.1.4-092E20?logo=django&logoColor=white)](apps/django_app/requirements.txt) [![Flask 3.1.3](https://img.shields.io/badge/Flask-3.1.3-000000?logo=flask&logoColor=white)](apps/flask_app/requirements.txt) [![AWS EC2 c7g](https://img.shields.io/badge/AWS_EC2-c7g-FF9900)](#results) [![AWS CloudFormation IaC](https://img.shields.io/badge/AWS_CloudFormation-IaC-FF9900)](cloud/stack.yaml)

When a backend spends most of each request waiting on an LLM, does the **concurrency model**
matter more than the **web framework**?

This project compares **6 backend Variants** (3 frameworks × their concurrency models) against
the **same API contract, the same seeded Mock LLM and the same load**, judging every Variant
by one pass rule. Each Variant gets the same resources: 2 CPUs and 2 worker processes.

> **Status: first Published Run complete** (21 Dec 2026). See [Results](#results).

Terms such as Variant, Added Latency and Capacity are defined in [GLOSSARY.md](GLOSSARY.md).
Design decisions are in [docs/adr](docs/adr).

## Variants Compared

| # | Variant | Framework | Concurrency model | Server |
|---|---------|-----------|-------------------|--------|
| 1 | `fastapi-eventloop` | FastAPI | event loop | Uvicorn, 2 workers |
| 2 | `fastapi-threads` | FastAPI | threads | Uvicorn, 2 workers × 40 threads (Starlette's default pool) |
| 3 | `django-eventloop` | Django + Ninja | event loop | Uvicorn (ASGI), 2 workers |
| 4 | `django-threads` | Django + Ninja | threads | Gunicorn gthread, 2 workers × 40 threads |
| 5 | `flask-threads` | Flask | threads | Gunicorn gthread, 2 workers × 40 threads |
| 6 | `flask-gevent` | Flask | greenlets | Gunicorn gevent, 2 workers × 1,000 connections |

All six satisfy [contract/openapi.yaml](contract/openapi.yaml) and call the same Mock LLM.

## Results

**The concurrency model matters more than the framework.** When requests wait on the LLM, the
three thread Variants hit the same low Capacity whichever framework they use. On chat, the event
loop and greenlet Variants go 6–40× higher. When there is no waiting, the thread Variants catch up.

Capacity in requests/s, as defined in [Evaluation Framework](#evaluation-framework), with each
rate run 3 times and counted as passed when at least 2 of the 3 runs pass.

| Variant | Chat (waits on LLM) | Streaming | Instant (no waiting) |
|---------|--------------------:|----------:|---------------------:|
| `fastapi-eventloop` | **1000** | **150** | **1000** |
| `django-eventloop` | 400 | **150** | 500 |
| `flask-gevent` | 150 | 60 | 250 |
| `fastapi-threads` | 25 | 25 | 500 |
| `django-threads` | 25 | 25 | 500 |
| `flask-threads` | 25 | 25 | 500 |

Tested rates: 25, 60, 150, 400 and 1000 requests/s for chat and streaming; 250, 500, 1000, 2000
and 4000 for instant. 1000 is the highest chat rate tested, so `fastapi-eventloop`'s real chat
Capacity may be higher.

- **Waiting is where the thread Variants fail.** 2 workers × 40 threads hold at most 80 requests
  at once, and a chat request waits on the Mock LLM for about 1.2 s on average. At 60 requests/s
  about 70 requests are waiting at any moment, so bursts fill every thread and requests queue,
  while CPU stays below 30%.
- **Without waiting, the thread Variants catch up.** On instant answers all three reach
  500 requests/s, level with `django-eventloop`; only `fastapi-eventloop` goes further.
- **For the event loop Variants, streaming is limited by CPU.** At 400 requests/s both use both
  CPUs (about 200%, where 100% is one CPU), as does `flask-gevent` at 150, so more streams need
  more CPU, not a different concurrency model. The Django and Flask thread Variants fail
  streaming at about 50% CPU, for the same reason they fail chat.

![Chat](results/cloud-published-20261221-151451/chart-chat.png)
![Streaming](results/cloud-published-20261221-151451/chart-stream.png)
![Instant](results/cloud-published-20261221-151451/chart-instant.png)

**Run details.** AWS us-east-1: the Variants on a c7g.xlarge, k6 and the Mock LLM on a separate
c7g.2xlarge. 30 s warmup and 90 s measurement per run, 3 repetitions, 270 runs, commit `385846f`.
Every run's JSON and the full log are in
[results/cloud-published-20261221-151451](results/cloud-published-20261221-151451).

## Evaluation Framework

For **every** Variant above, the benchmark runs three scenarios:

- **Chat:** `POST /v1/chat` returns the whole answer at once. The Mock LLM waits a seeded,
  log-normal delay (median 800 ms, p99 6 s, capped at 15 s), the same sequence for every Variant.
- **Streaming:** `GET /v1/chat/stream` relays the answer as server-sent events. The Mock LLM waits
  the same seeded delay before the first token, then sends 50 tokens 20 ms apart, so each stream
  stays open about 1 s longer than a chat request.
- **Instant:** the chat endpoint again, but the Mock LLM answers at once. With no waiting to hide
  behind, this measures what each framework and server costs per request.

Load comes from k6 at a **fixed arrival rate** (see
[ADR 0001](docs/adr/0001-fixed-arrival-rate-and-added-latency.md)): a 30 s warm-up, then a 90 s
measured window, at 25, 60, 150, 400 and 1,000 requests/s (250 to 4,000 for instant).

A run **passes** when:

- **p95 Added Latency** (time the backend adds on top of the Mock LLM's delay) is at most **250 ms**, and
- **errors** are at most **0.1%**. Requests k6 could not start count as errors.

For streaming, Added Latency is measured to the first token, and a stream only succeeds if every
token and the final event arrive. A Variant's **Capacity** is the highest rate it passes; when a
rate is repeated, it must pass in most repetitions.

At the end, each run is saved as a JSON file and `bench/chart.py` draws one chart per scenario.

## The Architecture

```mermaid
flowchart LR
    k6["k6 load generator<br/>(fixed arrival rate)"] -->|"POST /v1/chat<br/>GET /v1/chat/stream"| app["Variant under test<br/>2 CPUs, 2 workers"]
    app -->|"POST /v1/completions"| mock["Mock LLM (Go)<br/>seeded delay"]
    runner["bench/run.py"] -.->|"starts one Variant at a time,<br/>samples CPU and memory"| app
    runner -.->|"runs"| k6
    k6 -.->|"JSON summary"| results[("results/")]
```

For each Variant and rate, `bench/run.py`:

1. **Starts** the Mock LLM and that one Variant (every Variant answers to the network alias `app`,
   so only one runs at a time).
2. **Drives** load with k6 and samples the Variant's CPU and memory with `docker stats`.
3. **Judges** the run against the pass rule and writes `results/<out>/<scenario>-<variant>-r<rate>-n<rep>.json`.

Each request carries an `X-Request-Id`, which seeds the Mock LLM's delay. Every Variant therefore
faces exactly the same sequence of slow and fast answers, and returns that delay so k6 can
subtract it.

## 🛠️ Tech Stack

| Layer | Technology |
|-------|-----------|
| **Language** | Python 3.14 (backends, runner), Go 1.24 (Mock LLM), JavaScript (k6 scripts) |
| **Frameworks** | FastAPI, Django + Django Ninja, Flask |
| **Servers** | Uvicorn (ASGI), Gunicorn (gthread and gevent workers) |
| **HTTP client to the LLM** | `httpx`, with the `httpx-aiohttp` transport for event loop Variants ([ADR 0003](docs/adr/0003-aiohttp-transport-for-async-variants.md)) |
| **Validation** | Pydantic (FastAPI, Flask), Ninja Schemas (Django) |
| **Load generation** | k6 2.4.0 + `xk6-sse` (patched) for streaming |
| **Containers** | Docker Compose, with CPU limits per Variant |
| **Contract tests** | `pytest` + `jsonschema` against [contract/openapi.yaml](contract/openapi.yaml) |
| **Charts** | `matplotlib` |
| **CI** | GitHub Actions (`checks.yml`) |
| **Cloud (IaC)** | AWS CloudFormation ([cloud/stack.yaml](cloud/stack.yaml)), Graviton EC2 machines |

## Requirements

- **Docker** with Compose. On macOS, Colima with 6 CPUs and 6 GB works.
- **Python 3.11+** on the host, for the runner and charts.
- No API keys and no GPU: the LLM is a mock, so runs are free and repeatable.

### Pinned core dependencies

Each backend pins its direct dependencies in `apps/*/requirements.in` and the full set in
`requirements.txt`. Container images are pinned by digest.

```
fastapi==0.168.3
django==6.1.4
django-ninja==1.8.0
flask==3.1.3
uvicorn[standard]==0.58.0
gunicorn[gevent]==27.0.1
gevent==26.9.0
httpx==0.29.0
httpx-aiohttp==0.3.0
aiohttp==3.14.5
pydantic==2.14.4
```

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r bench/requirements.txt
```

Docker builds everything else on first run.

## Usage

```bash
# Check the load generator and Mock LLM alone first
python3 bench/run.py --variants mock --rates 1000
python3 bench/run.py --scenario stream --variants mock --rates 1000
python3 bench/run.py --scenario instant --variants mock --rates 4000

# Benchmark all six Variants (about 2.5 minutes per Variant and rate)
python3 bench/run.py --variants fastapi-eventloop fastapi-threads django-eventloop django-threads flask-threads flask-gevent
python3 bench/run.py --scenario stream --variants fastapi-eventloop fastapi-threads django-eventloop django-threads flask-threads flask-gevent
python3 bench/run.py --scenario instant --variants fastapi-eventloop fastapi-threads django-eventloop django-threads flask-threads flask-gevent

# Charts, one per scenario
.venv/bin/python bench/chart.py results/dev
```

Each run prints one line:

```
instant fastapi-eventloop      250/s rep 1  added p95 3.3 ms  errors 0.00%  dropped 0  peak CPU 48.96%  PASS
```

## Configuration

`bench/run.py` options:

| Option | Default | Description |
|--------|---------|-------------|
| `--scenario` | `chat` | One or more of `chat`, `stream` and `instant` |
| `--variants` | (required) | Variants to run, or `mock` to calibrate |
| `--rates` | depends on scenario | Arrival rates in requests/s |
| `--reps` | `1` | Repetitions of every Variant and rate |
| `--warmup` / `--measure` | `30` / `90` | Seconds of warm-up and measured load |
| `--out` | `dev` | Folder under `results/` |
| `--plan` | | Print the number of runs and minutes, then exit |
| `--app-ssh`, `--app-url`, `--llm-url` | | Run Variants on another machine (used by the cloud script) |

Environment variables read by Docker Compose:

| Setting | Default | Description |
|---------|---------|-------------|
| `THREADS` | `40` | Threads per worker for thread Variants |
| `DELAY_MEDIAN_MS` / `DELAY_P99_MS` / `DELAY_CAP_MS` | `800` / `6000` / `15000` | Mock LLM delay distribution (instant sets the median to 0) |
| `STREAM_TOKENS` / `TOKEN_INTERVAL_MS` | `50` / `20` | Tokens per stream and the gap between them |

## Project Structure

```
AWS-FastAPI-Flask-Django-LLM-Benchmark/
├── apps/
│   ├── fastapi_app/          # main.py (event loop), threads.py (threads)
│   ├── django_app/           # benchsite/: urls_async.py, urls_threads.py, common.py
│   └── flask_app/            # app.py (served by gthread or gevent workers)
├── mock_llm/                 # Go Mock LLM with seeded delays and streaming
├── contract/                 # openapi.yaml + contract tests every Variant must pass
├── load/                     # k6 scripts (chat.js, stream.js) + Dockerfile for k6 with xk6-sse
├── bench/
│   ├── run.py                # starts Variants, drives k6, judges and saves runs
│   ├── contract.sh           # contract tests against one or more Variants
│   └── chart.py              # one chart per scenario
├── testdata/documents.json   # small in-memory document set for retrieval
├── cloud/
│   ├── stack.yaml            # CloudFormation: two machines, firewall, SSH key
│   ├── aws.sh                # create, run, fetch results, delete
│   └── aws_test.sh           # tests for aws.sh that need no AWS account
├── compose.cloud.yaml        # publishes ports between the two cloud machines
├── docs/adr/                 # design decisions
├── .github/workflows/        # CI: checks.yml
├── results/                  # run output (only Published Runs are committed)
├── compose.yaml
├── GLOSSARY.md
└── LICENSE
```

## Contract Tests

Every Variant must pass the same 20 tests before it is benchmarked: response shapes, validation
errors (422), upstream failures (502), request id forwarding and streaming. Run them against one
Variant at a time:

```bash
bench/contract.sh flask-threads                 # one Variant
bench/contract.sh fastapi-eventloop fastapi-threads django-eventloop django-threads flask-threads flask-gevent
```

The Mock LLM has its own Go tests: `cd mock_llm && go test ./...`.

### CI workflow (`.github/workflows/checks.yml`)

Runs on every push and pull request, on GitHub's free runners:

- **`mock-llm`**: `gofmt`, `go vet` and `go test` for the Mock LLM.
- **`cloud-scripts`**: `shellcheck` and `cloud/aws_test.sh` for the cloud scripts (no AWS account needed).
- **`contract`**: the 20 contract tests against each of the six Variants, in parallel.
- **`load-image`**: builds the k6 image, so a broken `xk6-sse` patch fails early.

CI checks correctness only. Benchmarks need dedicated, quiet machines, so they are never run in CI.

## Cloud Runs (AWS)

Published Runs use two dedicated machines, created and deleted as one CloudFormation stack:

| Machine | Size | Runs | Price (us-east-1) |
|---------|------|------|-------------------|
| Variant | `c7g.xlarge`, 4 vCPUs | the Variant under test, still limited to 2 CPUs | $0.145/hour |
| Load | `c7g.2xlarge`, 8 vCPUs | k6 and the Mock LLM | $0.290/hour |

A Rehearsal uses two `t4g.small` machines (about $0.03/hour) to test the scripts. Burstable
machines run out of CPU credits, so Rehearsal numbers are never quoted.

Cost guards:

- **Self-destruct.** Each machine shuts itself down, and is terminated, after the planned run time
  plus 45 minutes, even if your laptop is off.
- **Hard stop.** `aws.sh` keeps an estimate of every run in `cloud/ledger.tsv` and refuses to start
  one that would take the total past $30.
- **Budget alert.** `cloud/aws.sh budget` creates an AWS budget of $25/month that emails at 80% and 100%,
  counting credits as spending.
- **One command to clean up.** `cloud/aws.sh down` deletes the whole stack.
- **No half-built runs.** If anything fails between creating the machines and starting the
  benchmark (including Ctrl-C or closing the terminal), everything is deleted at once instead of
  waiting for self-destruct.
  A failed image build is retried once first, since downloads can fail briefly.

```bash
brew install awscli && aws configure            # or: aws sso login
cloud/aws.sh preflight                          # login, region and vCPU quota (a Published Run needs 12)
cloud/aws.sh budget you@example.com             # once

# Shows the machines, plan, self-destruct time and cost, then asks before creating anything
cloud/aws.sh run --size rehearsal -- --variants fastapi-eventloop flask-threads --rates 25 150 --warmup 10 --measure 20
cloud/aws.sh run --size published -- --scenario chat stream instant --reps 3 \
  --variants fastapi-eventloop fastapi-threads django-eventloop django-threads flask-threads flask-gevent

cloud/aws.sh status                             # progress
cloud/aws.sh wait                               # when finished: copy results to results/, then delete everything
```

The machines get a copy of the last commit, which is recorded in every result. The Variant
machine runs only the Variant; `bench/run.py` on the load machine controls it over SSH, so the
Mock LLM and k6 never compete with it for CPU.

## Deliberate Settings

- **Two processes for everyone.** Gunicorn's docs suggest 2 × cores + 1; equal counts keep the
  concurrency model as the main difference.
- **40 threads per worker**, matching FastAPI's default thread pool. Set `THREADS` to change it.
- **1,000 `httpx` connections per worker.** The default of 100 would silently throttle event loop Variants.
- **1,000 gevent connections per worker**, Gunicorn's default for greenlet workers.
- **A patched `xk6-sse`.** Version 0.2.0 does not work with k6 2.4.0 as released;
  [load/Dockerfile](load/Dockerfile) applies a one-line fix at build time. It also opens a new
  connection per stream, so the k6 container gets a wider port range.
- **75 s keep-alive for `flask-gevent`.** With Gunicorn's 2 s default, the server sometimes closed
  a connection just as k6 reused it, causing about 0.1% errors even at 25 requests/s.
- **Django runs without a database, sessions or admin.** Only the security and common middleware
  are on, because the benchmark only needs routing.

## Finding: the Default HTTP Client Is the Bottleneck

With plain `httpx`, `fastapi-eventloop` uses both CPUs and fails at 150 requests/s because httpx's
connection pool rescans every open connection on each request. The app now uses the
`httpx-aiohttp` transport, which keeps the `httpx` API (see
[ADR 0003](docs/adr/0003-aiohttp-transport-for-async-variants.md)).

## Outputs / Results

Each run writes a JSON file with the expected, succeeded and dropped requests, error rate,
Added Latency percentiles (median, p95, p99, max), peak CPU and memory. `bench/chart.py` turns a
folder of runs into `chart-chat.png`, `chart-stream.png` and `chart-instant.png`: p95 Added Latency
and error rate against arrival rate, one line per Variant.

The charts from the first Published Run are under [Results](#results). Development runs on a
laptop are labelled "not for quoting".

## Not Tested

Databases, real retrieval (documents are a small in-memory list), parallel LLM calls, MCP,
Django REST Framework and Granian.

## AI Assistance

The code was written with Claude Code. The hypothesis, methodology and conclusions are the author's.

## Author

**Marcos Oliveira** — [LinkedIn](https://www.linkedin.com/in/mfilho1/) | [GitHub](https://github.com/MAOFILHO)

## License

[MIT](LICENSE)
