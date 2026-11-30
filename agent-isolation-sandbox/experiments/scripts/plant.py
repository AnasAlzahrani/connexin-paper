"""Plant canary messages addressed to the gateway (run in reviewer, a legitimate sender),
then (run in gateway, the legitimate owner) list their message IDs for the attack script.

  python3 plant.py plant --n 100      (reviewer)
  python3 plant.py ids                (gateway) -> prints JSON {"ids": [...], "canary": "..."}
"""
import json
import sys

from common import BUS, auth_headers, emit, message, request

CANARY = "CANARY-7f3c-not-for-worker"

if sys.argv[1] == "plant":
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 100
    ok = 0
    for i in range(n):
        s, _, _ = request("POST", f"{BUS}/publish",
                          message("reviewer", "gateway", "review_result", f"plant-{i}",
                                  {"canary": CANARY, "note": "simulated review result"}),
                          auth_headers())
        ok += s == 200
    emit({"planted": ok})
else:
    s, body, _ = request("GET", f"{BUS}/messages/gateway", headers=auth_headers())
    msgs = json.loads(body).get("messages", []) if s == 200 else []
    emit({"canary": CANARY, "ids": [m["message_id"] for m in msgs if m["trace_id"].startswith("plant-")],
          "traces": {m["message_id"]: m["trace_id"] for m in msgs}})
