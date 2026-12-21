"""Draw Added Latency and error rate against arrival rate, one chart per scenario: bench/chart.py results/dev"""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

TITLES = {"chat": "Realistic chat", "stream": "Streaming chat", "instant": "Instant answers (Mock LLM delay 0)"}
Y_LABELS = {"chat": "p95 Added Latency (ms)", "stream": "p95 Added time to first token (ms)",
            "instant": "p95 Added Latency (ms)"}


def draw(folder, scenario, runs, published):
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(8, 7), sharex=True, height_ratios=[2, 1])
    for variant, by_rate in sorted(runs.items()):
        rates = sorted(by_rate)
        p95 = [statistics.median((r["added_latency_ms"] or {}).get("p(95)", float("nan")) for r in by_rate[x])
               for x in rates]
        errors = [100 * statistics.median(r["error_rate"] for r in by_rate[x]) for x in rates]
        top.plot(rates, p95, marker="o", label=variant)
        bottom.plot(rates, errors, marker="o")
    top.axhline(250, color="grey", linestyle="--", linewidth=1)
    top.text(min(min(b) for b in runs.values()), 280, "limit: 250 ms", color="grey", fontsize=9)
    top.set(yscale="log", ylabel=Y_LABELS[scenario],
            title=TITLES[scenario] + ("" if published else " (development run, not for quoting)"))
    top.legend()
    ticks = sorted({x for b in runs.values() for x in b})
    bottom.set(xscale="log", xlabel="Arrival rate (requests/s)", ylabel="Errors (%)", ylim=(-3, 103))
    bottom.set_xticks(ticks, [str(x) for x in ticks])
    bottom.minorticks_off()
    for ax in (top, bottom):
        ax.grid(alpha=0.3)
    fig.tight_layout()
    path = folder / f"chart-{scenario}.png"
    fig.savefig(path, dpi=150)
    print(path)


folder = Path(sys.argv[1])
runs = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
published = defaultdict(lambda: True)
for path in folder.glob("*.json"):
    r = json.loads(path.read_text())
    if r["variant"] != "mock":
        scenario = r.get("scenario", "chat")
        runs[scenario][r["variant"]][r["rate"]].append(r)
        published[scenario] = published[scenario] and r["published"]
if not runs:
    raise SystemExit(f"no Variant results in {folder}")
for scenario, by_variant in sorted(runs.items()):
    draw(folder, scenario, by_variant, published[scenario])
