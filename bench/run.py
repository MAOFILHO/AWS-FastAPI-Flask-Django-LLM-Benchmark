"""Run Variants at fixed arrival rates and save one JSON file per run.

    python3 bench/run.py --variants fastapi-eventloop flask-threads --rates 25 60 150
    python3 bench/run.py --scenario stream --variants fastapi-eventloop
    python3 bench/run.py --scenario instant --variants flask-threads   # Mock LLM answers at once
    python3 bench/run.py --variants mock --rates 1000      # calibrate load generator + mock
    python3 bench/run.py --scenario chat stream instant --variants flask-threads --plan   # runs and minutes

With --app-ssh, Variants run on another machine (see cloud/aws.sh); the Mock LLM and k6 stay here.
"""

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_ADDED_P95_MS = 250
MAX_ERROR_RATE = 0.001
SCRIPTS = {"chat": "chat", "stream": "stream", "instant": "chat"}
CLOUD_COMPOSE = "compose.yaml:compose.cloud.yaml"  # publishes ports so machines can reach each other
DEFAULT_RATES = {"chat": [25, 60, 150, 400, 1000], "stream": [25, 60, 150, 400, 1000],
                 "instant": [250, 500, 1000, 2000, 4000]}


def compose(*args, check=True, env=None):
    cmd = ["docker", "compose", "--profile", "*", *args]
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, env={**os.environ, **(env or {})})
    if check and r.returncode:
        raise SystemExit(f"{' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r.stdout.strip()


STATS = "docker stats --no-stream --format '{{.CPUPerc}} {{.MemUsage}}' "
PROBE = "import urllib.request as u; u.urlopen('http://localhost:8000/healthz', timeout=2)"


class LocalApp:
    """Variants run on this machine, in the same Compose project as the Mock LLM and k6."""

    url = "http://app:8000"

    def compose(self, *args, check=True):
        return compose(*args, check=check)

    def healthy(self, variant):
        return subprocess.run(["docker", "compose", "--profile", "*", "exec", "-T", variant, "python", "-c", PROBE],
                              cwd=ROOT, capture_output=True).returncode == 0

    def stats(self, container):
        return subprocess.run(STATS + container, shell=True, text=True, capture_output=True)


class RemoteApp:
    """Variants run on another machine, reached through a shell prefix such as "ssh ubuntu@10.0.0.5"."""

    def __init__(self, ssh, directory, url, llm_url):
        self.ssh, self.directory, self.url, self.llm_url = shlex.split(ssh), directory, url, llm_url

    def sh(self, command, check=True):
        r = subprocess.run([*self.ssh, command], text=True, capture_output=True)
        if check and r.returncode:
            raise SystemExit(f"{command}\n{r.stdout}\n{r.stderr}")
        return r

    def compose(self, *args, check=True):
        return self.sh(f"cd {shlex.quote(self.directory)} && COMPOSE_FILE={CLOUD_COMPOSE} "
                       f"LLM_URL={shlex.quote(self.llm_url)} docker compose --profile '*' {shlex.join(args)}",
                       check=check).stdout.strip()

    def healthy(self, variant):
        try:
            urllib.request.urlopen(f"{self.url}/healthz", timeout=2)
            return True
        except OSError:
            return False

    def stats(self, container):
        return self.sh(STATS + container, check=False)


def start(variant, scenario, app):
    # Every Variant answers to the network alias "app", so only one may run at a time.
    app.compose("down")
    compose("down")
    mock_env = {"DELAY_MEDIAN_MS": "0"} if scenario == "instant" else {}
    compose("up", "-d", "--build", "mock-llm", env=mock_env)
    if variant == "mock":
        time.sleep(2)
        return
    app.compose("up", "-d", "--build", "--no-deps", variant)
    for _ in range(60):
        if app.healthy(variant):
            return
        time.sleep(0.5)
    raise SystemExit(f"{variant} never became healthy:\n{app.compose('logs', variant, check=False)}")


def sample_stats(stats, container, stop, samples):
    while not stop.is_set():
        r = stats(container)
        if r.returncode == 0 and r.stdout.strip():
            cpu, mem = r.stdout.split()[:2]
            samples.append((float(cpu.rstrip("%")), mem))


def commit():
    r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True)
    if r.returncode == 0:
        return r.stdout.strip()
    path = ROOT / "COMMIT"  # written by cloud/aws.sh, which copies the repo without .git
    return path.read_text().strip() if path.exists() else None


