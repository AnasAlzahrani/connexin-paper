# TTE Agentic Sandbox

Small, self-contained synthetic dataset + pipeline for experimenting with **multi-agent network topologies** and measuring **latency / handoff overhead**.

## Purpose

Use this instead of the real 30-trial MIMIC + Postgres setup when you want to:
- Rapidly prototype different agent orchestration patterns
- Measure latency between agents (network, serialization, delegation overhead)
- Test parallel vs sequential execution
- Try different handoff mechanisms (JSON files, in-memory, message queues, delegate_task)
- Validate that your agent network produces consistent results before scaling to real data

It mirrors the real project's 6-stage TTE pipeline and registry/spec structure at tiny scale (800 patients, 6 trials).

## What's Included

- `data/synthetic_patients.csv` — 800 synthetic patients with multiple treatment columns + outcomes
- `specs/Txx_*.json` — 6 structured trial specifications
- `registry.json` — like your real locked trial pool
- `pipeline_stages.py` — 6 independent stage functions (easy to wrap as agents)
- `orchestrator.py` — several execution modes with timing
- `latency_harness.py` — systematic experiment runner
- `generate_sandbox.py` — regenerates everything (for different seeds/sizes)

## Quick Start

```bash
cd /root/agent_sandbox

# Regenerate data (optional)
python generate_sandbox.py

# Run a quick comparison of network styles
python orchestrator.py

# Systematic latency experiments
python latency_harness.py --mode all --latencies 0,30,80,150 --workers 2,4
```

## Different Network Topologies (ready to try)

1. **sequential_baseline** — One function call does the whole pipeline (lowest overhead)
2. **staged_sequential** — 6 separate stage calls with explicit handoffs (simulates one agent per stage)
3. **parallel_trials** — Multiple trials processed concurrently (fan-out workers)
4. **with injected latency** — Add artificial delay between handoffs to simulate real agent communication

## How to Extend for Real Multi-Agent Experiments

### Option A: Local functions (fastest iteration)
Wrap each stage in a thin "Agent" class and pass artifacts.

### Option B: Subprocess agents
Launch `python -m agents.cohort_engineer --trial T02` etc.

### Option C: Hermes delegate_task (real agent network)
See `agents/delegated_orchestrator.py` (example below).

Create a new mode in orchestrator that calls `delegate_task` for each stage or each trial.

### Option D: Add real message passing
- Use files in `outputs/` as the blackboard
- Or add a tiny Redis / file queue for handoffs and measure serialization cost

## Current Trial Characteristics (good for testing different behaviors)

- T01 STEROID — confounded (good for bias detection)
- T02 LOWTV — clean protective effect
- T03 PRONE — rare exposure, strong effect
- T04 EARLY_CRRT — missing data (feasibility test)
- T05 HIGH_VASO — obvious harm
- T06 MIXED — overlapping eligibility

## Analyzing Results

```python
import pandas as pd
import json

# Raw timing events
df = pd.read_csv("logs/latency_staged_sequential.log", names=["ts", "trial", "event", "duration"])

# Experiment summary
with open("logs/experiment_results.json") as f:
    exps = pd.DataFrame(json.load(f))
print(exps)
```

## Next Steps for Your Agentic Network

1. Run the harness across several latency values to quantify overhead.
2. Implement one real delegation mode using Hermes `delegate_task`.
3. Add a Validator agent that reads the final reports and ground_truth.json.
4. Create a Synthesizer that aggregates across trials.
5. Experiment with different handoff formats (compact JSON vs rich + provenance).

This sandbox is intentionally cheap to run so you can iterate on the *network architecture* itself, not the clinical logic.

## Regenerating with Different Properties

Edit `generate_sandbox.py` (N_PATIENTS, SEED, treatment effect strengths) and re-run.

Good luck testing your multi-agent latency networks!