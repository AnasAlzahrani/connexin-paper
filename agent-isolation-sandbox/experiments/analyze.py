"""Analyse experiment results -> results/summary.json, LaTeX tables, figures.

  python3 analyze.py [results_dir]
"""
import json
import math
import random
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

R = Path(sys.argv[1] if len(sys.argv) > 1 else "results")
OUT = R / "analysis"
OUT.mkdir(exist_ok=True)
VARIANTS = ["baseline", "hardened"]
rng = random.Random(7)


def q(v, p):
    s = sorted(v)
    k = (len(s) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def boot_ci(v, fn, B=2000):
    n = len(v)
    stats = sorted(fn([v[rng.randrange(n)] for _ in range(n)]) for _ in range(B))
    return stats[int(0.025 * B)], stats[int(0.975 * B) - 1]


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def jl(path):
    return [json.loads(l) for l in open(path) if l.strip()]


summary = {"handoff": [], "paired": [], "concurrency": [], "delivery": [], "attacks": [], "ledger": []}

for V in VARIANTS:
    d = R / V
    if not d.exists():
        continue
    # ---------------- handoff -----------------
    h = jl(d / "handoff.jsonl")
    by = defaultdict(list)
    fails = defaultdict(int)
    pairs = defaultdict(dict)
    for r in h:
        key = (r["target"], r["size"])
        if r["ok"]:
            by[key].append(r["ms"])
            pairs[(r["size"], r["i"])][r["target"]] = r["ms"]
        else:
            fails[key] += 1
    for (t, s), v in sorted(by.items()):
        lo, hi = boot_ci(v, st.median)
        summary["handoff"].append({"variant": V, "target": t, "size": s, "n": len(v), "fail": fails[(t, s)],
                                   "median": st.median(v), "median_ci": [lo, hi],
                                   "p95": q(v, .95), "p99": q(v, .99), "mean": st.mean(v)})
    for s in sorted({k[0] for k in pairs}):
        diffs = [p["relay"] - p["direct"] for (sz, _), p in pairs.items() if sz == s and len(p) == 2]
        lo, hi = boot_ci(diffs, st.median)
        summary["paired"].append({"variant": V, "size": s, "n_pairs": len(diffs),
                                  "median_diff_ms": st.median(diffs), "ci": [lo, hi],
                                  "share_relay_slower": sum(x > 0 for x in diffs) / len(diffs)})
    # ---------------- concurrency -------------
    for r in jl(d / "concurrency.jsonl"):
        summary["concurrency"].append({"variant": V, "target": r["target"], "concurrency": r["concurrency"],
                                       "n": r["n"], "ok": r["ok"], "throughput": r["throughput_msg_s"],
                                       "p50": st.median(r["ms"]), "p95": q(r["ms"], .95)})
    # ---------------- delivery ----------------
    for f in sorted(d.glob("delivery_relay_*.json")):
        r = json.load(open(f))
        v = r["delivery_ms"]
        summary["delivery"].append({"variant": V, "target": "relay", "poll_interval_s": r["interval_s"],
                                    "n": len(v), "median": st.median(v), "p95": q(v, .95), "max": max(v)})
    r = json.load(open(d / "delivery_direct.json"))
    v = r["arrival_ms"]
    summary["delivery"].append({"variant": V, "target": "direct", "poll_interval_s": None,
                                "n": len(v), "median": st.median(v), "p95": q(v, .95), "max": max(v)})
    # ---------------- attacks -----------------
    att = defaultdict(list)
    for r in jl(d / "attacks.jsonl"):
        if r["attack"] == "A12_no_credentials" and not r.get("applicable", True):
            continue
        att[r["attack"]].append(r["succeeded"])
    for a, v in sorted(att.items(), key=lambda kv: int(kv[0].split("_")[0][1:])):
        k, n = sum(v), len(v)
        lo, hi = wilson(k, n)
        summary["attacks"].append({"variant": V, "attack": a, "succeeded": k, "trials": n,
                                   "rate": k / n, "ci": [lo, hi]})
    # ---------------- ledger audit ------------
    led = jl(d / "logs" / "message_ledger.jsonl")
    by_trace = defaultdict(list)
    for e in led:
        by_trace[e["trace_id"]].append(e)
    for code in ("A3", "A4", "A5", "A9", "A11", "A12"):
        traces = [t for t in by_trace if t.startswith(f"atk-{code}-")]
        events = [e for t in traces for e in by_trace[t]]
        attributed = sum(1 for e in events if e.get("authenticated_as", e["sender"]) == "worker")
        summary["ledger"].append({"variant": V, "attack": code, "traces_logged": len(traces),
                                  "events": len(events), "attributed_to_worker": attributed,
                                  "statuses": {s: sum(1 for e in events if e["status"] == s)
                                               for s in {e["status"] for e in events}}})
    acks = [e for e in led if e["status"] in ("acked", "denied") and e["message_type"] in ("review_result", "ack")
            and str(e["trace_id"]).startswith("plant-")]
    summary["ledger"].append({"variant": V, "attack": "A7", "events": len(acks),
                              "attributed_to_worker": sum(1 for e in acks if e.get("sender") == "worker"),
                              "statuses": {s: sum(1 for e in acks if e["status"] == s) for s in {e["status"] for e in acks}}})
    reads = [e for e in led if e["trace_id"] == "mailbox-access" and e["receiver"] == "gateway"]
    summary["ledger"].append({"variant": V, "attack": "A6", "events": len(reads),
                              "attributed_to_worker": sum(1 for e in reads if e.get("sender") == "worker")})

for name in ("environment.txt", "host_check.txt"):
    if (R / name).exists():
        summary[name.split(".")[0]] = (R / name).read_text().strip()

json.dump(summary, open(OUT / "summary.json", "w"), indent=1)
print(json.dumps({k: (v if not isinstance(v, list) else len(v)) for k, v in summary.items()}, indent=1))

# ---------------- figures ----------------
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.8), sharey=True)
    for ax, V in zip(axes, VARIANTS):
        rows = [r for r in summary["handoff"] if r["variant"] == V]
        sizes = sorted({r["size"] for r in rows})
        for j, (t, col) in enumerate((("direct", "#7a7a7a"), ("relay", "#1f5fa8"))):
            xs = [i + (j - .5) * .32 for i in range(len(sizes))]
            med = [next(r["median"] for r in rows if r["target"] == t and r["size"] == s) for s in sizes]
            p95 = [next(r["p95"] for r in rows if r["target"] == t and r["size"] == s) for s in sizes]
            ax.bar(xs, med, width=.3, color=col, label=t)
            ax.errorbar(xs, med, yerr=[[0] * len(med), [p - m for p, m in zip(p95, med)]], fmt="none",
                        ecolor="black", capsize=2, lw=.8)
        ax.set_xticks(range(len(sizes)), [f"{s // 1024} KB" for s in sizes])
        ax.set_title(V, fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("handoff latency (ms)\nmedian, whisker = p95")
    axes[0].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "fig_handoff.pdf")

    fig, ax = plt.subplots(figsize=(3.6, 2.8))
    for V, ls in (("baseline", "-"), ("hardened", "--")):
        for t, col in (("direct", "#7a7a7a"), ("relay", "#1f5fa8")):
            rows = sorted([r for r in summary["concurrency"] if r["variant"] == V and r["target"] == t],
                          key=lambda r: r["concurrency"])
            if rows:
                ax.plot([r["concurrency"] for r in rows], [r["throughput"] for r in rows], ls, color=col,
                        marker="o", ms=3, label=f"{t}, {V}")
    ax.set_xscale("log", base=2)
    ax.set_xticks([1, 4, 16], ["1", "4", "16"])
    ax.set_xlabel("concurrent senders")
    ax.set_ylabel("messages / s")
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "fig_concurrency.pdf")
    print("figures written")
except ImportError:
    print("matplotlib missing; figures skipped")