def run(scenario, variant, rate, rep, args, app, out_dir):
    start(variant, scenario, app)
    name = f"{scenario}-{variant}-r{rate}-n{rep}.json"
    if variant == "mock":
        container, stats = compose("ps", "-q", "mock-llm"), LocalApp().stats
    else:
        container, stats = app.compose("ps", "-q", variant), app.stats
    stop, samples = threading.Event(), []
    sampler = threading.Thread(target=sample_stats, args=(stats, container, stop, samples))
    sampler.start()
    env = {"SCENARIO": scenario, "APP_URL": app.url, "RATE": rate, "REP": rep, "WARMUP_S": args.warmup, "MEASURE_S": args.measure,
           "TARGET": "mock" if variant == "mock" else "app",
           "OUT": f"/results/{out_dir.relative_to(ROOT / 'results')}/{name}"}
    try:
        compose("run", "--rm", "--no-deps", "-T", "k6", "run", "--quiet",
                *(x for k, v in env.items() for x in ("-e", f"{k}={v}")), f"/load/{SCRIPTS[scenario]}.js")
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
        host=args.host_info,
        commit=args.commit,
        published=args.published,
        finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    # k6 writes the file as root on Linux; replacing it only needs write access to the folder.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2) + "\n")
    tmp.replace(path)
    print(f"{scenario:7} {variant:20} {rate:>5}/s rep {rep}  added p95 {p95 if p95 is None else round(p95, 1)} ms  "
          f"errors {result['error_rate']:.2%}  dropped {result['dropped']}  peak CPU {result['peak_cpu_percent']}%  "
          f"{'PASS' if result['passed'] else 'FAIL'}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenario", nargs="+", choices=list(SCRIPTS), default=["chat"])
    p.add_argument("--variants", nargs="+", required=True)
    p.add_argument("--rates", nargs="+", type=int, help="default depends on the scenario")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--warmup", type=int, default=30)
    p.add_argument("--measure", type=int, default=90)
    p.add_argument("--out", default="dev")
    p.add_argument("--plan", action="store_true", help="print the number of runs and minutes as JSON, then exit")
    remote = p.add_argument_group("Variants on another machine")
    remote.add_argument("--app-ssh", help='shell prefix that runs a command there, e.g. "ssh ubuntu@10.0.0.5"')
    remote.add_argument("--app-dir", default="bench", help="repo copy on that machine")
    remote.add_argument("--app-url", help="how k6 reaches the Variant, e.g. http://10.0.0.5:8000")
    remote.add_argument("--llm-url", help="how the Variant reaches the Mock LLM, e.g. http://10.0.0.6:9000")
    p.add_argument("--host-info", default=platform.platform(), help="recorded in every result")
    p.add_argument("--published", action="store_true", help="mark results as a Published Run")
    args = p.parse_args()
    rates = {s: args.rates or DEFAULT_RATES[s] for s in args.scenario}
    runs = [(s, v, r, n) for n in range(1, args.reps + 1) for s in args.scenario for r in rates[s] for v in args.variants]
    if args.plan:
        # About 30 s per run goes on restarting containers and k6's graceful stop.
        print(json.dumps({"runs": len(runs), "minutes": round(len(runs) * (args.warmup + args.measure + 30) / 60)}))
        return
    if args.app_ssh:
        if not (args.app_url and args.llm_url):
            p.error("--app-ssh needs --app-url and --llm-url")
        os.environ["COMPOSE_FILE"] = CLOUD_COMPOSE
        app = RemoteApp(args.app_ssh, args.app_dir, args.app_url, args.llm_url)
    else:
        app = LocalApp()
    args.commit = commit()
    out_dir = ROOT / "results" / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":  # a sleeping Mac suspends the containers mid-run
        subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())])
    try:
        for scenario, variant, rate, rep in runs:
            run(scenario, variant, rate, rep, args, app, out_dir)
    finally:
        app.compose("down", check=False)
        compose("down", check=False)


if __name__ == "__main__":
    main()
