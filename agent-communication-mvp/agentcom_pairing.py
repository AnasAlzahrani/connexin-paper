#!/usr/bin/env python3
"""Minimal AgentCom bootstrap pairing controller.

The controller is intentionally small. It receives non-secret host requests,
requires an operator approval command, then releases only the approved host's
short-lived provisioning material over a pinned TLS channel.
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import re
import secrets
import ssl
import stat
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO


IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
CODE_PATTERN = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")
DEFAULT_STATE_FILE = Path("~/.local/share/agentcom/pairing/state.json")
DEFAULT_CLIENT_CREDENTIAL_STORE = Path("~/.local/share/agentcom/credentials")
NETBIRD_API_URL = "https://api.netbird.io"
NETBIRD_SETUP_KEY_EXPIRATION_SECONDS = 3600
ANSI_ESCAPE_PATTERN = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])")


class PairingError(ValueError):
    pass


def now() -> int:
    return int(time.time())


def sanitize(value: object, limit: int = 1000) -> str:
    text = str(value)
    text = re.sub(r"(?i)(authorization|bearer|token|secret|credential|api[_-]?key)=\S+", r"\1=[REDACTED]", text)
    if len(text) > limit:
        return text[:limit] + "...[truncated]"
    return text


def sanitize_terminal(value: object, limit: int = 240) -> str:
    """Render untrusted pairing metadata without terminal control effects."""

    text = ANSI_ESCAPE_PATTERN.sub("", str(value))
    cleaned = []
    for char in text:
        code = ord(char)
        if code in {9, 10, 13} or code < 32 or code == 127 or 0x80 <= code <= 0x9F:
            cleaned.append(" ")
        else:
            cleaned.append(char)
    rendered = " ".join("".join(cleaned).split())
    if len(rendered) > limit:
        return rendered[:limit] + "...[truncated]"
    return rendered


def require_identity(value: str, label: str) -> str:
    if not isinstance(value, str) or not IDENTITY_PATTERN.fullmatch(value):
        raise PairingError(f"{label} must use only letters, digits, '.', '_', ':', or '-' and be 1-128 characters")
    return value


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def make_pairing_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return raw[:4] + "-" + raw[4:]


def new_request_secret() -> str:
    return secrets.token_urlsafe(32)


def validate_secret_file(path: Path, label: str) -> None:
    if not path.is_file():
        raise PairingError(f"{label} file is required")
    if stat.S_IMODE(path.stat().st_mode) & (stat.S_IRWXG | stat.S_IRWXO):
        raise PairingError(f"{label} file must be mode 0600 or stricter")
    if not path.read_text(encoding="utf-8").strip():
        raise PairingError(f"{label} file must be non-empty")


def read_secret_file(path: Path, label: str) -> str:
    validate_secret_file(path, label)
    return path.read_text(encoding="utf-8").strip()


def write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content.rstrip("\n") + "\n")
    path.chmod(0o600)


def load_state(path: Path) -> dict[str, Any]:
    path = path.expanduser()
    if not path.exists():
        return {"requests": {}}
    validate_secret_file(path, "pairing state")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("requests"), dict):
        raise PairingError("pairing state is malformed")
    return data


def save_state(path: Path, state: dict[str, Any]) -> None:
    write_private_file(path.expanduser(), json.dumps(state, indent=2, sort_keys=True))


def public_request(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_id": record["request_id"],
        "pairing_code": record["pairing_code"],
        "status": record["status"],
        "created_at": record["created_at"],
        "expires_at": record["expires_at"],
        "consumed_at": record.get("consumed_at"),
        "metadata": record["metadata"],
    }


def assert_not_expired(record: dict[str, Any]) -> None:
    if record["status"] == "PENDING" and now() > int(record["expires_at"]):
        record["status"] = "EXPIRED"
        raise PairingError("PAIRING_REQUEST_EXPIRED")


def create_request(state_file: Path, payload: dict[str, Any]) -> dict[str, Any]:
    request_id = payload.get("request_id")
    secret_hash = payload.get("request_secret_sha256")
    code = payload.get("pairing_code")
    metadata = payload.get("metadata")
    ttl = int(payload.get("ttl_seconds", 900))
    if not isinstance(request_id, str) or len(request_id) < 32:
        raise PairingError("pairing request id must be high entropy")
    if not isinstance(secret_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", secret_hash):
        raise PairingError("pairing request secret proof is invalid")
    if not isinstance(code, str) or not CODE_PATTERN.fullmatch(code):
        raise PairingError("pairing code is invalid")
    if not isinstance(metadata, dict):
        raise PairingError("pairing metadata is required")
    for key in ("node_id", "agent_id", "skill_id", "network"):
        if key not in metadata:
            raise PairingError(f"metadata.{key} is required")
    require_identity(str(metadata["node_id"]), "node id")
    require_identity(str(metadata["agent_id"]), "agent id")
    require_identity(str(metadata["skill_id"]), "skill id")
    if metadata["network"] not in {"direct", "tailscale", "netbird"}:
        raise PairingError("metadata.network is unsupported")
    if not 60 <= ttl <= 3600:
        raise PairingError("pairing ttl must be between 60 and 3600 seconds")
    state = load_state(state_file)
    requests = state["requests"]
    if request_id in requests:
        raise PairingError("PAIRING_REQUEST_REPLAYED")
    if any(item.get("pairing_code") == code and item.get("status") == "PENDING" for item in requests.values()):
        raise PairingError("PAIRING_CODE_COLLISION")
    record = {
        "request_id": request_id,
        "request_secret_sha256": secret_hash,
        "pairing_code": code,
        "status": "PENDING",
        "created_at": now(),
        "expires_at": now() + ttl,
        "metadata": metadata,
        "provisioning": None,
    }
    requests[request_id] = record
    save_state(state_file, state)
    return public_request(record)


def find_by_code(state: dict[str, Any], code: str) -> dict[str, Any]:
    for record in state["requests"].values():
        if record.get("pairing_code") == code:
            assert_not_expired(record)
            return record
    raise PairingError("PAIRING_REQUEST_NOT_FOUND")


def require_pending(record: dict[str, Any]) -> None:
    assert_not_expired(record)
    if record["status"] != "PENDING":
        raise PairingError(f"PAIRING_REQUEST_NOT_PENDING: {record['status']}")


def expire_pending_requests(state: dict[str, Any]) -> bool:
    changed = False
    current = now()
    for record in state["requests"].values():
        if record.get("status") == "PENDING" and current > int(record.get("expires_at", 0)):
            record["status"] = "EXPIRED"
            changed = True
    return changed


def pending_requests(state_file: Path) -> list[dict[str, Any]]:
    state = load_state(state_file)
    if expire_pending_requests(state):
        save_state(state_file, state)
    records = [record for record in state["requests"].values() if record.get("status") == "PENDING"]
    return sorted(records, key=lambda item: (int(item.get("created_at", 0)), str(item.get("pairing_code", ""))))


class NetBirdApiClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 10.0, opener: object | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.opener = opener or urllib.request

    def _request(self, method: str, path: str, payload: dict[str, object] | None = None) -> object:
        body = None if payload is None else json.dumps(payload, sort_keys=True).encode("utf-8")
        headers = {"Accept": "application/json", "Authorization": "Token " + self.token}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self.opener.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403}:
                raise PairingError("NETBIRD_API_AUTH_FAILED") from exc
            raise PairingError("NETBIRD_SETUP_KEY_CREATE_FAILED") from exc
        except (OSError, TimeoutError) as exc:
            raise PairingError("NETBIRD_SETUP_KEY_CREATE_FAILED") from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PairingError("NETBIRD_SETUP_KEY_CREATE_FAILED") from exc

    def create_one_off_setup_key(self, *, name: str, auto_groups: list[str]) -> dict[str, str]:
        data = self._request(
            "POST",
            "/api/setup-keys",
            {
                "name": name,
                "type": "one-off",
                "expires_in": NETBIRD_SETUP_KEY_EXPIRATION_SECONDS,
                "auto_groups": auto_groups,
                "usage_limit": 1,
                "ephemeral": False,
                "allow_extra_dns_labels": False,
            },
        )
        if not isinstance(data, dict):
            raise PairingError("NETBIRD_SETUP_KEY_CREATE_FAILED")
        key_id = data.get("id")
        setup_key = data.get("key")
        if data.get("type") != "one-off" or data.get("ephemeral") is not False:
            raise PairingError("NETBIRD_SETUP_KEY_CREATE_FAILED")
        if not isinstance(key_id, (str, int)) or not isinstance(setup_key, str) or not setup_key.strip() or any(char.isspace() for char in setup_key):
            raise PairingError("NETBIRD_SETUP_KEY_CREATE_FAILED")
        return {"id": str(key_id), "key": setup_key}

    def delete_setup_key(self, key_id: str) -> bool:
        try:
            self._request("DELETE", f"/api/setup-keys/{key_id}")
            return True
        except PairingError:
            return False


def approve_request(
    state_file: Path,
    code: str,
    *,
    client_credential_store: Path,
    netbird_api_token_file: Path | None = None,
    netbird_auto_groups: list[str] | None = None,
    netbird_api_url: str = NETBIRD_API_URL,
    api_client: NetBirdApiClient | None = None,
) -> dict[str, Any]:
    state = load_state(state_file)
    record = find_by_code(state, code)
    require_pending(record)
    metadata = record["metadata"]
    agent_id = require_identity(str(metadata["agent_id"]), "agent id")
    credential = secrets.token_urlsafe(32)
    provisioning: dict[str, Any] = {
        "agentcom_credential": credential,
        "netbird_setup_key": None,
        "netbird_setup_key_id": None,
    }
    if metadata.get("network") == "netbird" and metadata.get("netbird_setup_required"):
        if api_client is None:
            if netbird_api_token_file is None:
                raise PairingError("NETBIRD_API_TOKEN_REQUIRED")
            token = read_secret_file(netbird_api_token_file.expanduser(), "NetBird API token")
            api_client = NetBirdApiClient(netbird_api_url, token)
        created = api_client.create_one_off_setup_key(name="agentcom-" + agent_id + "-" + str(now()), auto_groups=netbird_auto_groups or [])
        provisioning["netbird_setup_key"] = created["key"]
        provisioning["netbird_setup_key_id"] = created["id"]
        record["netbird_setup_key_id"] = created["id"]
        record["netbird_key_state"] = "CREATED_UNUSED"
    client_path = client_credential_store.expanduser() / f"{agent_id}.credential"
    write_private_file(client_path, credential)
    record["status"] = "APPROVED"
    record["approved_at"] = now()
    record["provisioning"] = provisioning
    save_state(state_file, state)
    return public_request(record)


def reject_request(state_file: Path, code: str) -> dict[str, Any]:
    state = load_state(state_file)
    record = find_by_code(state, code)
    require_pending(record)
    record["status"] = "REJECTED"
    record["rejected_at"] = now()
    save_state(state_file, state)
    return public_request(record)


def consume_request(state_file: Path, request_id: str, request_secret: str) -> dict[str, Any]:
    state = load_state(state_file)
    record = state["requests"].get(request_id)
    if not isinstance(record, dict):
        raise PairingError("PAIRING_REQUEST_NOT_FOUND")
    if not secrets.compare_digest(record["request_secret_sha256"], sha256_text(request_secret)):
        raise PairingError("PAIRING_REQUEST_UNAUTHORIZED")
    assert_not_expired(record)
    if record["status"] in {"PENDING", "REJECTED", "EXPIRED"}:
        save_state(state_file, state)
        return {"status": record["status"], "request": public_request(record)}
    if record["status"] != "APPROVED" or not isinstance(record.get("provisioning"), dict):
        raise PairingError("PAIRING_REQUEST_ALREADY_CONSUMED")
    provisioning = dict(record["provisioning"])
    record["status"] = "CONSUMED"
    record["consumed_at"] = now()
    record["provisioning"] = None
    save_state(state_file, state)
    return {"status": "APPROVED", "request": public_request(record), "provisioning": provisioning}


def update_netbird_key_state(
    state_file: Path,
    request_id: str,
    request_secret: str,
    lifecycle: str,
    *,
    api_client: NetBirdApiClient | None = None,
) -> dict[str, Any]:
    if lifecycle not in {"consumed", "unused"}:
        raise PairingError("NETBIRD_KEY_STATE_INVALID")
    state = load_state(state_file)
    record = state["requests"].get(request_id)
    if not isinstance(record, dict):
        raise PairingError("PAIRING_REQUEST_NOT_FOUND")
    if not secrets.compare_digest(record["request_secret_sha256"], sha256_text(request_secret)):
        raise PairingError("PAIRING_REQUEST_UNAUTHORIZED")
    key_id = record.get("netbird_setup_key_id")
    if not key_id:
        return {"status": "NO_NETBIRD_KEY"}
    if record.get("netbird_key_state") == "CONSUMED":
        return {"status": "CONSUMED"}
    if lifecycle == "consumed":
        record["netbird_key_state"] = "CONSUMED"
        record["netbird_key_consumed_at"] = now()
        save_state(state_file, state)
        return {"status": "CONSUMED"}
    deleted = False
    if api_client is not None:
        deleted = api_client.delete_setup_key(str(key_id))
    record["netbird_key_state"] = "UNUSED_DELETE_ATTEMPTED"
    record["netbird_key_delete_attempted_at"] = now()
    record["netbird_key_deleted"] = deleted
    save_state(state_file, state)
    return {"status": "UNUSED_DELETE_ATTEMPTED", "deleted": deleted}


def format_expiry(expires_at: object) -> str:
    remaining = max(0, int(expires_at) - now())
    minutes = remaining // 60
    seconds = remaining % 60
    if minutes:
        return f"{minutes} minutes {seconds} seconds"
    return f"{seconds} seconds"


def render_operator_request(record: dict[str, Any], output: TextIO) -> None:
    metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    network = sanitize_terminal(metadata.get("network", "unknown"), 40)
    setup_required = bool(metadata.get("netbird_setup_required"))
    output.write("\n")
    output.write("--------------------------------------------------\n")
    output.write("Incoming AgentCom Pairing Request\n")
    output.write("--------------------------------------------------\n\n")
    output.write("Agent:\n")
    output.write(sanitize_terminal(metadata.get("display_name") or metadata.get("agent_id") or "Unknown Agent") + "\n\n")
    output.write("Capability:\n")
    output.write(sanitize_terminal(metadata.get("capability_description") or "Not provided") + "\n\n")
    output.write("Requested network:\n")
    output.write(network + "\n\n")
    output.write("Network enrollment required:\n")
    output.write(("Yes" if setup_required else "No") + "\n\n")
    output.write("Pairing code:\n")
    output.write(sanitize_terminal(record.get("pairing_code"), 32) + "\n\n")
    output.write("Expires in:\n")
    output.write(format_expiry(record.get("expires_at", 0)) + "\n")
    output.flush()


def prompt_for_approval(record: dict[str, Any], input_fn: Callable[[str], str], output: TextIO) -> bool:
    try:
        answer = input_fn("\nApprove this Agent? [y/N]: ")
    except EOFError:
        output.write("\nNo approval received; rejecting request.\n")
        output.flush()
        return False
    if answer in {"y", "Y"}:
        return True
    return False


def handle_operator_request(
    state_file: Path,
    record: dict[str, Any],
    *,
    client_credential_store: Path,
    netbird_api_token_file: Path | None = None,
    netbird_auto_groups: list[str] | None = None,
    netbird_api_url: str = NETBIRD_API_URL,
    api_client: NetBirdApiClient | None = None,
    input_fn: Callable[[str], str] = input,
    output: TextIO = sys.stdout,
) -> str:
    render_operator_request(record, output)
    approve = prompt_for_approval(record, input_fn, output)
    code = str(record.get("pairing_code", ""))
    try:
        if approve:
            approve_request(
                state_file,
                code,
                client_credential_store=client_credential_store,
                netbird_api_token_file=netbird_api_token_file,
                netbird_auto_groups=netbird_auto_groups or [],
                netbird_api_url=netbird_api_url,
                api_client=api_client,
            )
            output.write("Pairing request approved.\n")
            output.flush()
            return "APPROVED"
        reject_request(state_file, code)
        output.write("Pairing request rejected.\n")
        output.flush()
        return "REJECTED"
    except PairingError as exc:
        message = str(exc)
        if "EXPIRED" in message:
            output.write("Request expired.\n")
            output.flush()
            return "EXPIRED"
        if "NOT_PENDING" in message:
            output.write(f"Request state changed: {sanitize_terminal(message, 120)}\n")
            output.flush()
            return "STATE_CHANGED"
        raise


def operator_console(
    state_file: Path,
    *,
    client_credential_store: Path = DEFAULT_CLIENT_CREDENTIAL_STORE,
    netbird_api_token_file: Path | None = None,
    netbird_auto_groups: list[str] | None = None,
    netbird_api_url: str = NETBIRD_API_URL,
    poll_interval: float = 2.0,
    once: bool = False,
    max_requests: int | None = None,
    input_fn: Callable[[str], str] = input,
    output: TextIO = sys.stdout,
    api_client: NetBirdApiClient | None = None,
) -> int:
    output.write("Waiting for Agent connections...\n")
    output.flush()
    seen: set[str] = set()
    handled = 0
    while True:
        for record in pending_requests(state_file):
            request_id = str(record.get("request_id", ""))
            if request_id in seen:
                continue
            seen.add(request_id)
            handle_operator_request(
                state_file,
                record,
                client_credential_store=client_credential_store,
                netbird_api_token_file=netbird_api_token_file,
                netbird_auto_groups=netbird_auto_groups or [],
                netbird_api_url=netbird_api_url,
                api_client=api_client,
                input_fn=input_fn,
                output=output,
            )
            handled += 1
            if max_requests is not None and handled >= max_requests:
                return 0
        if once:
            return 0
        time.sleep(poll_interval)


def json_response(handler: http.server.BaseHTTPRequestHandler, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, sort_keys=True).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def make_handler(state_file: Path, api_client: NetBirdApiClient | None = None) -> type[http.server.BaseHTTPRequestHandler]:
    class PairingHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            sys.stderr.write("agentcom-pairing: " + sanitize(format % args, 300) + "\n")

        def do_POST(self) -> None:
            try:
                if self.path.startswith("/v1/pairing-requests/") and self.path.endswith("/netbird-consumed"):
                    request_id = self.path.removeprefix("/v1/pairing-requests/").removesuffix("/netbird-consumed")
                    auth = self.headers.get("Authorization", "")
                    if not auth.startswith("Bearer "):
                        raise PairingError("PAIRING_REQUEST_UNAUTHORIZED")
                    json_response(self, 200, update_netbird_key_state(state_file, request_id, auth.removeprefix("Bearer ").strip(), "consumed", api_client=api_client))
                    return
                if self.path.startswith("/v1/pairing-requests/") and self.path.endswith("/netbird-unused"):
                    request_id = self.path.removeprefix("/v1/pairing-requests/").removesuffix("/netbird-unused")
                    auth = self.headers.get("Authorization", "")
                    if not auth.startswith("Bearer "):
                        raise PairingError("PAIRING_REQUEST_UNAUTHORIZED")
                    json_response(self, 200, update_netbird_key_state(state_file, request_id, auth.removeprefix("Bearer ").strip(), "unused", api_client=api_client))
                    return
                if self.path == "/v1/pairing-requests":
                    length = int(self.headers.get("Content-Length", "0"))
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                    json_response(self, 201, create_request(state_file, payload))
                    return
                raise PairingError("not found")
            except Exception as exc:
                json_response(self, 400, {"error": sanitize(exc)})

        def do_GET(self) -> None:
            try:
                prefix = "/v1/pairing-requests/"
                if not self.path.startswith(prefix):
                    raise PairingError("not found")
                request_id = self.path[len(prefix) :]
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer "):
                    raise PairingError("PAIRING_REQUEST_UNAUTHORIZED")
                json_response(self, 200, consume_request(state_file, request_id, auth.removeprefix("Bearer ").strip()))
            except Exception as exc:
                json_response(self, 400, {"error": sanitize(exc)})

    return PairingHandler


def serve(state_file: Path, host: str, port: int, cert_file: Path, key_file: Path, api_client: NetBirdApiClient | None = None) -> None:
    state_file = state_file.expanduser()
    state_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    server = http.server.ThreadingHTTPServer((host, port), make_handler(state_file, api_client=api_client))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert_file), str(key_file))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    print(f"AgentCom pairing controller listening on https://{host}:{port}")
    server.serve_forever()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom-pairing")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)
    sub = parser.add_subparsers(dest="command", required=True)
    server = sub.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=18444)
    server.add_argument("--cert-file", type=Path, required=True)
    server.add_argument("--key-file", type=Path, required=True)
    server.add_argument("--netbird-api-token-file", type=Path)
    server.add_argument("--netbird-api-url", default=NETBIRD_API_URL)
    sub.add_parser("list")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("code")
    approve = sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--client-credential-store", type=Path, default=DEFAULT_CLIENT_CREDENTIAL_STORE)
    approve.add_argument("--netbird-api-token-file", type=Path)
    approve.add_argument("--netbird-auto-group", action="append", default=[])
    approve.add_argument("--netbird-api-url", default=NETBIRD_API_URL)
    reject = sub.add_parser("reject")
    reject.add_argument("code")
    operator = sub.add_parser("operator")
    operator.add_argument("--client-credential-store", type=Path, default=DEFAULT_CLIENT_CREDENTIAL_STORE)
    operator.add_argument("--netbird-api-token-file", type=Path)
    operator.add_argument("--netbird-auto-group", action="append", default=[])
    operator.add_argument("--netbird-api-url", default=NETBIRD_API_URL)
    operator.add_argument("--poll-interval", type=float, default=2.0)
    operator.add_argument("--once", action="store_true", help="process currently pending requests once, then exit")
    operator.add_argument("--max-requests", type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "serve":
            api_client = None
            if args.netbird_api_token_file is not None:
                token = read_secret_file(args.netbird_api_token_file.expanduser(), "NetBird API token")
                api_client = NetBirdApiClient(args.netbird_api_url, token)
            serve(args.state_file, args.host, args.port, args.cert_file, args.key_file, api_client=api_client)
            return 0
        state = load_state(args.state_file)
        if args.command == "list":
            for record in state["requests"].values():
                try:
                    assert_not_expired(record)
                except PairingError:
                    pass
                print(json.dumps(public_request(record), sort_keys=True))
            save_state(args.state_file, state)
            return 0
        if args.command == "inspect":
            record = find_by_code(state, args.code)
            print(json.dumps(public_request(record), indent=2, sort_keys=True))
            return 0
        if args.command == "approve":
            result = approve_request(
                args.state_file,
                args.code,
                client_credential_store=args.client_credential_store,
                netbird_api_token_file=args.netbird_api_token_file,
                netbird_auto_groups=args.netbird_auto_group,
                netbird_api_url=args.netbird_api_url,
            )
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.command == "reject":
            print(json.dumps(reject_request(args.state_file, args.code), sort_keys=True))
            return 0
        if args.command == "operator":
            return operator_console(
                args.state_file,
                client_credential_store=args.client_credential_store,
                netbird_api_token_file=args.netbird_api_token_file,
                netbird_auto_groups=args.netbird_auto_group,
                netbird_api_url=args.netbird_api_url,
                poll_interval=args.poll_interval,
                once=args.once,
                max_requests=args.max_requests,
            )
        raise PairingError("unsupported command")
    except Exception as exc:
        print(f"agentcom-pairing: {sanitize(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
