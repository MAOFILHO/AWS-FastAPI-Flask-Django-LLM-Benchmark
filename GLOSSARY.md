# LLM Backend Benchmark

A published experiment testing whether the concurrency model matters more than the web framework when a backend spends most of each request waiting on an LLM.

## Language

**Headline Hypothesis**:
The falsifiable claim the experiment exists to test: for LLM-bound requests, the concurrency model affects capacity more than the choice of framework does.
_Avoid_: "which framework is fastest"

**Concurrency Model**:
How a backend holds many unfinished requests at once: event loop, threads, or greenlets.
_Avoid_: async vs sync

**Variant**:
One framework paired with one concurrency model and its server settings; the unit being compared.
_Avoid_: App, implementation, framework (when the pairing is meant)

**Contract**:
The single API definition that every implementation must satisfy with equivalent responses.
_Avoid_: Spec, schema

**Mock LLM**:
The stand-in for a model provider, which returns canned output with controlled timing.
_Avoid_: Fake model, stub

**Added Latency**:
Total response time minus the time the Mock LLM deliberately took for that same request. For a streamed answer, it is the time to the first token minus the Mock LLM's deliberate wait before that token.
_Avoid_: Latency (unqualified), overhead

**Capacity**:
The highest arrival rate at which a Variant keeps Added Latency and errors within the agreed limits.
_Avoid_: Throughput, max RPS

**Trap Demonstration**:
A deliberately broken backend that shows the effect of a blocking call on an event loop. It is not a Variant and never appears in the comparison.

**Idiomatic**:
Written as a competent team would ship it from the framework's official docs, with sensible, documented server settings.
_Avoid_: Tuned, optimized, default

**Published Run**:
A benchmark run on the dedicated cloud machines whose numbers may be quoted. Runs on a laptop or in CI are never Published Runs.
_Avoid_: Official run, real run

**Rehearsal**:
A run on cheap, burstable cloud machines whose only purpose is to prove the cloud scripts work. Its numbers are never quoted.
_Avoid_: Dry run, test run
