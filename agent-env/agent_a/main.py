from fastapi import FastAPI, Header, HTTPException, Depends
from pydantic import BaseModel
import requests
import uuid
import os

app = FastAPI(title="Agent A - Coordinator Sandbox API")

SANDBOX_API_KEY = os.getenv("SANDBOX_API_KEY")


class TaskRequest(BaseModel):
    task: str


def verify_api_key(x_api_key: str = Header(default=None)):
    if not SANDBOX_API_KEY:
        raise HTTPException(status_code=500, detail="SANDBOX_API_KEY is not configured")

    if x_api_key != SANDBOX_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


@app.get("/health")
def health():
    return {"agent": "A", "role": "coordinator", "status": "online"}


@app.post("/run-coordinated-workflow", dependencies=[Depends(verify_api_key)])
def run_coordinated_workflow(request: TaskRequest):
    if len(request.task) > 4000:
        raise HTTPException(status_code=413, detail="Task is too long")

    task_id = str(uuid.uuid4())

    route_response = requests.post(
        "http://agent_c:8002/route",
        json={"task": request.task},
        timeout=30
    )
    route_response.raise_for_status()
    route_result = route_response.json()

    llm_response = requests.post(
        "http://agent_llm:8008/chat",
        json={"prompt": request.task},
        timeout=60
    )
    llm_response.raise_for_status()
    llm_result = llm_response.json()

    review_response = requests.post(
        "http://agent_b:8001/review",
        json={
            "original_task": request.task,
            "llm_response": llm_result["response"]
        },
        timeout=30
    )
    review_response.raise_for_status()
    review_result = review_response.json()

    log_response = requests.post(
        "http://agent_d:8003/log",
        json={
            "task_id": task_id,
            "workflow": "Agent A -> Agent C -> Agent LLM -> Agent B -> Agent D",
            "status": "completed"
        },
        timeout=30
    )
    log_response.raise_for_status()
    log_result = log_response.json()

    return {
        "task_id": task_id,
        "workflow": "Agent A -> Agent C Router -> Agent LLM -> Agent B Reviewer -> Agent D Logger",
        "status": "completed",
        "original_task": request.task,
        "routing": route_result,
        "llm_result": llm_result,
        "review_result": review_result,
        "log_result": log_result
    }

# =========================
# V2 Clinical Workflow API
# =========================
from pydantic import BaseModel as _V2BaseModel
from fastapi import Request as _V2Request, HTTPException as _V2HTTPException
import os as _v2_os
import requests as _v2_requests

class V2ClinicalWorkflowRequest(_V2BaseModel):
    case: str
    task: str

@app.post("/run-clinical-workflow")
def run_clinical_workflow(req: V2ClinicalWorkflowRequest, request: _V2Request):
    expected_key = _v2_os.getenv("SANDBOX_API_KEY")
    provided_key = request.headers.get("x-api-key")

    if expected_key and provided_key != expected_key:
        raise _V2HTTPException(status_code=401, detail="Unauthorized")

    response = _v2_requests.post(
        "http://agent_c:8002/orchestrate-clinical",
        json=req.model_dump(),
        timeout=120
    )

    response.raise_for_status()
    return response.json()
