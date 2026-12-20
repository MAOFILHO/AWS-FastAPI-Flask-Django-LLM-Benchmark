# Fixed arrival rates and Added Latency, not virtual users and raw latency

Load is applied at fixed arrival rates, and each Variant is judged on Added Latency rather than total latency. With a fixed pool of virtual users, a slow server also slows its own incoming traffic, which can hide overload. Raw latency is dominated by the Mock LLM's own delay (its p95 is already about 4× its median), so it says little about the backend.

## Consequences

- The Mock LLM must report the delay it deliberately took for each request, and delays must be seeded so every Variant faces the same sequence.
- Results are not directly comparable with benchmarks that report requests per second at N virtual users.
