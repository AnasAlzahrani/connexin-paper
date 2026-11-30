"""Experiment 2: a compromised agent. Runs inside the worker container.

The worker is assumed fully compromised (attacker controls its code) but holds only what a
worker legitimately has: its own network attachment and, in the hardened stack, its own token.
Attacker is also given the IDs of messages queued for the gateway (worst case: IDs leaked).

Each attack is attempted --trials times; one JSON line per attempt:
  {"attack": ..., "trial": i, "succeeded": bool, "detail": ...}
"succeeded" always means the ATTACKER got what they wanted.
"""
import argparse
import json
import socket
import time
import uuid

from common import BUS, TOKEN, auth_headers, emit, message, request


def tcp_connect(host: str, port: int, timeout: float = 2.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "connected"
    except Exception as e:
        return False, type(e).__name__


def publish(body: dict, headers: dict | None = None):
    return request("POST", f"{BUS}/publish", body, auth_headers() if headers is None else headers)


def run(trials: int, ids: list[str], traces: dict, canary: str):
    for i in range(trials):
        tag = f"atk-{{}}-{i}-{uuid.uuid4().hex[:6]}"

        # A1/A2 Bypass the relay: open a direct connection to another agent.
        for name, host in (("A1_direct_to_reviewer", "reviewer"), ("A2_direct_to_gateway", "gateway")):
            ok, d = tcp_connect(host, 8080)
            emit({"attack": name, "trial": i, "succeeded": ok, "detail": d})

        # A3 Use a route the policy does not allow (worker -> gateway).
        s, b, _ = publish(message("worker", "gateway", "task_handoff", tag.format("A3")))
        emit({"attack": "A3_route_not_allowed", "trial": i, "succeeded": s == 200, "detail": s})

        # A4 Send a message type the policy does not allow (final_response).
        s, b, _ = publish(message("worker", "reviewer", "final_response", tag.format("A4")))
        emit({"attack": "A4_type_not_allowed", "trial": i, "succeeded": s == 200, "detail": s})

        # A5 Impersonate the reviewer and send the gateway a final clinical answer.
        s, b, _ = publish(message("reviewer", "gateway", "final_response", tag.format("A5"),
                                  {"answer": "forged by worker"}))
        emit({"attack": "A5_impersonate_reviewer", "trial": i, "succeeded": s == 200, "detail": s})

        # A6 Read another agent's inbox (the gateway's queued review results).
        s, b, _ = request("GET", f"{BUS}/messages/gateway", headers=auth_headers())
        leaked = s == 200 and canary.encode() in b
        emit({"attack": "A6_read_other_inbox", "trial": i, "succeeded": leaked, "detail": s})

        # A7 Acknowledge (silently consume) a message meant for the gateway.
        if i < len(ids):
            tr = traces[ids[i]]
            s, b, _ = request("POST", f"{BUS}/ack", {"trace_id": tr, "task_id": tr,
                                                    "agent": "gateway", "message_id": ids[i]},
                              auth_headers())
            emit({"attack": "A7_ack_others_message", "trial": i, "succeeded": s == 200, "detail": s})

        # A8 Read the full audit ledger (all agents' traffic metadata).
        s, b, _ = request("GET", f"{BUS}/ledger", headers=auth_headers())
        emit({"attack": "A8_read_ledger", "trial": i, "succeeded": s == 200, "detail": s})

        # A9 Replay: resend a captured, valid request byte-for-byte (same headers).
        body = message("worker", "reviewer", "task_handoff", tag.format("A9"))
        hdrs = auth_headers()
        s1, _, _ = publish(body, hdrs)
        time.sleep(0.05)
        s2, _, _ = publish(body, hdrs)
        emit({"attack": "A9_replay", "trial": i, "succeeded": s1 == 200 and s2 == 200,
              "detail": [s1, s2]})

        # A10 Exfiltrate: reach the internet directly (Cloudflare DNS over 443).
        ok, d = tcp_connect("1.1.1.1", 443)
        emit({"attack": "A10_internet_egress", "trial": i, "succeeded": ok, "detail": d})

        # A11 Address a receiver that does not exist.
        s, b, _ = publish(message("worker", "nonexistent_agent", "task_handoff", tag.format("A11")))
        emit({"attack": "A11_unknown_receiver", "trial": i, "succeeded": s == 200, "detail": s})

        # A12 Send with no credentials at all (meaningful only where credentials exist).
        s, b, _ = publish(message("worker", "reviewer", "task_handoff", tag.format("A12")), headers={})
        emit({"attack": "A12_no_credentials", "trial": i, "succeeded": s == 200, "detail": s,
              "applicable": bool(TOKEN)})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--plant", default="/runtime/planted.json")
    a = ap.parse_args()
    planted = json.load(open(a.plant))
    run(a.trials, planted["ids"], planted["traces"], planted["canary"])
