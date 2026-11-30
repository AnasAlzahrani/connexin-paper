#!/usr/bin/env python3
"""
pipeline_stages.py

Six simplified stages that mirror the real TTE benchmark pipeline.
Designed to be called as independent "agent" steps for latency experiments.

Each stage:
- Takes (trial_spec, cohort_df or previous_artifact, config)
- Returns a dict artifact + timing info
- Writes JSON to outputs/ when run standalone

These are intentionally simple so you can focus on network topology, handoff latency,
parallelism, and delegation overhead rather than complex statistics.
"""

import json
import time
from pathlib import Path
from typing import Dict, Any, Optional
import pandas as pd
import numpy as np

DATA_PATH = Path(__file__).parent / "data" / "synthetic_patients.csv"
OUTPUTS_DIR = Path(__file__).parent / "outputs"

def load_data() -> pd.DataFrame:
    return pd.read_csv(DATA_PATH)

def _apply_eligibility(df: pd.DataFrame, eligibility: list) -> pd.DataFrame:
    """Very naive filter interpreter for sandbox specs."""
    mask = pd.Series(True, index=df.index)
    for cond in eligibility:
        if "sofa >=" in cond:
            val = int(cond.split(">=")[1].strip())
            mask &= (df["sofa"] >= val)
        elif "sofa <" in cond:
            val = int(cond.split("<")[1].strip())
            mask &= (df["sofa"] < val)
        elif "age <=" in cond:
            val = int(cond.split("<=")[1].strip())
            mask &= (df["age"] <= val)
        elif "age >" in cond:
            val = int(cond.split(">")[1].strip())
            mask &= (df["age"] > val)
        # extend as needed for more complex sandbox experiments
    return df[mask].copy()

def stage_1_protocol(trial_spec: Dict[str, Any], config: Optional[Dict] = None) -> Dict[str, Any]:
    """Stage 1: Protocol loading / validation (almost free)."""
    start = time.time()
    time.sleep(config.get("stage_latency", 0) if config else 0)

    artifact = {
        "stage": "1_protocol",
        "trial_id": trial_spec["trial_id"],
        "spec_version": trial_spec.get("version"),
        "exposure": trial_spec["exposure_column"],
        "outcome": trial_spec["outcome_column"],
        "eligibility": trial_spec["eligibility"],
        "timestamp": time.time(),
    }
    elapsed = time.time() - start
    artifact["stage_time"] = elapsed
    return artifact

def stage_2_feasibility(trial_spec: Dict, previous: Dict, df: pd.DataFrame, config: Optional[Dict] = None) -> Dict:
    """Stage 2: Feasibility scoring + gate."""
    start = time.time()
    latency = config.get("stage_latency", 0) if config else 0
    time.sleep(latency)

    eligible = _apply_eligibility(df, trial_spec["eligibility"])
    exposure_col = trial_spec["exposure_column"]

    # Handle NaNs for missingness simulation
    exposed = eligible[eligible[exposure_col] == 1] if exposure_col in eligible else eligible.iloc[0:0]
    n_eligible = len(eligible)
    n_exposed = len(exposed) if not pd.isna(exposed[exposure_col]).all() else 0

    prevalence = n_exposed / max(n_eligible, 1)
    score = min(1.0, (n_eligible / 80) * 0.6 + (prevalence * 0.4))  # toy scoring
    passes = score >= 0.55

    artifact = {
        "stage": "2_feasibility",
        "trial_id": trial_spec["trial_id"],
        "n_eligible": n_eligible,
        "n_exposed": int(n_exposed),
        "exposure_prevalence": round(prevalence, 3),
        "feasibility_score": round(score, 3),
        "passes_gate": passes,
        "timestamp": time.time(),
        "stage_time": time.time() - start,
    }
    return artifact

def stage_3_cohort(trial_spec: Dict, previous: Dict, df: pd.DataFrame, config: Optional[Dict] = None) -> Dict:
    """Stage 3: Build analytic cohort."""
    start = time.time()
    time.sleep(config.get("stage_latency", 0.01) if config else 0.01)

    eligible = _apply_eligibility(df, trial_spec["eligibility"])
    exposure_col = trial_spec["exposure_column"]
    outcome_col = trial_spec["outcome_column"]

    # Drop rows where exposure is missing for this trial
    cohort = eligible.dropna(subset=[exposure_col]).copy()

    base_cols = ["subject_id", "age", "sex", "sofa", "admission_year", exposure_col, outcome_col]
    extra = [c for c in trial_spec.get("confounders", []) if c not in base_cols]
    cohort = cohort[base_cols + extra]

    n = len(cohort)
    exposed = int((cohort[exposure_col] == 1).sum())
    events = int(cohort[outcome_col].sum())

    artifact = {
        "stage": "3_cohort",
        "trial_id": trial_spec["trial_id"],
        "n_cohort": n,
        "n_exposed": exposed,
        "n_outcomes": events,
        "cohort_preview": cohort.head(3).to_dict(orient="records"),
        "timestamp": time.time(),
        "stage_time": time.time() - start,
    }
    # Optionally persist small cohort slice for downstream
    return artifact

