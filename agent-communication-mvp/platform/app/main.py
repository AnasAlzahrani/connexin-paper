from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from platform.app.conversation import build_conversation
from platform.app.control_plane import ControlPlane
from platform.app.pipeline import PipelineRunner


ROOT = Path(__file__).resolve().parents[2]
DB_PATH = os.environ.get("AGENT_COMMUNICATION_DB", str(ROOT / "runtime" / "agent-communication-mvp.sqlite3"))

app = FastAPI(title="Agent Communication MVP", version="0.1.0")
control_plane = ControlPlane(DB_PATH)
runner = PipelineRunner(control_plane)
app.mount("/static", StaticFiles(directory=ROOT / "ui" / "static"), name="static")


@app.middleware("http")
async def no_cache_ui_assets(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


class TaskCreateRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "ui" / "index.html")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "product": "Agent Communication MVP"}


@app.get("/api/agents")
def agents() -> dict:
    return {"agents": control_plane.registry()}


@app.get("/api/connections")
def connections() -> dict:
    return {"connections": control_plane.connection_requests()}


@app.post("/api/connections/{request_id}/approve")
def approve_connection(request_id: str) -> dict:
    try:
        control_plane.decide_connection(request_id, approved=True)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"connection": control_plane.connection_requests()}


@app.post("/api/connections/{request_id}/reject")
def reject_connection(request_id: str) -> dict:
    try:
        control_plane.decide_connection(request_id, approved=False)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"connection": control_plane.connection_requests()}


@app.post("/api/tasks")
def create_task(request: TaskCreateRequest) -> dict:
    return {"task": runner.run(request.question)}


@app.get("/api/tasks/{task_id}/interactions")
def task_interactions(task_id: str) -> dict:
    return {"interactions": control_plane.interactions_for_task(task_id)}


@app.get("/api/interactions/{interaction_id}")
def interaction(interaction_id: str) -> dict:
    record = control_plane.interaction(interaction_id)
    return {"interaction": record}


@app.get("/api/tasks/{task_id}/trace")
def conversation_trace(task_id: str) -> dict:
    return {"trace": control_plane.conversation_trace(task_id)}


@app.get("/api/tasks/{task_id}/conversation")
def task_conversation(task_id: str) -> dict:
    trace = control_plane.conversation_trace(task_id)
    return {"conversation": build_conversation(trace)}


@app.get("/api/tasks/{task_id}/route-audit")
def task_route_audit(task_id: str) -> dict:
    return {"route_audit": [row for row in control_plane.route_audit() if row["task_id"] == task_id]}


@app.get("/api/events-log")
def events_log(since: str | None = None) -> dict:
    return {"events": control_plane.notifications_since(since)}


@app.get("/api/events")
async def events(since: str | None = None) -> StreamingResponse:
    async def stream():
        last_id = since
        while True:
            for notification in control_plane.notifications_since(last_id):
                last_id = notification["notification_id"]
                yield f"id: {last_id}\nevent: {notification['event']}\ndata: {json.dumps(notification)}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream")
