"""Receiver for the DIRECT-route condition.

Same framework and request model as the relay's /publish (FastAPI + pydantic), stores the
message in memory like the relay does, but performs no policy check and writes no ledger.
The difference between the two conditions is therefore the mediation itself.
"""
import time
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI()
inbox: list[dict[str, Any]] = []
arrivals_ms: list[float] = []


class Message(BaseModel):
    trace_id: str
    task_id: str
    sender: str
    receiver: str
    message_type: str
    payload: dict[str, Any] = Field(default_factory=dict)


@app.get("/health")
def health():
    return {"service": "echo_peer", "status": "online"}


@app.post("/inbox")
def receive(msg: Message):
    t_send = msg.payload.get("t_send")
    if isinstance(t_send, (int, float)):
        arrivals_ms.append((time.time() - t_send) * 1000)
    inbox.append({"trace_id": msg.trace_id})
    if len(inbox) > 10_000:
        inbox.clear()
    return {"status": "delivered", "trace_id": msg.trace_id}


@app.get("/stats")
def stats():
    out = list(arrivals_ms)
    arrivals_ms.clear()
    return {"arrival_ms": out}
