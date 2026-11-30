#!/usr/bin/env python3
"""
delegated_example.py

Example of how you could wire real Hermes sub-agents into the sandbox
for true multi-agent latency measurement.

This is a starting point — it falls back to local execution if delegation
is not available or not desired.
"""

import json
import time
from pathlib import Path
import sys

# Try to import Hermes delegation tools
try:
    # This assumes you're running inside a Hermes session that has the tools available
    from hermes_tools import delegate_task  # type: ignore
    HAS_DELEGATION = True
except Exception:
    HAS_DELEGATION = False
    delegate_task = None

SANDBOX = Path(__file__).parent.parent

def run_stage_with_delegation(stage: str, trial_id: str, previous_artifact: dict = None, injected_latency: float = 0.0):
    """Attempt to delegate a stage to a sub-agent."""
    if not HAS_DELEGATION:
        print("[delegated] Hermes delegation not available — falling back to local")
        # Fallback to local
        from pipeline_stages import load_data
        from pipeline_stages import (
            stage_1_protocol, stage_2_feasibility, stage_3_cohort,
            stage_4_iptw, stage_5_estimate, stage_6_report
        )
        spec = json.load(open(list((SANDBOX / "specs").glob(f"{trial_id}_*.json"))[0]))
        df = load_data()

        stage_map = {
            "1": lambda s: stage_1_protocol(s, {"stage_latency": injected_latency}),
            "2": lambda s: stage_2_feasibility(s, previous_artifact or {}, df, {"stage_latency": injected_latency}),
            "3": lambda s: stage_3_cohort(s, previous_artifact or {}, df, {"stage_latency": injected_latency}),
            "4": lambda s: stage_4_iptw(s, previous_artifact or {}, df, {"stage_latency": injected_latency}),
            "5": lambda s: stage_5_estimate(s, previous_artifact or {}, df, {"stage_latency": injected_latency}),
            "6": lambda s: stage_6_report(s, previous_artifact or {}, {"stage_latency": injected_latency}),
        }
        return stage_map[stage](spec)

    # Real delegation path (example)
    goal = f"Run TTE sandbox stage {stage} for trial {trial_id}. Previous artifact: {json.dumps(previous_artifact)[:300] if previous_artifact else 'None'}. Return only the JSON artifact."
    context = f"Sandbox is at {SANDBOX}. Use the pipeline_stages functions. Inject {injected_latency}s simulated work if requested."

    print(f"[delegated] Spawning subagent for stage {stage} trial {trial_id}...")

    # This is the key line for real multi-agent experiments
    result = delegate_task(
        goal=goal,
        context=context,
        toolsets=["terminal", "file"],  # minimal
        # role="leaf"
    )

    # In a real run, result would contain the subagent's output.
    # For now we just return a marker.
    return {"stage": stage, "delegated": True, "subagent_result": str(result)[:200]}

def demo_delegated_network(trial_id="T02", latency=0.05):
    """Run a full pipeline using delegation where possible."""
    print(f"=== Delegated network demo for {trial_id} ===")
    artifacts = {}
    start = time.time()

    artifacts["1"] = run_stage_with_delegation("1", trial_id, None, latency)
    artifacts["2"] = run_stage_with_delegation("2", trial_id, artifacts["1"], latency)
    artifacts["3"] = run_stage_with_delegation("3", trial_id, artifacts["2"], latency)
    artifacts["4"] = run_stage_with_delegation("4", trial_id, artifacts["3"], latency)
    artifacts["5"] = run_stage_with_delegation("5", trial_id, artifacts["4"], latency)
    artifacts["6"] = run_stage_with_delegation("6", trial_id, artifacts, latency)

    print(f"Total time: {time.time() - start:.3f}s")
    print("Final artifact keys:", list(artifacts["6"].keys()) if "6" in artifacts else "N/A")

if __name__ == "__main__":
    demo_delegated_network()