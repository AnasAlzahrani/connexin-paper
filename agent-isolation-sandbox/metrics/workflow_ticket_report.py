import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any


LEDGER_PATH = Path("logs/message_ledger.jsonl")
WORKFLOW_MESSAGE_TYPES = {
    "ticket_triage_request",
    "ticket_triage_draft",
    "ticket_triage_result",
}
EXPECTED_DELIVERED_EVENTS = {
    ("gateway", "worker", "ticket_triage_request"),
    ("worker", "reviewer", "ticket_triage_draft"),
    ("reviewer", "gateway", "ticket_triage_result"),
}


def load_ledger_events() -> list[dict[str, Any]]:
    if not LEDGER_PATH.exists():
        return []

    events: list[dict[str, Any]] = []
    for line in LEDGER_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def route_key(event: dict[str, Any]) -> str:
    return f"{event.get('sender')}->{event.get('receiver')}"


def workflow_key(event: dict[str, Any]) -> tuple[str, str] | None:
    trace_id = event.get("trace_id")
    task_id = event.get("task_id")
    if not trace_id or not task_id:
        return None
    return str(trace_id), str(task_id)


def event_identity(event: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    return event.get("sender"), event.get("receiver"), event.get("message_type")


def percentile(values: list[float], percentile_value: int) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    index = round((percentile_value / 100) * (len(sorted_values) - 1))
    return sorted_values[index]


def latency_summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {
            "count": 0,
            "avg": None,
            "min": None,
            "max": None,
            "p50": None,
            "p95": None,
        }
    return {
        "count": len(values),
        "avg": round(sum(values) / len(values), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "p50": round(median(values), 3),
        "p95": round(percentile(values, 95), 3),
    }


def parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def workflow_duration_ms(events: list[dict[str, Any]]) -> float | None:
    starts = [
        parsed
        for parsed in (parse_iso(event.get("sent_at")) for event in events)
        if parsed is not None
    ]
    ends = [
        parsed
        for parsed in (
            parse_iso(event.get("ack_at")) or parse_iso(event.get("sent_at"))
            for event in events
        )
        if parsed is not None
    ]
    if not starts or not ends:
        return None
    return round((max(ends) - min(starts)).total_seconds() * 1000, 3)


def summarize_workflows(events: list[dict[str, Any]]) -> dict[str, Any]:
    workflow_events = [
        event for event in events if event.get("message_type") in WORKFLOW_MESSAGE_TYPES
    ]
    grouped_events: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for event in workflow_events:
        key = workflow_key(event)
        if key is not None:
            grouped_events[key].append(event)

    complete_trace_ids: list[str] = []
    incomplete_trace_ids: list[str] = []
    denied_events_inside_workflows = 0
    direct_route_usage_inside_workflows = 0
    workflow_durations: list[float] = []

    for key, trace_events in grouped_events.items():
        delivered_identities = {
            event_identity(event)
            for event in trace_events
            if event.get("status") == "delivered"
        }
        if EXPECTED_DELIVERED_EVENTS.issubset(delivered_identities):
            complete_trace_ids.append(key[0])
        else:
            incomplete_trace_ids.append(key[0])

        denied_events_inside_workflows += sum(
            1 for event in trace_events if event.get("status") == "denied"
        )

        direct_route_usage_inside_workflows += sum(
            1
            for event in trace_events
            if event.get("transport") == "direct" or event.get("route_mode") == "direct"
        )

        duration = workflow_duration_ms(trace_events)
        if duration is not None:
            workflow_durations.append(duration)

    policy_latencies = [
        event["policy_decision_ms"]
        for event in workflow_events
        if isinstance(event.get("policy_decision_ms"), (int, float))
    ]
    ack_latencies = [
        event["duration_ms"]
        for event in workflow_events
        if event.get("status") == "acked"
        and isinstance(event.get("duration_ms"), (int, float))
    ]

    return {
        "report": "ticket_workflow_metrics",
        "ledger_file_exists": LEDGER_PATH.exists(),
        "payload_level_metrics_available": False,
        "payload_level_metrics_limitation": (
            "Ledger events store routing/audit metadata, not full payload bodies; "
            "priority distribution, approval/adjustment distribution, and exact "
            "payload comparison are unavailable from historical ledger metadata."
        ),
        "total_workflow_events": len(workflow_events),
        "total_workflow_traces": len(grouped_events),
        "complete_workflow_traces": len(complete_trace_ids),
        "incomplete_workflow_traces": len(incomplete_trace_ids),
        "delivered_events_by_message_type": dict(
            Counter(
                event.get("message_type")
                for event in workflow_events
                if event.get("status") == "delivered"
            )
        ),
        "acked_events_by_message_type": dict(
            Counter(
                event.get("message_type")
                for event in workflow_events
                if event.get("status") == "acked"
            )
        ),
        "route_counts": dict(Counter(route_key(event) for event in workflow_events)),
        "denied_events_inside_workflow_traces": denied_events_inside_workflows,
        "direct_route_usage_inside_workflow_traces": direct_route_usage_inside_workflows,
        "policy_decision_latency_ms": latency_summary(policy_latencies),
        "ack_latency_ms": latency_summary(ack_latencies),
        "approx_workflow_duration_ms": latency_summary(workflow_durations),
        "trace_ids_included": list(dict.fromkeys(key[0] for key in grouped_events)),
        "complete_trace_ids": complete_trace_ids,
        "incomplete_trace_ids": incomplete_trace_ids,
    }


def main() -> int:
    print(json.dumps(summarize_workflows(load_ledger_events()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
