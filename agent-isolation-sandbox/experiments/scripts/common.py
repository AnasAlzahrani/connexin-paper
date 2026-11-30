"""Shared helpers for the Connexin experiments. Runs inside the agent containers (stdlib only).

Agents in the sandbox talk HTTP with urllib and open a new connection per request; the
experiments do the same so measured costs match how the agents actually behave.
"""
import json
import os
import time
import urllib.error
import urllib.request
import uuid

BUS = os.environ.get("BUS_URL", "http://message_bus:8080")
ECHO = os.environ.get("ECHO_URL", "http://echo_peer:8080")
TOKEN = os.environ.get("AGENT_TOKEN")  # set only in the hardened stack


def auth_headers(nonce: str | None = None, ts: float | None = None) -> dict:
    """Headers a correctly-behaving agent sends. Empty token -> baseline behaviour (no auth)."""
    if not TOKEN:
        return {}
    return {
        "Authorization": f"Bearer {TOKEN}",
        "X-Nonce": nonce or uuid.uuid4().hex,
        "X-Timestamp": repr(ts if ts is not None else time.time()),
    }


def request(method: str, url: str, body: dict | None = None, headers: dict | None = None,
            timeout: float = 5.0) -> tuple[int, bytes, float]:
    """Returns (status, body, elapsed_ms). status 0 = connection-level failure."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = resp.read()
            return resp.status, out, (time.perf_counter() - t0) * 1000
    except urllib.error.HTTPError as e:
        return e.code, e.read(), (time.perf_counter() - t0) * 1000
    except Exception as e:  # DNS failure, refused, unreachable, timeout
        return 0, type(e).__name__.encode(), (time.perf_counter() - t0) * 1000


def message(sender: str, receiver: str, mtype: str, trace: str, payload: dict | None = None) -> dict:
    return {"trace_id": trace, "task_id": trace, "sender": sender, "receiver": receiver,
            "message_type": mtype, "payload": payload or {}}


def emit(obj) -> None:
    print(json.dumps(obj), flush=True)
