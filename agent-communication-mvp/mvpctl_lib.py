from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable


DEFAULT_BASE_URL = "http://127.0.0.1:18081"
MAX_FIELD = 180
ANSI_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
SECRET_KEY_RE = re.compile(r"(authorization|bearer|token|secret|password|api[_-]?key|signature)", re.I)


def sanitize(value: Any, limit: int = MAX_FIELD) -> str:
    text = "" if value is None else str(value)
    text = ANSI_RE.sub("", text)
    text = CONTROL_RE.sub("", text)
    text = text.replace("\r", " ").replace("\n", " ")
    if SECRET_KEY_RE.search(text):
        text = SECRET_KEY_RE.sub("[REDACTED]", text)
    if len(text) > limit:
        return text[: limit - 15] + "...[truncated]"
    return text


def sanitize_label(value: Any, limit: int = 18) -> str:
    text = "" if value is None else str(value)
    text = ANSI_RE.sub("", text)
    text = CONTROL_RE.sub("", text)
    text = text.replace("\r", " ").replace("\n", " ")
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def safe_summary(value: Any) -> str:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if SECRET_KEY_RE.search(str(key)):
                cleaned[key] = "[REDACTED]"
            elif isinstance(item, (dict, list)):
                cleaned[key] = safe_summary(item)
            else:
                cleaned[key] = sanitize(item, 80)
        return sanitize(json.dumps(cleaned, sort_keys=True), MAX_FIELD)
    return sanitize(value)


def request_json(method: str, path: str, base_url: str = DEFAULT_BASE_URL) -> dict[str, Any]:
    request = urllib.request.Request(f"{base_url}{path}", method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{exc.code} {exc.reason}: {exc.read().decode('utf-8', errors='replace')}") from exc
    except OSError as exc:
        raise RuntimeError(str(exc)) from exc


def newest_event_id(base_url: str = DEFAULT_BASE_URL) -> str | None:
    data = request_json("GET", "/api/events-log", base_url)
    events = data.get("events", [])
    if not events:
        return None
    return events[-1].get("notification_id")


def box(title: str, rows: Iterable[tuple[str, Any]], bell: bool = False) -> str:
    width = 96
    top = f"╭─ {title} " + "─" * max(0, width - len(title) - 4) + "╮"
    lines = ["\a" + top if bell else top]
    for label, value in rows:
        body = f"{sanitize_label(label, 18):<18} {sanitize(value, 72)}"
        lines.append(f"│ {body:<94} │")
    lines.append("╰" + "─" * (width + 1) + "╯")
    return "\n".join(lines)


def event_title(event: str, data: dict[str, Any]) -> str:
    status = data.get("status")
    if event == "connection.requested":
        return "INCOMING A2A CONNECTION"
    if event == "connection.approved":
        return "CONNECTION APPROVED"
    if event == "connection.denied":
        return "CONNECTION REJECTED"
    if event == "message.routed":
        return "INCOMING AGENT MESSAGE"
    if event == "interaction.status_changed":
        if status == "received":
            return "MESSAGE ACKNOWLEDGEMENT"
        if status == "processing":
            return "AGENT PROCESSING"
        if status == "responded":
            return "AGENT RESPONSE"
        if status in {"failed", "rejected"}:
            return "MESSAGE FAILURE"
        return "MESSAGE STATUS"
    if event == "task.state_changed":
        state = data.get("state")
        return "TASK FAILED" if state == "failed" else "TASK COMPLETED" if state == "completed" else "TASK STATE"
    if event == "route.denied":
        return "ROUTE DENIED"
    if event == "replay.rejected":
        return "REPLAY ATTEMPT"
    if event == "identity.invalid":
        return "INVALID IDENTITY"
    if event == "signature.invalid":
        return "INVALID SIGNATURE"
    return "MVP EVENT"


def format_event(notification: dict[str, Any], bell: bool = False) -> str:
    event = notification.get("event", "")
    data = notification.get("data", {})
    rows: list[tuple[str, Any]] = [
        ("Event ID:", notification.get("notification_id")),
        ("Source:", "SIMULATED LOCAL EVENT"),
        ("Created:", notification.get("created_at")),
    ]
    if event.startswith("connection."):
        rows.extend(
            [
                ("From:", data.get("requester", "local synthetic")),
                ("Agent:", data.get("requester", "unknown")),
                ("To:", data.get("target", "unknown")),
                ("Identity:", "SIMULATED LOCAL EVENT"),
                ("Request ID:", data.get("request_id")),
                ("Status:", "WAITING FOR APPROVAL" if event == "connection.requested" else event.split(".")[-1].upper()),
            ]
        )
    elif event == "interaction.status_changed":
        rows.extend(
            [
                ("Sender:", data.get("sender")),
                ("Receiver:", data.get("receiver")),
                ("Message type:", data.get("message_type")),
                ("Task ID:", notification.get("task_id")),
                ("Summary:", data.get("response_summary") or data.get("request_summary")),
                ("Signature:", "SIMULATED LOCAL EVENT"),
                ("Status:", data.get("status")),
            ]
        )
    elif event == "message.routed":
        rows.extend(
            [
                ("Sender:", data.get("sender")),
                ("Receiver:", data.get("receiver")),
                ("Message type:", data.get("message_type")),
                ("Task ID:", notification.get("task_id")),
                ("Signature:", "SIMULATED LOCAL EVENT"),
            ]
        )
    elif event in {"route.denied", "replay.rejected", "identity.invalid", "signature.invalid"}:
        rows.extend(
            [
                ("Sender:", data.get("sender")),
                ("Receiver:", data.get("receiver")),
                ("Message type:", data.get("message_type")),
                ("Reason:", data.get("reason") or data.get("error")),
                ("Identity:", data.get("identity_status", "SIMULATED LOCAL EVENT")),
            ]
        )
    else:
        rows.append(("Details:", safe_summary(data)))
    rendered = box(event_title(event, data), rows, bell=bell)
    if event == "connection.requested" and data.get("request_id"):
        rendered += f"\n\nApprove: ./mvpctl approve {sanitize(data['request_id'])}\nReject:  ./mvpctl reject {sanitize(data['request_id'])}"
    return rendered


def parse_sse_lines(lines: Iterable[str]) -> Iterable[dict[str, Any]]:
    event_id = None
    event = None
    data_lines: list[str] = []
    for raw in lines:
        line = raw.rstrip("\n")
        if not line:
            if data_lines:
                payload = json.loads("\n".join(data_lines))
                if event_id:
                    payload.setdefault("notification_id", event_id)
                if event:
                    payload.setdefault("event", event)
                yield payload
            event_id = None
            event = None
            data_lines = []
            continue
        if line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())


