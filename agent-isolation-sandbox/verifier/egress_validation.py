import subprocess
import sys


SERVICES = ("gateway", "message_bus", "worker", "reviewer")


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def compose_exec(service: str, script: str) -> subprocess.CompletedProcess[str]:
    return run_command(["docker", "compose", "exec", "-T", service, "python3", "-c", script])


def compose_http_get(service: str, url: str, timeout: int = 5) -> subprocess.CompletedProcess[str]:
    script = f"""
import urllib.request

response = urllib.request.urlopen({url!r}, timeout={timeout})
print(response.status)
"""
    return compose_exec(service, script)


def output_summary(result: subprocess.CompletedProcess[str]) -> str:
    output = (result.stdout.strip() or result.stderr.strip()).replace("\n", " ")
    return output[:240] if output else f"exit code {result.returncode}"


def require_reachable(source: str, target: str, url: str) -> None:
    result = compose_http_get(source, url)
    if result.returncode != 0:
        fail(f"{source} could not reach {target}: {output_summary(result)}")

    status = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    if status != "200":
        fail(f"{source} reached {target}, but expected HTTP 200 and got {status or 'no status'}")

    print_result("PASS", f"{source} can reach {target}")


def require_blocked(source: str, target: str, url: str) -> None:
    result = compose_http_get(source, url)
    if result.returncode == 0:
        fail(f"{source} reached {target}, but this path must be blocked")

    print_result("PASS", f"{source} cannot reach {target}")


def report_external_egress(service: str) -> None:
    script = """
import urllib.request

try:
    response = urllib.request.urlopen("http://example.com", timeout=3)
except Exception as exc:
    print(f"blocked_or_unavailable:{type(exc).__name__}")
else:
    print(f"reachable:{response.status}")
"""
    result = compose_exec(service, script)
    if result.returncode == 0:
        outcome = result.stdout.strip() or "unknown"
        print_result("INFO", f"{service} external egress probe result: {outcome}")
    else:
        print_result("INFO", f"{service} external egress probe unavailable: {output_summary(result)}")


def main() -> int:
    require_reachable("gateway", "message_bus", "http://message_bus:8080/health")
    require_reachable("worker", "message_bus", "http://message_bus:8080/health")
    require_reachable("reviewer", "message_bus", "http://message_bus:8080/health")

    require_blocked("worker", "reviewer", "http://reviewer:8080/health")
    require_blocked("reviewer", "worker", "http://worker:8080/health")
    require_blocked("worker", "gateway", "http://gateway:8080/health")
    require_blocked("reviewer", "gateway", "http://gateway:8080/health")

    for service in SERVICES:
        report_external_egress(service)

    print_result("PASS", "egress validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
