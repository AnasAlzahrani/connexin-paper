import argparse
import json
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


DIRECT_URL = "http://reviewer:8080/health"
MESSAGE_BUS_PUBLISH_URL = "http://message_bus:8080/publish"
DEFAULT_SAMPLES = 10


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def compose_exec(service: str, script: str) -> subprocess.CompletedProcess[str]:
    return run_command(["docker", "compose", "exec", "-T", service, "python3", "-c", script])


def output_summary(result: subprocess.CompletedProcess[str]) -> str:
    output = (result.stdout.strip() or result.stderr.strip()).replace("\n", " ")
    return output[:240] if output else f"exit code {result.returncode}"


def timed_http_get(service: str, url: str) -> tuple[bool, float | None, str]:
    script = f"""
import time
import urllib.request

started = time.perf_counter()
try:
    response = urllib.request.urlopen({url!r}, timeout=5)
except Exception as exc:
    print(type(exc).__name__)
    raise SystemExit(1)
else:
    elapsed_ms = (time.perf_counter() - started) * 1000
    print(response.status)
    print(round(elapsed_ms, 3))
"""
    result = compose_exec(service, script)
    if result.returncode != 0:
        return False, None, output_summary(result)

    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2 or lines[0] != "200":
        return False, None, result.stdout.strip() or "unexpected response"
    return True, float(lines[1]), "HTTP 200"


def timed_bus_publish() -> tuple[bool, float | None, dict | str]:
    payload = {
        "trace_id": f"direct-benchmark-{uuid4()}",
        "task_id": f"direct-benchmark-{uuid4()}",
        "sender": "worker",
        "receiver": "reviewer",
        "message_type": "task_handoff",
        "payload": {
            "benchmark_only": True,
            "path": "worker->message_bus->reviewer",
        },
    }
    payload_json = json.dumps(payload)
    script = f"""
import json
import time
import urllib.request

payload = {payload_json!r}.encode("utf-8")
request = urllib.request.Request(
    {MESSAGE_BUS_PUBLISH_URL!r},
    data=payload,
    headers={{"Content-Type": "application/json"}},
    method="POST",
)

started = time.perf_counter()
try:
    response = urllib.request.urlopen(request, timeout=5)
except Exception as exc:
    print(type(exc).__name__)
    raise SystemExit(1)
else:
    elapsed_ms = (time.perf_counter() - started) * 1000
    print(response.status)
    print(round(elapsed_ms, 3))
    print(response.read().decode())
"""
    result = compose_exec("worker", script)
    if result.returncode != 0:
        return False, None, output_summary(result)

    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 3 or lines[0] != "200":
        return False, None, result.stdout.strip() or "unexpected response"
    try:
        response_body = json.loads(lines[2])
    except json.JSONDecodeError:
        response_body = lines[2]
    return True, float(lines[1]), response_body


def summarize(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {
            "count": 0,
            "avg": None,
            "min": None,
            "max": None,
            "p50": None,
            "p95": None,
        }

    sorted_values = sorted(values)
    p95_index = round(0.95 * (len(sorted_values) - 1))
    return {
        "count": len(values),
        "avg": round(sum(values) / len(values), 3),
        "min": min(values),
        "max": max(values),
        "p50": statistics.median(values),
        "p95": sorted_values[p95_index],
    }


def measure_direct(samples: int) -> list[float]:
    latencies = []
    for index in range(samples):
        ok, latency_ms, detail = timed_http_get("worker", DIRECT_URL)
        if not ok or latency_ms is None:
            fail(f"direct route sample {index + 1} failed: {detail}")
        latencies.append(latency_ms)
    return latencies


def measure_bus(samples: int) -> list[float]:
    latencies = []
    for index in range(samples):
        ok, latency_ms, detail = timed_bus_publish()
        if not ok or latency_ms is None:
            fail(f"bus-mediated sample {index + 1} failed: {detail}")
        latencies.append(latency_ms)
    return latencies


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print_result("PASS", f"wrote benchmark report to {path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark-only direct route validation")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--expect-blocked", action="store_true")
    mode.add_argument("--expect-allowed", action="store_true")
    parser.add_argument("--write-report", type=Path)
    parser.add_argument("--samples", type=int, default=DEFAULT_SAMPLES)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.samples <= 0:
        fail("--samples must be greater than zero")

    ok, latency_ms, detail = timed_http_get("worker", DIRECT_URL)

    if args.expect_blocked:
        if ok:
            fail("worker reached reviewer directly, but default mode must block this path")
        print_result("PASS", "default mode blocks worker -> reviewer direct route")
        if args.write_report:
            fail("--write-report is only supported with --expect-allowed")
        return 0

    if not ok:
        fail(f"benchmark mode did not allow worker -> reviewer direct route: {detail}")
    print_result("PASS", "benchmark mode allows worker -> reviewer direct route")

    direct_latencies = [latency_ms] if latency_ms is not None else []
    direct_latencies.extend(measure_direct(args.samples - len(direct_latencies)))
    bus_latencies = measure_bus(args.samples)

    report = {
        "benchmark_only": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "direct_route": "worker->reviewer",
        "bus_route": "worker->message_bus->reviewer",
        "samples": args.samples,
        "direct_route_latency_ms": summarize(direct_latencies),
        "bus_mediated_publish_latency_ms": summarize(bus_latencies),
        "notes": [
            "Direct route is enabled only when docker-compose.direct-benchmark.yml is active.",
            "Default verifier/run_all.py is not modified by this benchmark.",
            "Message Bus remains the default architecture outside benchmark mode.",
        ],
    }

    if args.write_report:
        write_report(args.write_report, report)
    else:
        print(json.dumps(report, indent=2))

    print_result("PASS", "direct route benchmark completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
