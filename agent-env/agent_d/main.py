from fastapi import FastAPI
from pydantic import BaseModel
from datetime import datetime

app = FastAPI(title="Agent D - Logger")

class LogRequest(BaseModel):
    task_id: str
    workflow: str
    status: str

@app.get("/health")
def health():
    return {"agent": "D", "role": "logger", "status": "online"}

@app.post("/log")
def log_event(request: LogRequest):
    return {
        "agent": "D",
        "role": "logger",
        "logged": True,
        "timestamp": datetime.utcnow().isoformat(),
        "task_id": request.task_id,
        "workflow": request.workflow,
        "status": request.status
    }

# =========================
# V2 Trace Logger
# =========================
from fastapi import Body as _DBody
from pathlib import Path as _DPath
import json as _d_json
import datetime as _d_datetime

@app.post("/log-trace")
def log_trace(payload: dict = _DBody(...)):
    logs_dir = _DPath("/app/logs")
    logs_dir.mkdir(parents=True, exist_ok=True)

    trace_id = payload.get("trace_id", "unknown-trace")
    file_path = logs_dir / f"{trace_id}.json"

    payload["_logged_at"] = _d_datetime.datetime.utcnow().isoformat()

    with file_path.open("w", encoding="utf-8") as f:
        _d_json.dump(payload, f, ensure_ascii=False, indent=2)

    return {
        "agent": "D",
        "role": "trace_logger",
        "logged": True,
        "trace_id": trace_id,
        "path": str(file_path)
    }
