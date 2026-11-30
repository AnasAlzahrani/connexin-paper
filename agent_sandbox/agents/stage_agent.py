#!/usr/bin/env python3
"""
Example thin agent wrapper.

You can run individual stages as if they were separate agents:

    python agents/stage_agent.py --stage 3 --trial T02

This makes it trivial to later replace the call with a real remote agent or delegate_task.
"""

import argparse
import json
from pathlib import Path
import sys

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline_stages import (
    load_data,
    stage_1_protocol,
    stage_2_feasibility,
    stage_3_cohort,
    stage_4_iptw,
    stage_5_estimate,
    stage_6_report,
)

STAGE_MAP = {
    "1": stage_1_protocol,
    "2": stage_2_feasibility,
    "3": stage_3_cohort,
    "4": stage_4_iptw,
    "5": stage_5_estimate,
    "6": stage_6_report,
}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", required=True, choices=list(STAGE_MAP.keys()))
    parser.add_argument("--trial", required=True, help="e.g. T01")
    parser.add_argument("--latency", type=float, default=0.0)
    parser.add_argument("--input", help="Path to previous stage artifact (json)")
    args = parser.parse_args()

    spec_path = Path(__file__).parent.parent / "specs" / f"{args.trial}_*.json"
    # Find the right spec file
    specs = list((Path(__file__).parent.parent / "specs").glob(f"{args.trial}_*.json"))
    if not specs:
        print(f"No spec found for {args.trial}")
        return 1
    spec = json.load(open(specs[0]))

    df = load_data()
    stage_fn = STAGE_MAP[args.stage]

    previous = {}
    if args.input:
        previous = json.load(open(args.input))

    config = {"stage_latency": args.latency}

    if args.stage in ["1"]:
        result = stage_fn(spec, config)
    elif args.stage in ["6"]:
        result = stage_fn(spec, previous, config)
    else:
        result = stage_fn(spec, previous, df, config)

    print(json.dumps(result, indent=2, default=str))
    return 0

if __name__ == "__main__":
    sys.exit(main())