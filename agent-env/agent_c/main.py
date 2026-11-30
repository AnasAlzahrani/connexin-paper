from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Agent C - Router")

class RouteRequest(BaseModel):
    task: str

@app.get("/health")
def health():
    return {"agent": "C", "role": "router", "status": "online"}

@app.post("/route")
def route(request: RouteRequest):
    task_lower = request.task.lower()

    if "review" in task_lower or "check" in task_lower:
        route = "review_workflow"
    else:
        route = "llm_workflow"

    return {
        "agent": "C",
        "role": "router",
        "selected_route": route,
        "reason": "Basic rule-based routing for prototype stage"
    }

# =========================
# V2 Orchestrator-Worker
# =========================
from pydantic import BaseModel as _CBaseModel
import uuid as _c_uuid
import datetime as _c_datetime
import requests as _c_requests
from concurrent.futures import ThreadPoolExecutor as _CThreadPoolExecutor

class V2OrchestratorRequest(_CBaseModel):
    case: str
    task: str

def _v2_post_json(url: str, payload: dict, timeout: int = 60):
    r = _c_requests.post(url, json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()

@app.post("/orchestrate-clinical")
def orchestrate_clinical(req: V2OrchestratorRequest):
    task_id = str(_c_uuid.uuid4())
    trace_id = f"trace-{task_id}"

    started_at = _c_datetime.datetime.utcnow().isoformat()

    # Step 1: Phenotyping
    phenotype = _v2_post_json(
        "http://agent_phenotyping:8011/phenotype",
        {"case": req.case, "task": req.task}
    )

    # Step 2: Run guideline and dose check in parallel
    guideline_payload = {
        "case": req.case,
        "task": req.task,
        "infection_type": phenotype.get("infection_type", "unclear")
    }

    dose_payload = {
        "case": req.case,
        "task": req.task,
        "infection_type": phenotype.get("infection_type", "unclear"),
        "egfr": phenotype.get("egfr"),
        "allergy_flag": phenotype.get("allergy_flag", False)
    }

    with _CThreadPoolExecutor(max_workers=2) as executor:
        guideline_future = executor.submit(
            _v2_post_json,
            "http://agent_guideline:8012/guideline",
            guideline_payload
        )
        dose_future = executor.submit(
            _v2_post_json,
            "http://agent_dose:8013/dose-check",
            dose_payload
        )

        guideline = guideline_future.result()
        dose_check = dose_future.result()

    final_output = {
        "task_id": task_id,
        "trace_id": trace_id,
        "architecture": "orchestrator-worker-v2",
        "status": "in_review",
        "original_case": req.case,
        "original_task": req.task,
        "worker_outputs": {
            "phenotyping": phenotype,
            "guideline_lookup": guideline,
            "dose_check": dose_check
        },
        "draft_recommendation": {
            "summary": "This is a V2 mock clinical workflow output. It is for architecture testing only, not medical advice.",
            "infection_type": phenotype.get("infection_type"),
            "risk_level": phenotype.get("risk_level"),
            "guideline_recommendation": guideline.get("recommendation"),
            "dose_safety_notes": [
                dose_check.get("renal_note"),
                dose_check.get("allergy_note")
            ],
            "needs_human_review": bool(
                phenotype.get("infection_type") == "unclear"
                or dose_check.get("allergy_flag")
                or dose_check.get("renal_adjustment_required")
            )
        },
        "trace_steps": [
            "orchestrator_started",
            "phenotyping_completed",
            "guideline_lookup_completed",
            "dose_check_completed"
        ],
        "started_at": started_at
    }

    # Step 3: Evaluator loop
    max_retries = 2
    evaluation = None

    for attempt in range(1, max_retries + 1):
        final_output["evaluation_attempt"] = attempt

        evaluation = _v2_post_json(
            "http://agent_b:8001/evaluate-clinical",
            final_output,
            timeout=60
        )

        final_output["evaluation"] = evaluation
        final_output["trace_steps"].append(f"evaluation_attempt_{attempt}_{evaluation.get('status')}")

        if evaluation.get("status") == "PASS":
            final_output["status"] = "completed"
            break

        final_output["draft_recommendation"]["needs_human_review"] = True
        final_output["draft_recommendation"]["evaluator_feedback"] = evaluation.get("feedback")

    if evaluation and evaluation.get("status") != "PASS":
        final_output["status"] = "needs_human_review"

    final_output["finished_at"] = _c_datetime.datetime.utcnow().isoformat()

    # Step 4: Log trace
    try:
        log_result = _v2_post_json(
            "http://agent_d:8003/log-trace",
            final_output,
            timeout=20
        )
    except Exception as e:
        log_result = {"logged": False, "error": str(e)}

    final_output["log_result"] = log_result
    final_output["trace_steps"].append("trace_logged")

    return final_output
