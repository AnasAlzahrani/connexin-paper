import json
import os
import sys
import urllib.error
import urllib.request


AGENT_CARD_URL = os.environ.get(
    "CONNEXIN_AGENT_CARD_URL",
    "http://localhost:18080/.well-known/agent-card.json",
)
A2A_URL = os.environ.get("CONNEXIN_A2A_URL", "http://localhost:18080/a2a")
TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"


def fail(message: str) -> None:
    print(f"FAIL: {message}")
    raise SystemExit(1)


def load_token() -> str:
    token = os.environ.get(TOKEN_ENV_VAR)
    if not token:
        fail(f"{TOKEN_ENV_VAR} is required")
    return token


def get_json(url: str) -> dict:
    request = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url: str, payload: dict, token: str) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def build_request() -> dict:
    return {
        "id": "endoglin-connexin-test-ticket",
        "method": "message/send",
        "params": {
            "metadata": {"skill": "ticket_triage"},
            "message": {
                "parts": [
                    {
                        "kind": "data",
                        "data": {
                            "title": "Login locked after password reset",
                            "description": "User reports urgent login failure and a locked account.",
                            "category": "account_access",
                        },
                    }
                ]
            },
        },
    }


def main() -> int:
    token = load_token()

    try:
        agent_card = get_json(AGENT_CARD_URL)
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
        fail(f"could not fetch Agent Card: {exc}")

    if agent_card.get("name") != "Connexin":
        fail("Agent Card did not identify Connexin")

    skills = agent_card.get("skills", [])
    if not any(skill.get("id") == "ticket_triage" for skill in skills if isinstance(skill, dict)):
        fail("Agent Card does not declare ticket_triage")

    try:
        response = post_json(A2A_URL, build_request(), token)
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
        fail(f"A2A request failed: {exc}")

    result = response.get("result", {}).get("result", {})
    status = response.get("status")
    trace_id = response.get("trace_id")
    task_id = response.get("task_id")
    reviewed_status = result.get("status")
    priority = result.get("priority")
    action = result.get("recommended_action")

    if status != "completed":
        fail("A2A response did not complete")
    if not trace_id or not task_id:
        fail("A2A response missing trace_id or task_id")
    if reviewed_status not in {"approved", "adjusted"}:
        fail("A2A response missing reviewed status")
    if priority not in {"low", "medium", "high"}:
        fail("A2A response missing reviewed priority")
    if not action:
        fail("A2A response missing recommended action")

    print("PASS: Endoglin-to-Connexin A2A request completed")
    print(f"status: {status}")
    print(f"trace_id: {trace_id}")
    print(f"task_id: {task_id}")
    print(f"reviewed_status: {reviewed_status}")
    print(f"priority: {priority}")
    print(f"recommended_action: {action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
