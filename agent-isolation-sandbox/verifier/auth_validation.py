import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request


GATEWAY_URL = "http://localhost:18080"
TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    sys.exit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def load_gateway_token() -> str:
    token = os.environ.get(TOKEN_ENV_VAR)
    if token:
        return token

    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{TOKEN_ENV_VAR}="):
                token = line.split("=", 1)[1].strip()
                if token and not token.startswith("<"):
                    return token

    fail(f"{TOKEN_ENV_VAR} is required for gateway auth validation")


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    token: str | None = None,
) -> tuple[int, dict]:
    data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        return exc.code, json.loads(body) if body else {}


def main() -> int:
    token = load_gateway_token()

    status_code, health = request_json(f"{GATEWAY_URL}/health")
    require(status_code == 200, "gateway health works without auth")
    require(health.get("service") == "gateway", "gateway health returns expected service")

    status_code, _ = request_json(f"{GATEWAY_URL}/run-test", method="POST", payload={})
    require(status_code == 401, "run-test rejects missing token")

    status_code, _ = request_json(
        f"{GATEWAY_URL}/run-test",
        method="POST",
        payload={},
        token="invalid-token-for-auth-validation",
    )
    require(status_code == 401, "run-test rejects wrong token")

    status_code, run_test = request_json(
        f"{GATEWAY_URL}/run-test",
        method="POST",
        payload={},
        token=token,
    )
    require(status_code == 200, "run-test accepts valid bearer token")
    require(run_test.get("publish_status") == "delivered", "run-test still delivers with valid token")

    ticket_payload = {
        "title": "Login locked after password reset",
        "description": "User reports urgent login failure and a locked account.",
        "category": "account_access",
    }

    status_code, _ = request_json(
        f"{GATEWAY_URL}/run-ticket-workflow",
        method="POST",
        payload=ticket_payload,
    )
    require(status_code == 401, "ticket workflow rejects missing token")

    status_code, _ = request_json(
        f"{GATEWAY_URL}/run-ticket-workflow",
        method="POST",
        payload=ticket_payload,
        token="invalid-token-for-auth-validation",
    )
    require(status_code == 401, "ticket workflow rejects wrong token")

    status_code, workflow = request_json(
        f"{GATEWAY_URL}/run-ticket-workflow",
        method="POST",
        payload=ticket_payload,
        token=token,
    )
    require(status_code == 200, "ticket workflow accepts valid bearer token")
    require(workflow.get("status") == "completed", "ticket workflow completes with valid token")

    print_result("PASS", "auth validation completed without printing token values")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
