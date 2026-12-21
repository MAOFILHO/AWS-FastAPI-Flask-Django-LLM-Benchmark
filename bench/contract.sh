#!/bin/sh
# Run the contract tests against each named Variant in turn: bench/contract.sh flask-threads [...]
set -eu
cd "$(dirname "$0")/.."
compose() { docker compose --profile '*' "$@"; }
trap 'compose down >/dev/null 2>&1' EXIT
for variant in "$@"; do
  echo "== $variant"
  compose down >/dev/null 2>&1  # every Variant answers to the alias "app", so one at a time
  compose up -d --build --quiet-pull mock-llm "$variant"
  probe="import urllib.request as u; u.urlopen('http://localhost:8000/healthz', timeout=2)"
  tries=0
  until compose exec -T "$variant" python -c "$probe" >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$tries" -ge 120 ]; then compose logs "$variant"; exit 1; fi
    sleep 0.5
  done
  compose run --rm --no-deps contract-tests
done
