#!/usr/bin/env python3
"""
latency_harness.py

Systematic experiment runner for multi-agent latency networks.

Run this to compare different topologies under varying simulated latencies.

Examples:
    python latency_harness.py --mode all --latencies 0,20,50,100,200
    python latency_harness.py --mode parallel --workers 2,4,6 --trials 3

Outputs:
- logs/latency_*.log (raw timing events)
- logs/experiment_results.json
"""

import argparse
import json
import time
from pathlib import Path
from typing import List
import concurrent.futures

from orchestrator import (
    load_all_specs,
    run_sequential_baseline,
    run_staged_sequential,
    run_parallel_trials,
)

LOGS = Path(__file__).parent / "logs"

def run_experiment(mode: str, latency: float, workers: int = 3, n_trials: int = None):
    specs = load_all_specs()
    if n_trials:
        specs = specs[:n_trials]
    else:
        n_trials = len(specs)

    start = time.time()
    meta = {"mode": mode, "latency_ms": latency, "workers": workers, "n_trials": len(specs)}

    if mode == "baseline":
        result = run_sequential_baseline(specs[0])
        meta["single_trial_time_ms"] = result["total_time"] * 1000

    elif mode == "staged":
        result = run_staged_sequential(specs[0], injected_latency=latency/1000.0, mode_name="staged")
        meta["single_trial_time_ms"] = result["total_time"] * 1000

    elif mode == "parallel":
        result = run_parallel_trials(specs, max_workers=workers, injected_latency=latency/1000.0)
        meta["wall_time_ms"] = result["__meta__"]["total_wall_time"] * 1000
        meta["speedup_vs_sequential"] = None  # would need baseline

    elif mode == "all":
        # Run all three
        b = run_sequential_baseline(specs[0])
        s = run_staged_sequential(specs[0], injected_latency=latency/1000.0)
        p = run_parallel_trials(specs, max_workers=workers, injected_latency=latency/1000.0)
        meta.update({
            "baseline_ms": b["total_time"] * 1000,
            "staged_ms": s["total_time"] * 1000,
            "parallel_wall_ms": p["__meta__"]["total_wall_time"] * 1000,
        })

    meta["wall_time"] = time.time() - start
    return meta

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="all", choices=["baseline", "staged", "parallel", "all"])
    parser.add_argument("--latencies", default="0,30,80,150", help="comma separated ms")
    parser.add_argument("--workers", default="3", help="comma separated worker counts")
    parser.add_argument("--trials", type=int, default=6)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()

    latencies = [float(x) for x in args.latencies.split(",")]
    workers_list = [int(x) for x in args.workers.split(",")]

    results = []

    for latency in latencies:
        for workers in workers_list:
            print(f"Running mode={args.mode} latency={latency}ms workers={workers} ...")
            for r in range(args.repeats):
                res = run_experiment(args.mode, latency, workers, args.trials)
                res["repeat"] = r
                results.append(res)
                print(f"  -> {res}")

    out_file = LOGS / "experiment_results.json"
    with open(out_file, "w") as f:
        json.dump(results, f, indent=2)

    print(f"\nSaved {len(results)} experiment runs to {out_file}")
    print("Analyze with: python -c 'import json,pandas as pd; df=pd.DataFrame(json.load(open(\"logs/experiment_results.json\"))); print(df.head())'")

if __name__ == "__main__":
    main()