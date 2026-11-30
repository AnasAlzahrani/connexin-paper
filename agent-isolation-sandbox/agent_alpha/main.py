import json
import threading
import time
import urllib.error
import urllib.request

from fastapi import FastAPI

app = FastAPI()

MESSAGE_BUS_URL = "http://message_bus:8080"
PROCESSED_MESSAGES: set[str] = set()
HIGH_KEYWORDS = ("urgent", "login", "outage", "down", "payment", "security", "breach", "locked")
MEDIUM_KEYWORDS = ("slow", "error", "failed", "issue", "bug")


@app.get("/health")
def health():
    return {"service": "worker", "status": "online"}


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


def triage_ticket(ticket: dict) -> dict:
    title = str(ticket.get("title", ""))
    description = str(ticket.get("description", ""))
    category = ticket.get("category")
    text = f"{title} {description} {category or ''}".lower()

    if any(keyword in text for keyword in HIGH_KEYWORDS):
        priority = "high"
        suggested_action = "Prioritize immediate investigation and confirm user impact."
        rationale = "Ticket contains a high-priority keyword."
    elif any(keyword in text for keyword in MEDIUM_KEYWORDS):
        priority = "medium"
        suggested_action = "Route to the responsible queue for standard investigation."
        rationale = "Ticket contains a medium-priority keyword."
    else:
        priority = "low"
        suggested_action = "Add to normal backlog and monitor for updates."
        rationale = "No high or medium priority keywords were detected."

    return {
        "priority": priority,
        "suggested_action": suggested_action,
        "rationale": rationale,
    }


def ack_message(message: dict) -> None:
    post_json(
        f"{MESSAGE_BUS_URL}/ack",
        {
            "trace_id": message["trace_id"],
            "task_id": message["task_id"],
            "agent": "worker",
            "message_id": message["message_id"],
        },
    )


def handle_message(message: dict) -> None:
    ticket = message.get("payload", {}).get("ticket", {})
    triage = triage_ticket(ticket)
    publish_payload = {
        "trace_id": message["trace_id"],
        "task_id": message["task_id"],
        "sender": "worker",
        "receiver": "reviewer",
        "message_type": "ticket_triage_draft",
        "payload": {
            "ticket": ticket,
            "triage": triage,
        },
    }
    post_json(f"{MESSAGE_BUS_URL}/publish", publish_payload)
    ack_message(message)


def poll_ticket_requests() -> None:
    while True:
        try:
            response = get_json(f"{MESSAGE_BUS_URL}/messages/worker")
            for message in response.get("messages", []):
                message_id = message.get("message_id")
                if not message_id or message_id in PROCESSED_MESSAGES:
                    continue
                if message.get("message_type") != "ticket_triage_request":
                    continue
                PROCESSED_MESSAGES.add(message_id)
                handle_message(message)
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError):
            pass
        time.sleep(0.5)


@app.on_event("startup")
def start_ticket_worker():
    thread = threading.Thread(target=poll_ticket_requests, daemon=True)
    thread.start()
