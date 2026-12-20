# Async Variants call the Mock LLM through an aiohttp transport

Async Variants keep the `httpx` API but send requests through `httpx-aiohttp`. With the default `httpx` transport, `fastapi-eventloop` used both CPUs and failed at 150 requests/s. Profiling showed about 60% of samples in httpcore's connection pool, which rescans every open connection on each request. Changing only the transport let the same app pass at 1,000 requests/s. Without the change, the benchmark would measure the HTTP client instead of the Concurrency Model.

## Considered Options

- **Plain `httpx`**: rejected for the comparison. It is the most common choice, so we keep it as a separately labelled finding rather than hide it.
- **Calling `aiohttp` directly**: rejected because the Variants would stop sharing one client API, which makes the code less comparable.
- **A smaller connection limit**: rejected because the pool cost grows with open connections, and long LLM calls need many open connections.

Sync Variants keep plain `httpx.Client`, whose pool is not the bottleneck at the rates where threads fail.
