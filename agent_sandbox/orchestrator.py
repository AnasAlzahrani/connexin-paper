#!/usr/bin/env python3
"""
orchestrator.py

Multi-agent latency network orchestrator for the sandbox.

Supports different execution topologies so you can measure handoff latency,
orchestration overhead, parallelism benefits, etc.

Modes:
- sequential          : one process does everything (baseline)
- staged_sequential   : separate stage calls (simulates agent per stage)
- parallel_trials     : fan-out across trials
- parallel_stages     : try to parallelize independent stages (limited)
- with_latency        : inject artificial network / agent latency between handoffs
- delegated           : attempt real sub-agent delegation via Hermes (if available)

All modes produce timing logs in logs/ with handoff timestamps.
"""

import json
import time
import concurrent.futures
from pathlib import Path
from typing import Dict, List, Callable, Optional
import pandas as pd

from pipeline_stages import (
    load_data,
    stage_1_protocol,
    stage_2_feasibility,
    stage_3_cohort,
    stage_4_iptw,
    stage_5_estimate,
    stage_6_report,
)

SANDBOX_ROOT = Path(__file__).parent
SPECS_DIR = SANDBOX_ROOT / "specs"
OUTPUTS_DIR = SANDBOX_ROOT / "outputs"
LOGS_DIR = SANDBOX_ROOT / "logs"
LOGS_DIR.mkdir(exist_ok=True)

def load_all_specs() -> List[Dict]:
    specs = []
    for f in sorted(SPECS_DIR.glob("*.json")):
        with open(f) as fh:
            specs.append(json.load(fh))
    return specs

def log_timing(trial_id: str, mode: str, event: str, ts: float, duration: Optional[float] = None):
    """Append a timing line. Simple CSV for easy analysis."""
    log_file = LOGS_DIR / f"latency_{mode}.log"
    line = f"{time.time():.6f},{trial_id},{event},{duration or ''}\n"
    with open(log_file, "a") as f:
        f.write(line)

def run_staged_sequential(trial_spec: Dict, injected_latency: float = 0.0, mode_name: str = "staged_sequential") -> Dict:
    """Run the 6 stages as if they were separate agents calling each other."""
    df = load_data()
    artifacts = {}
    start_total = time.time()

    # Stage 1
    t0 = time.time()
    artifacts["1"] = stage_1_protocol(trial_spec, {"stage_latency": injected_latency})
    log_timing(trial_spec["trial_id"], mode_name, "1_protocol_done", time.time(), time.time()-t0)

    # Stage 2
    t0 = time.time()
    artifacts["2"] = stage_2_feasibility(trial_spec, artifacts["1"], df, {"stage_latency": injected_latency})
    log_timing(trial_spec["trial_id"], mode_name, "2_feasibility_done", time.time(), time.time()-t0)

    # Stage 3
    t0 = time.time()
    artifacts["3"] = stage_3_cohort(trial_spec, artifacts["2"], df, {"stage_latency": injected_latency})
    log_timing(trial_spec["trial_id"], mode_name, "3_cohort_done", time.time(), time.time()-t0)

    # Stage 4
    t0 = time.time()
    artifacts["4"] = stage_4_iptw(trial_spec, artifacts["3"], df, {"stage_latency": injected_latency})
    log_timing(trial_spec["trial_id"], mode_name, "4_iptw_done", time.time(), time.time()-t0)

    # Stage 5
    t0 = time.time()
    artifacts["5"] = stage_5_estimate(trial_spec, artifacts["4"], df, {"stage_latency": injected_latency})
    log_timing(trial_spec["trial_id"], mode_name, "5_estimate_done", time.time(), time.time()-t0)

    # Stage 6
    t0 = time.time()
    artifacts["6"] = stage_6_report(trial_spec, artifacts, {"stage_latency": injected_latency})
    log_timing(trial_spec["trial_id"], mode_name, "6_report_done", time.time(), time.time()-t0)

    total = time.time() - start_total
    artifacts["total_time"] = total
    artifacts["mode"] = mode_name
    artifacts["injected_latency_per_handoff"] = injected_latency
    return artifacts

def run_sequential_baseline(trial_spec: Dict) -> Dict:
    """Single call to the full pipeline (no artificial stage boundaries)."""
    from pipeline_stages import run_full_pipeline_for_trial
    start = time.time()
    result = run_full_pipeline_for_trial(trial_spec, {"stage_latency": 0})
    result["total_time"] = time.time() - start
    result["mode"] = "sequential_baseline"
    return result

def run_parallel_trials(specs: List[Dict], max_workers: int = 4, injected_latency: float = 0.0) -> Dict:
    """Fan-out: process multiple trials in parallel (different agent workers)."""
    results = {}
    start = time.time()

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_trial = {
            executor.submit(run_staged_sequential, spec, injected_latency, "parallel_trials"): spec["trial_id"]
            for spec in specs
        }
        for future in concurrent.futures.as_completed(future_to_trial):
            tid = future_to_trial[future]
            try:
                results[tid] = future.result()
            except Exception as e:
                results[tid] = {"error": str(e)}

    results["__meta__"] = {
        "mode": "parallel_trials",
        "n_trials": len(specs),
        "max_workers": max_workers,
        "total_wall_time": time.time() - start,
        "injected_latency": injected_latency,
    }
    return results

def run_with_different_networks(trial_specs: Optional[List[Dict]] = None, latency_ms: float = 50):
    """Convenience: run several network styles on the same trials and print summary."""
    if trial_specs is None:
        trial_specs = load_all_specs()

    print(f"\n=== Running latency network experiments (injected ~{latency_ms}ms per handoff) ===\n")

    # 1. Baseline
    print("1. Sequential baseline (no stage boundaries)...")
    base_start = time.time()
    baseline = run_sequential_baseline(trial_specs[0])
    print(f"   T01 baseline: {baseline['total_time']*1000:.1f} ms")

    # 2. Staged sequential (simulates agent-per-stage)
    print("\n2. Staged sequential (agent per stage, linear)...")
    staged = run_staged_sequential(trial_specs[0], injected_latency=latency_ms/1000.0)
    print(f"   T01 staged:   {staged['total_time']*1000:.1f} ms")

    # 3. Parallel trials
    print("\n3. Parallel trials (fan-out across 6 trials)...")
    parallel = run_parallel_trials(trial_specs, max_workers=3, injected_latency=latency_ms/1000.0)
    print(f"   Wall time:    {parallel['__meta__']['total_wall_time']*1000:.1f} ms")

    print("\n=== Quick comparison ===")
    print(f"Baseline single trial : {baseline['total_time']*1000:.1f} ms")
    print(f"Staged single trial   : {staged['total_time']*1000:.1f} ms")
    print(f"Parallel 6 trials     : {parallel['__meta__']['total_wall_time']*1000:.1f} ms wall")

    # Save summary
    summary = {
        "timestamp": time.time(),
        "latency_injected_ms": latency_ms,
        "baseline_ms": baseline["total_time"] * 1000,
        "staged_ms": staged["total_time"] * 1000,
        "parallel_wall_ms": parallel['__meta__']['total_wall_time'] * 1000,
    }
    with open(LOGS_DIR / "network_comparison.json", "w") as f:
        json.dump(summary, f, indent=2)

    return summary

def main():
    specs = load_all_specs()
    print(f"Loaded {len(specs)} sandbox trials.")

    # Run a quick comparison with 80ms simulated network latency
    run_with_different_networks(specs, latency_ms=80)

    print("\nTiming logs written to logs/")
    print("You can now experiment with different modes, latencies, and worker counts.")

if __name__ == "__main__":
    main()