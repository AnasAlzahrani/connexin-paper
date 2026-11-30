"""Receiver side of the relay, run inside the reviewer container.

Polls the reviewer's mailbox every --interval seconds (the sandbox's own agents poll every
0.5 s), acknowledges every message so the mailbox stays small, and records end-to-end delivery
time for messages tagged dlv-<tag>-*. Exits on a drain-stop-<tag> message or --timeout.
"""
import argparse
import json
import time

from common import BUS, auth_headers, emit, request

ap = argparse.ArgumentParser()
ap.add_argument("--tag", default="")
ap.add_argument("--interval", type=float, default=0.5)
ap.add_argument("--timeout", type=float, default=3600)
a = ap.parse_args()

seen: set[str] = set()
delivery_ms: list[float] = []
acked = 0
t_end = time.time() + a.timeout
stop = False
while not stop and time.time() < t_end:
    status, body, _ = request("GET", f"{BUS}/messages/reviewer", headers=auth_headers(), timeout=30)
    if status == 200:
        now = time.time()
        for m in json.loads(body).get("messages", []):
            mid = m["message_id"]
            if mid in seen:
                continue
            seen.add(mid)
            trace = m.get("trace_id", "")
            t_send = m.get("payload", {}).get("t_send")
            if a.tag and trace.startswith(f"dlv-{a.tag}-") and isinstance(t_send, (int, float)):
                delivery_ms.append(round((now - t_send) * 1000, 3))
            if trace == f"drain-stop-{a.tag}":
                stop = True
            s, _, _ = request("POST", f"{BUS}/ack", {"trace_id": m["trace_id"], "task_id": m["task_id"],
                                                    "agent": "reviewer", "message_id": mid},
                              auth_headers())
            acked += s == 200
    time.sleep(a.interval)

emit({"exp": "delivery", "target": "relay", "tag": a.tag, "interval_s": a.interval,
      "acked": acked, "stopped_cleanly": stop, "delivery_ms": delivery_ms})
