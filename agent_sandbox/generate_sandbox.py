#!/usr/bin/env python3
"""
Sandbox Data Generator for Multi-Agent TTE Latency Experiments

Creates a tiny synthetic critical care dataset + trial specifications
that mimic the structure of the real TTE benchmark project, but small
enough to run thousands of agent network experiments quickly.

Generates:
- data/synthetic_patients.csv  (~800 rows)
- specs/trial_*.json           (6 trials with varying characteristics)
- registry.json                (like locked_trial_pool.json)
"""

import json
import random
from pathlib import Path
from datetime import datetime

import numpy as np
import pandas as pd

SEED = 42
N_PATIENTS = 800
OUT_DIR = Path(__file__).parent

def set_seed(seed=SEED):
    random.seed(seed)
    np.random.seed(seed)

def generate_synthetic_patients(n=N_PATIENTS):
    """Create a small MIMIC-like table with confounding and known effects."""
    set_seed()

    df = pd.DataFrame({
        "subject_id": range(1000, 1000 + n),
        "age": np.random.randint(18, 90, n),
        "sex": np.random.randint(0, 2, n),
        "sofa": np.random.randint(0, 20, n),
        "admission_year": np.random.randint(2010, 2021, n),
    })

    # Create several potential "treatments" with different properties
    # Treatment A: Steroid-like (confounded by severity)
    df["steroid"] = (df["sofa"] > 10).astype(int) + (np.random.rand(n) > 0.7).astype(int)
    df["steroid"] = (df["steroid"] > 0).astype(int)

    # Treatment B: Low tidal volume (less confounded, protective effect)
    df["low_tidal"] = ((df["age"] < 65) & (df["sofa"] < 12)).astype(int)
    df["low_tidal"] = (df["low_tidal"] + (np.random.rand(n) > 0.6)).astype(bool).astype(int)

    # Treatment C: Prone (rare, strong effect but only in severe)
    df["prone"] = ((df["sofa"] >= 14) & (np.random.rand(n) < 0.35)).astype(int)

    # Treatment D: Early CRRT (AKI-like, some missingness simulation)
    df["early_crrt"] = (df["sofa"] > 8).astype(int) * (np.random.rand(n) > 0.4).astype(int)

    # Treatment E: High-dose vasopressor strategy (harmful in some scenarios)
    df["high_vaso"] = (df["sofa"] > 12).astype(int)

    # Generate outcomes with known ground-truth effects + noise + confounding
    # Base mortality risk
    logit = (
        -2.5
        + 0.03 * (df["age"] - 50)
        + 0.12 * df["sofa"]
        - 0.3 * df["sex"]
        + 0.01 * (2020 - df["admission_year"])
    )

    # Add treatment effects (these are the "true" effects we want agents to recover)
    # Trial 1: Steroid - slightly harmful in this population (confounded)
    logit += 0.6 * df["steroid"]

    # Trial 2: Low tidal - protective
    logit += -0.9 * df["low_tidal"]

    # Trial 3: Prone - strongly protective when used in severe
    logit += -1.4 * df["prone"]

    # Trial 4: Early CRRT - null in this toy world
    logit += 0.05 * df["early_crrt"]

    # Trial 5: High vaso - harmful
    logit += 1.1 * df["high_vaso"]

    # Add noise
    logit += np.random.normal(0, 0.8, n)

    prob = 1 / (1 + np.exp(-logit))
    df["mortality_28d"] = (np.random.rand(n) < prob).astype(int)

    # Add some "missingness" for realism in one treatment
    df.loc[df["early_crrt"] == 0, "early_crrt"] = np.nan  # simulate data missingness

    # Add a couple of extra covariates
    df["lactate"] = np.random.normal(2.5, 1.5, n).clip(0.5, 12)
    df["vent_days"] = np.random.poisson(5, n)

    return df