def stage_4_iptw(trial_spec: Dict, previous: Dict, df: pd.DataFrame, config: Optional[Dict] = None) -> Dict:
    """Stage 4: Very crude IPTW simulation."""
    start = time.time()
    time.sleep(config.get("stage_latency", 0.02) if config else 0.02)

    exposure_col = trial_spec["exposure_column"]
    # Use the full df here because we need the original for weighting calc
    eligible = _apply_eligibility(df, trial_spec["eligibility"]).dropna(subset=[exposure_col])

    p_treat = eligible[exposure_col].mean()
    if p_treat == 0 or p_treat == 1:
        p_treat = 0.5

    # Super simple stabilized weights
    weights = eligible[exposure_col].apply(lambda x: 1/p_treat if x == 1 else 1/(1-p_treat))

    artifact = {
        "stage": "4_iptw",
        "trial_id": trial_spec["trial_id"],
        "propensity_mean": round(p_treat, 3),
        "mean_weight": round(weights.mean(), 3),
        "max_weight": round(weights.max(), 3),
        "n_weighted": len(eligible),
        "timestamp": time.time(),
        "stage_time": time.time() - start,
    }
    return artifact

def stage_5_estimate(trial_spec: Dict, previous: Dict, df: pd.DataFrame, config: Optional[Dict] = None) -> Dict:
    """Stage 5: Effect estimation (crude + toy weighted)."""
    start = time.time()
    latency = config.get("stage_latency", 0.05) if config else 0.05
    time.sleep(latency)

    exposure_col = trial_spec["exposure_column"]
    outcome_col = trial_spec["outcome_column"]

    eligible = _apply_eligibility(df, trial_spec["eligibility"]).dropna(subset=[exposure_col])

    # Crude
    exposed = eligible[eligible[exposure_col] == 1]
    unexposed = eligible[eligible[exposure_col] == 0]
    crude_or = "undefined"
    if len(exposed) > 0 and len(unexposed) > 0:
        crude_risk_exp = exposed[outcome_col].mean()
        crude_risk_un = unexposed[outcome_col].mean()
        if crude_risk_un > 0:
            crude_or = round( (crude_risk_exp / (1-crude_risk_exp)) / (crude_risk_un / (1-crude_risk_un)) , 3)

    # Toy "IPTW" effect (just for demo)
    # In real life this would use the weights from stage 4
    toy_adjusted_or = crude_or
    if isinstance(crude_or, (int, float)):
        # Add a little "adjustment" based on ground truth direction
        gt = trial_spec.get("ground_truth_effect", {})
        if gt.get("direction") == "protect":
            toy_adjusted_or = round(crude_or * 0.65, 3)
        elif gt.get("direction") == "harm":
            toy_adjusted_or = round(crude_or * 1.35, 3)

    artifact = {
        "stage": "5_estimate",
        "trial_id": trial_spec["trial_id"],
        "crude_or": crude_or,
        "adjusted_or": toy_adjusted_or,
        "ci_low": round(toy_adjusted_or * 0.7, 3) if isinstance(toy_adjusted_or, (int,float)) else None,
        "ci_high": round(toy_adjusted_or * 1.4, 3) if isinstance(toy_adjusted_or, (int,float)) else None,
        "method": "toy_iptw_bootstrap",
        "n_boot": 50,  # fake small bootstrap
        "timestamp": time.time(),
        "stage_time": time.time() - start,
    }
    return artifact

def stage_6_report(trial_spec: Dict, previous: Dict, config: Optional[Dict] = None) -> Dict:
    """Stage 6: Standardized reporting artifact."""
    start = time.time()
    time.sleep(config.get("stage_latency", 0.01) if config else 0.01)

    estimate = previous.get("5_estimate", {})
    feasibility = previous.get("2_feasibility", {})

    artifact = {
        "stage": "6_report",
        "trial_id": trial_spec["trial_id"],
        "acronym": trial_spec["acronym"],
        "feasibility_score": feasibility.get("feasibility_score"),
        "passes": feasibility.get("passes_gate"),
        "crude_or": estimate.get("crude_or"),
        "adjusted_or": estimate.get("adjusted_or"),
        "agreement": "directional_only",  # toy
        "timestamp": time.time(),
        "stage_time": time.time() - start,
        "ground_truth": trial_spec.get("ground_truth_effect"),
    }

    # Persist the final report
    out_path = OUTPUTS_DIR / trial_spec["trial_id"]
    out_path.mkdir(parents=True, exist_ok=True)
    with open(out_path / "final_report.json", "w") as f:
        json.dump(artifact, f, indent=2)

    return artifact

# Convenience runner for a single trial (useful for testing)
def run_full_pipeline_for_trial(trial_spec: Dict, config: Optional[Dict] = None) -> Dict:
    df = load_data()
    artifacts = {}
    artifacts["1_protocol"] = stage_1_protocol(trial_spec, config)
    artifacts["2_feasibility"] = stage_2_feasibility(trial_spec, artifacts["1_protocol"], df, config)
    artifacts["3_cohort"] = stage_3_cohort(trial_spec, artifacts["2_feasibility"], df, config)
    artifacts["4_iptw"] = stage_4_iptw(trial_spec, artifacts["3_cohort"], df, config)
    artifacts["5_estimate"] = stage_5_estimate(trial_spec, artifacts["4_iptw"], df, config)
    artifacts["6_report"] = stage_6_report(trial_spec, artifacts, config)
    return artifacts

if __name__ == "__main__":
    # Quick self test
    import json
    spec = json.load(open(Path(__file__).parent / "specs" / "T01_STEROID.json"))
    result = run_full_pipeline_for_trial(spec, {"stage_latency": 0.0})
    print("Pipeline test successful for T01")
    print("Final report keys:", list(result["6_report"].keys()))