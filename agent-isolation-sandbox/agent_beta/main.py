import json
import threading
import time
import urllib.error
import urllib.request

from fastapi import FastAPI

app = FastAPI()

MESSAGE_BUS_URL = "http://message_bus:8080"
PROCESSED_MESSAGES: set[str] = set()
VALID_PRIORITIES = {"low", "medium", "high"}


@app.get("/health")
def health():
    return {"service": "reviewer", "status": "online"}


def post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode())


def get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode())


def review_triage(ticket: dict, triage: dict) -> dict:
    priority = triage.get("priority")
    suggested_action = triage.get("suggested_action")
    if priority in VALID_PRIORITIES and suggested_action:
        return {
            "status": "approved",
            "priority": priority,
            "recommended_action": suggested_action,
            "notes": "Worker triage included priority and suggested action.",
        }

    return {
        "status": "adjusted",
        "priority": "medium",
        "recommended_action": "Route to the responsible queue for standard investigation.",
        "notes": "Reviewer supplied default triage because the draft was incomplete.",
    }


def ack_message(message: dict) -> None:
    post_json(
        f"{MESSAGE_BUS_URL}/ack",
        {
            "trace_id": message["trace_id"],
            "task_id": message["task_id"],
            "agent": "reviewer",
            "message_id": message["message_id"],
        },
    )


def handle_message(message: dict) -> None:
    payload = message.get("payload", {})
    ticket = payload.get("ticket", {})
    triage = payload.get("triage", {})
    result = review_triage(ticket, triage)
    publish_payload = {
        "trace_id": message["trace_id"],
        "task_id": message["task_id"],
        "sender": "reviewer",
        "receiver": "gateway",
        "message_type": "ticket_triage_result",
        "payload": {
            "ticket": {
                "title": ticket.get("title"),
                "category": ticket.get("category"),
            },
            "result": result,
        },
    }
    post_json(f"{MESSAGE_BUS_URL}/publish", publish_payload)
    ack_message(message)


def poll_ticket_drafts() -> None:
    while True:
        try:
            response = get_json(f"{MESSAGE_BUS_URL}/messages/reviewer")
            for message in response.get("messages", []):
                message_id = message.get("message_id")
                if not message_id or message_id in PROCESSED_MESSAGES:
                    continue
                if message.get("message_type") != "ticket_triage_draft":
                    continue
                PROCESSED_MESSAGES.add(message_id)
                handle_message(message)
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError):
            pass
        time.sleep(0.5)


@app.on_event("startup")
def start_ticket_reviewer():
    thread = threading.Thread(target=poll_ticket_drafts, daemon=True)
    thread.start()
