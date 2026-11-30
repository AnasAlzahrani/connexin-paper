from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Agent B - Reviewer")

class ReviewRequest(BaseModel):
    original_task: str
    llm_response: str

@app.get("/health")
def health():
    return {"agent": "B", "role": "reviewer", "status": "online"}

@app.post("/review")
def review(request: ReviewRequest):
    return {
        "agent": "B",
        "role": "reviewer",
        "status": "reviewed",
        "review": {
            "original_task": request.original_task,
            "llm_response": request.llm_response,
            "comment": "The response is clear and relevant for a first prototype.",
            "approved": True
        }
    }

# =========================
# V2 Clinical Evaluator
# =========================
from fastapi import Body as _BBody

@app.post("/evaluate-clinical")
def evaluate_clinical(payload: dict = _BBody(...)):
    worker_outputs = payload.get("worker_outputs", {})

    required = ["phenotyping", "guideline_lookup", "dose_check"]
    missing = [name for name in required if name not in worker_outputs]

    if missing:
        return {
            "agent": "B",
            "role": "evaluator",
            "status": "FAIL",
            "feedback": f"Missing required worker outputs: {missing}",
            "missing": missing
        }

    phenotype = worker_outputs.get("phenotyping", {})
    guideline = worker_outputs.get("guideline_lookup", {})
    dose = worker_outputs.get("dose_check", {})

    issues = []

    if not phenotype.get("infection_type"):
        issues.append("infection_type is missing")

    if not guideline.get("recommendation"):
        issues.append("guideline recommendation is missing")

    if not dose.get("renal_note"):
        issues.append("renal note is missing")

    if issues:
        return {
            "agent": "B",
            "role": "evaluator",
            "status": "FAIL",
            "feedback": "Evaluation failed: " + "; ".join(issues),
            "issues": issues
        }

    return {
        "agent": "B",
        "role": "evaluator",
        "status": "PASS",
        "feedback": "All required V2 checks were completed. Output is suitable for architecture testing.",
        "approved": True
    }
