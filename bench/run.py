"""Run Variants at fixed arrival rates and save one JSON file per run.

    python3 bench/run.py --variants fastapi-eventloop flask-threads --rates 25 60 150
    python3 bench/run.py --scenario stream --variants fastapi-eventloop
    python3 bench/run.py --scenario instant --variants flask-threads   # Mock LLM answers at once
    python3 bench/run.py --variants mock --rates 1000      # calibrate load generator + mock
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_ADDED_P95_MS = 250
MAX_ERROR_RATE = 0.001
SCRIPTS = {"chat": "chat", "stream": "stream", "instant": "chat"}
DEFAULT_RATES = {"chat": [25, 60, 150, 400, 1000], "stream": [25, 60, 150, 400, 1000],
                 "instant": [250, 500, 1000, 2000, 4000]}


def compose(*args, check=True, env=None):
    cmd = ["docker", "compose", "--profile", "*", *args]
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, env={**os.environ, **(env or {})})
    if check and r.returncode:
        raise SystemExit(f"{' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r.stdout.strip()


def start(variant, scenario):
    # Every Variant answers to the network alias "app", so only one may run at a time.
    compose("down")
    mock_env = {"DELAY_MEDIAN_MS": "0"} if scenario == "instant" else {}
    compose("up", "-d", "--build", "mock-llm", *([] if variant == "mock" else [variant]), env=mock_env)
    if variant == "mock":
        time.sleep(2)
        return
    probe = "import urllib.request as u; u.urlopen('http://localhost:8000/healthz', timeout=2)"
    for _ in range(60):
        if subprocess.run(["docker", "compose", "--profile", "*", "exec", "-T", variant, "python", "-c", probe],
                          cwd=ROOT, capture_output=True).returncode == 0:
            return
        time.sleep(0.5)
    raise SystemExit(f"{variant} never became healthy:\n{compose('logs', variant)}")


def sample_stats(container, stop, samples):
    while not stop.is_set():
        r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}} {{.MemUsage}}", container],
                           text=True, capture_output=True)
        if r.returncode == 0 and r.stdout.strip():
            cpu, mem = r.stdout.split()[:2]
            samples.append((float(cpu.rstrip("%")), mem))


def run(variant, rate, rep, args, out_dir):
    start(variant, args.scenario)
    name = f"{args.scenario}-{variant}-r{rate}-n{rep}.json"
    container = compose("ps", "-q", "mock-llm" if variant == "mock" else variant)
    stop, samples = threading.Event(), []
    sampler = threading.Thread(target=sample_stats, args=(container, stop, samples))
    sampler.start()
    env = {"SCENARIO": args.scenario, "RATE": rate, "REP": rep, "WARMUP_S": args.warmup, "MEASURE_S": args.measure,
           "TARGET": "mock" if variant == "mock" else "app",
           "OUT": f"/results/{out_dir.relative_to(ROOT / 'results')}/{name}"}
    try:
        compose("run", "--rm", "--no-deps", "-T", "k6", "run", "--quiet",
                *(x for k, v in env.items() for x in ("-e", f"{k}={v}")), f"/load/{SCRIPTS[args.scenario]}.js")
    finally:
        stop.set()
        sampler.join()
    path = out_dir / name
    result = json.loads(path.read_text())
    p95 = (result["added_latency_ms"] or {}).get("p(95)")
    result.update(
        variant=variant,
        passed=p95 is not None and p95 <= MAX_ADDED_P95_MS and result["error_rate"] <= MAX_ERROR_RATE,
        peak_cpu_percent=max((s[0] for s in samples), default=None),
        last_memory=samples[-1][1] if samples else None,
        host=platform.platform(),
        published=False,
        finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{args.scenario:7} {variant:20} {rate:>5}/s rep {rep}  added p95 {p95 if p95 is None else round(p95, 1)} ms  "
          f"errors {result['error_rate']:.2%}  dropped {result['dropped']}  peak CPU {result['peak_cpu_percent']}%  "
          f"{'PASS' if result['passed'] else 'FAIL'}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenario", choices=list(SCRIPTS), default="chat")
    p.add_argument("--variants", nargs="+", required=True)
    p.add_argument("--rates", nargs="+", type=int, help="default depends on the scenario")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--warmup", type=int, default=30)
    p.add_argument("--measure", type=int, default=90)
    p.add_argument("--out", default="dev")
    args = p.parse_args()
    args.rates = args.rates or DEFAULT_RATES[args.scenario]
    out_dir = ROOT / "results" / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":  # a sleeping Mac suspends the containers mid-run
        subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())])
    try:
        for rep in range(1, args.reps + 1):
            for rate in args.rates:
                for variant in args.variants:
                    run(variant, rate, rep, args, out_dir)
    finally:
        compose("down", check=False)


if __name__ == "__main__":
    main()
