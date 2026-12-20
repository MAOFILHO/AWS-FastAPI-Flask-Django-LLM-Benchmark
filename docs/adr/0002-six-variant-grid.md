# Six Variants that separate framework from concurrency model

We compare FastAPI (event loop, threads), Django + Ninja (event loop, threads) and Flask (threads, greenlets). The hypothesis is about concurrency models, so each framework must hold still while the model changes, and the reverse.

## Considered Options

- **Django REST Framework**: excluded because comparing it with async Ninja changes the API layer and the concurrency model at once.
- **Granian**: excluded because it changes the server, which is a separate question.
- **Flask async views and single-request sync workers**: excluded because Flask's docs say each request still ties up a worker, and the result would be a strawman.

Any of these can be added later without changing the design.
