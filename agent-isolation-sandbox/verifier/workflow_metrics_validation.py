import json
import subprocess


REQUIRED_MESSAGE_TYPES = {
    "ticket_triage_request",
    "ticket_triage_draft",
    "ticket_triage_result",
}


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run_workflow_report() -> dict:
    result = subprocess.run(
        ["python3", "metrics/workflow_ticket_report.py"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "workflow report failed")
    return json.loads(result.stdout)


def main() -> int:
    report = run_workflow_report()
    require(report.get("ledger_file_exists") is True, "ledger file exists")
    require(report.get("total_workflow_traces", 0) >= 1, "report has at least one workflow trace")
    require(report.get("complete_workflow_traces", 0) >= 1, "report has at least one complete workflow trace")

    delivered = report.get("delivered_events_by_message_type", {})
    missing = [
        message_type
        for message_type in REQUIRED_MESSAGE_TYPES
        if delivered.get(message_type, 0) < 1
    ]
    require(not missing, "report includes delivered ticket workflow message types")

    require(
        report.get("direct_route_usage_inside_workflow_traces") == 0,
        "direct-route usage inside workflow traces is 0",
    )
    require(
        report.get("payload_level_metrics_available") is False,
        "report explicitly marks payload-level metrics unavailable",
    )
    require(
        "payload" in report.get("payload_level_metrics_limitation", ""),
        "report explains payload-level metrics limitation",
    )

    print_result("PASS", "workflow metrics validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except json.JSONDecodeError as exc:
        fail(f"could not parse workflow metrics report JSON: {exc}")
