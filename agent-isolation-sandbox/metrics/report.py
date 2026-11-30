import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any


LEDGER_PATH = Path("logs/message_ledger.jsonl")


def load_ledger_events() -> list[dict[str, Any]]:
    if not LEDGER_PATH.exists():
        return []
    events = []
    for line in LEDGER_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def query_live_metrics() -> dict[str, Any] | None:
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "message_bus",
        "python3",
        "-c",
        (
            "import urllib.request; "
            "resp = urllib.request.urlopen('http://127.0.0.1:8080/metrics', timeout=5); "
            "print(resp.read().decode())"
        ),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


def route_key(event: dict[str, Any]) -> str:
    return f"{event.get('sender')}->{event.get('receiver')}"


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
        "min": min(values),
        "max": max(values),
        "p50": median(values),
        "p95": percentile(values, 95),
    }


def summarize_ledger(events: list[dict[str, Any]]) -> dict[str, Any]:
    delivered_messages = sum(1 for event in events if event.get("status") == "delivered")
    denied_messages = sum(1 for event in events if event.get("status") == "denied")
    acked_messages = sum(1 for event in events if event.get("status") == "acked")
    total_events = len(events)
    routed_messages = delivered_messages + denied_messages
    delivery_success_rate = (
        delivered_messages / routed_messages if routed_messages else 0.0
    )
    denied_rate = denied_messages / routed_messages if routed_messages else 0.0
    trace_ids = list(dict.fromkeys(event.get("trace_id") for event in events if event.get("trace_id")))
    policy_latencies = [
        event["policy_decision_ms"]
        for event in events
        if isinstance(event.get("policy_decision_ms"), (int, float))
    ]

    return {
        "total_events": total_events,
        "delivered_messages": delivered_messages,
        "denied_messages": denied_messages,
        "acked_messages": acked_messages,
        "delivery_success_rate": delivery_success_rate,
        "denied_rate": denied_rate,
        "trace_ids": trace_ids,
        "ledger_file_exists": LEDGER_PATH.exists(),
        "route_counts": dict(Counter(route_key(event) for event in events)),
        "delivered_by_route": dict(
            Counter(route_key(event) for event in events if event.get("status") == "delivered")
        ),
        "denied_by_route": dict(
            Counter(route_key(event) for event in events if event.get("status") == "denied")
        ),
        "message_type_counts": dict(Counter(event.get("message_type") for event in events)),
        "denial_reasons": dict(
            Counter(
                event.get("reason")
                for event in events
                if event.get("status") == "denied" and event.get("reason") is not None
            )
        ),
        "policy_decision_latency_ms": latency_summary(policy_latencies),
    }


def merge_live_metrics(ledger_summary: dict[str, Any], live_metrics: dict[str, Any] | None) -> dict[str, Any]:
    if live_metrics is None:
        return ledger_summary

    summary = dict(ledger_summary)
    for key in (
        "total_events",
        "delivered_messages",
        "denied_messages",
        "acked_messages",
        "delivery_success_rate",
        "denied_rate",
        "trace_ids",
        "route_counts",
        "delivered_by_route",
        "denied_by_route",
        "message_type_counts",
        "denial_reasons",
        "policy_decision_latency_ms",
    ):
        if key in live_metrics:
            summary[key] = live_metrics[key]
    return summary


def main() -> int:
    ledger_summary = summarize_ledger(load_ledger_events())
    summary = merge_live_metrics(ledger_summary, query_live_metrics())
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        raise SystemExit(1)