def follow_events(base_url: str, since: str | None = None) -> Iterable[dict[str, Any]]:
    path = "/api/events" + (f"?since={urllib.parse.quote(since)}" if since else "")
    request = urllib.request.Request(f"{base_url}{path}", method="GET")
    with urllib.request.urlopen(request, timeout=None) as response:
        for notification in parse_sse_lines((line.decode("utf-8", errors="replace") for line in response)):
            yield notification


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mvpctl", description="Operator controls for the local Agent Communication MVP.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Local MVP base URL. Defaults to http://127.0.0.1:18081")
    subcommands = parser.add_subparsers(dest="command", required=True)

    watch = subcommands.add_parser("watch", help="Show persisted or live MVP notifications.")
    watch.add_argument("--follow", action="store_true", help="Follow the SSE event stream.")
    watch.add_argument("--since", help="Resume after a persisted event ID.")
    watch.add_argument("--now", action="store_true", help="With --follow, watch only events created after the watcher starts.")
    watch.add_argument("--bell", action="store_true", help="Ring the terminal bell for displayed events.")

    subcommands.add_parser("connections", help="List connection requests.")
    approve = subcommands.add_parser("approve", help="Approve a connection request.")
    approve.add_argument("request_id")
    reject = subcommands.add_parser("reject", help="Reject a connection request.")
    reject.add_argument("request_id")
    return parser


def main(argv: list[str] | None = None, stdout=sys.stdout, stderr=sys.stderr) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        if args.command == "connections":
            data = request_json("GET", "/api/connections", args.base_url)
            for connection in data["connections"]:
                print(
                    box(
                        "CONNECTION",
                        [
                            ("Request ID:", connection["request_id"]),
                            ("Requester:", connection["requester"]),
                            ("Target:", connection["target"]),
                            ("Identity:", "SIMULATED LOCAL EVENT"),
                            ("Status:", connection["status"]),
                        ],
                    ),
                    file=stdout,
                )
            return 0
        if args.command in {"approve", "reject"}:
            action = "approve" if args.command == "approve" else "reject"
            request_json("POST", f"/api/connections/{urllib.parse.quote(args.request_id)}/{action}", args.base_url)
            print(f"connection {sanitize(args.request_id)} {action}d", file=stdout)
            return 0
        if args.command == "watch":
            if args.now and args.since:
                print("mvpctl: --now and --since cannot be combined", file=stderr)
                return 2
            if args.now and not args.follow:
                print("mvpctl: --now requires --follow", file=stderr)
                return 2
            if args.follow:
                cursor = newest_event_id(args.base_url) if args.now else args.since
                if args.now:
                    print("Watching new events only", file=stdout, flush=True)
                for notification in follow_events(args.base_url, cursor):
                    print(format_event(notification, bell=args.bell), file=stdout, flush=True)
                return 0
            data = request_json("GET", "/api/events-log" + (f"?since={urllib.parse.quote(args.since)}" if args.since else ""), args.base_url)
            for notification in data["events"]:
                print(format_event(notification, bell=args.bell), file=stdout)
            return 0
        parser.print_help(stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"mvpctl: {sanitize(exc)}", file=stderr)
        return 1