def create_trial_spec(trial_id, name, exposure_col, eligibility, ground_truth_effect, notes):
    """Create a structured trial specification (mimics real project specs)."""
    return {
        "trial_id": trial_id,
        "acronym": name,
        "full_name": f"Toy {name} Trial",
        "exposure_column": exposure_col,
        "outcome_column": "mortality_28d",
        "eligibility": eligibility,  # list of simple filter strings (interpreted by code)
        "confounders": ["age", "sex", "sofa", "admission_year"],
        "primary_endpoint": "28-day mortality",
        "ground_truth_effect": ground_truth_effect,  # for sandbox validation only
        "notes": notes,
        "created_at": datetime.now().isoformat(),
        "version": "sandbox-v1"
    }

def generate_trial_specs():
    """Define 6 sandbox trials with different characteristics."""
    trials = [
        create_trial_spec(
            "T01", "STEROID", "steroid",
            ["sofa >= 6", "age <= 85"],
            {"direction": "harm", "approx_or": 1.8},
            "Confounded by severity. Should show indication bias in naive analysis."
        ),
        create_trial_spec(
            "T02", "LOWTV", "low_tidal",
            ["sofa < 15"],
            {"direction": "protect", "approx_or": 0.45},
            "Clear protective effect. Low confounding."
        ),
        create_trial_spec(
            "T03", "PRONE", "prone",
            ["sofa >= 12"],
            {"direction": "protect", "approx_or": 0.28},
            "Rare exposure. Strong effect only in severe patients."
        ),
        create_trial_spec(
            "T04", "EARLY_CRRT", "early_crrt",
            ["sofa >= 8"],
            {"direction": "null", "approx_or": 1.05},
            "Simulated data missingness. Good test for feasibility scoring."
        ),
        create_trial_spec(
            "T05", "HIGH_VASO", "high_vaso",
            ["sofa >= 5"],
            {"direction": "harm", "approx_or": 2.9},
            "Harmful exposure. Should be easy to detect."
        ),
        create_trial_spec(
            "T06", "MIXED", "steroid",
            ["age > 55", "sofa >= 4"],
            {"direction": "mixed"},
            "Overlapping eligibility with STEROID for testing conflict detection."
        ),
    ]
    return trials

def create_registry(trials):
    return {
        "sandbox_version": "1.0",
        "created": datetime.now().isoformat(),
        "description": "Small synthetic sandbox for multi-agent latency network experiments. Mimics TTE benchmark structure.",
        "n_trials": len(trials),
        "trials": [
            {
                "trial_id": t["trial_id"],
                "acronym": t["acronym"],
                "emulation_status": "READY",
                "ground_truth": t["ground_truth_effect"]
            }
            for t in trials
        ],
        "pipeline_stages": [
            "1_protocol", "2_feasibility", "3_cohort", "4_iptw", "5_estimate", "6_report"
        ]
    }

def main():
    out = OUT_DIR
    (out / "data").mkdir(exist_ok=True)
    (out / "specs").mkdir(exist_ok=True)
    (out / "outputs").mkdir(exist_ok=True)
    (out / "logs").mkdir(exist_ok=True)

    print("Generating synthetic patients...")
    patients = generate_synthetic_patients()
    patients.to_csv(out / "data" / "synthetic_patients.csv", index=False)
    print(f"  -> {len(patients)} patients written")

    print("Generating trial specifications...")
    trials = generate_trial_specs()
    for t in trials:
        with open(out / "specs" / f"{t['trial_id']}_{t['acronym']}.json", "w") as f:
            json.dump(t, f, indent=2)
    print(f"  -> {len(trials)} trial specs written")

    print("Writing registry...")
    registry = create_registry(trials)
    with open(out / "registry.json", "w") as f:
        json.dump(registry, f, indent=2)

    # Write a tiny ground truth summary for validation
    gt = {t["trial_id"]: t["ground_truth_effect"] for t in trials}
    with open(out / "data" / "ground_truth.json", "w") as f:
        json.dump(gt, f, indent=2)

    print("\nSandbox generated successfully!")
    print(f"Location: {out}")
    print("Key files:")
    print("  data/synthetic_patients.csv")
    print("  registry.json")
    print("  specs/*.json")
    print("  data/ground_truth.json")

if __name__ == "__main__":
    main()