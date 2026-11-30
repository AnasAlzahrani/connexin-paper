import json
import subprocess
import sys
import uuid


SERVICES = ("gateway", "message_bus", "worker", "reviewer")


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def load_compose_config() -> dict:
    result = run_command(["docker", "compose", "config", "--format", "json"])
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "docker compose config failed")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        fail(f"could not parse docker compose config JSON: {exc}")


def service_config(config: dict, service: str) -> dict:
    services = config.get("services", {})
    if service not in services:
        fail(f"service {service} is missing from docker compose config")
    return services[service]


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def compose_exec(service: str, script: str) -> subprocess.CompletedProcess[str]:
    return run_command(["docker", "compose", "exec", "-T", service, "python3", "-c", script])


def compose_exec_shell(service: str, *args: str) -> subprocess.CompletedProcess[str]:
    return run_command(["docker", "compose", "exec", "-T", service, *args])


def check_static_config(config: dict) -> None:
    for service in SERVICES:
        svc = service_config(config, service)
        require(True, f"service {service} exists")
        require(not bool(svc.get("privileged", False)), f"{service} is not privileged")
        require("ALL" in svc.get("cap_drop", []), f"{service} cap_drop includes ALL")
        require(
            "no-new-privileges:true" in svc.get("security_opt", []),
            f"{service} has no-new-privileges:true",
        )
        require(bool(svc.get("mem_limit")), f"{service} has mem_limit")
        require(svc.get("cpus") is not None, f"{service} has cpus limit")
        require(svc.get("pids_limit") is not None, f"{service} has pids_limit")
        require(svc.get("read_only") is True, f"{service} has read_only true")
        require("/tmp" in svc.get("tmpfs", []), f"{service} has /tmp tmpfs")

    volumes = service_config(config, "message_bus").get("volumes", [])
    has_logs_mount = any(
        volume.get("type") == "bind"
        and str(volume.get("source", "")).endswith("/logs")
        and volume.get("target") == "/app/logs"
        for volume in volumes
    )
    require(has_logs_mount, "message_bus has ./logs:/app/logs bind mount")


def check_non_root(service: str) -> None:
    result = compose_exec_shell(service, "id", "-u")
    if result.returncode != 0:
        fail(f"{service} id check failed: {result.stderr.strip() or result.stdout.strip()}")
    uid = result.stdout.strip()
    require(uid and uid != "0", f"{service} runs as non-root UID {uid}")


def check_tmp_writable(service: str) -> None:
    filename = f"/tmp/hardening-validation-{uuid.uuid4().hex}"
    script = f"""
from pathlib import Path
p = Path({filename!r})
p.write_text("ok")
assert p.read_text() == "ok"
p.unlink()
"""
    result = compose_exec(service, script)
    if result.returncode != 0:
        fail(f"{service} could not write to /tmp: {result.stderr.strip() or result.stdout.strip()}")
    print_result("PASS", f"{service} can write to /tmp")


def check_root_write_fails(service: str) -> None:
    filename = f"/hardening-root-write-{uuid.uuid4().hex}"
    script = f"""
from pathlib import Path
p = Path({filename!r})
try:
    p.write_text("should fail")
except OSError:
    raise SystemExit(0)
else:
    try:
        p.unlink()
    except OSError:
        pass
    raise SystemExit(1)
"""
    result = compose_exec(service, script)
    if result.returncode != 0:
        fail(f"{service} could write to root filesystem")
    print_result("PASS", f"{service} root filesystem write fails")


def check_message_bus_logs_writable() -> None:
    filename = f"/app/logs/hardening-validation-{uuid.uuid4().hex}.tmp"
    script = f"""
from pathlib import Path
p = Path({filename!r})
p.write_text("ok")
assert p.read_text() == "ok"
p.unlink()
"""
    result = compose_exec("message_bus", script)
    if result.returncode != 0:
        fail(f"message_bus could not write to /app/logs: {result.stderr.strip() or result.stdout.strip()}")
    print_result("PASS", "message_bus can write to /app/logs")


def info_runtime_status(service: str) -> None:
    seccomp = compose_exec_shell(
        service,
        "python3",
        "-c",
        "from pathlib import Path; print(Path('/proc/self/status').read_text())",
    )
    if seccomp.returncode == 0:
        status = {}
        for line in seccomp.stdout.splitlines():
            if line.startswith(("Seccomp:", "Seccomp_filters:")):
                key, _, value = line.partition(":")
                status[key] = value.strip()
        if status:
            print_result("INFO", f"{service} seccomp status {status}")
        else:
            print_result("INFO", f"{service} seccomp status not detected")
    else:
        print_result("INFO", f"{service} seccomp status unsupported or unavailable")

    apparmor = compose_exec_shell(
        service,
        "python3",
        "-c",
        (
            "from pathlib import Path\n"
            "p = Path('/proc/self/attr/current')\n"
            "print(p.read_text().strip() if p.exists() else 'unavailable')\n"
        ),
    )
    if apparmor.returncode == 0:
        print_result("INFO", f"{service} AppArmor status {apparmor.stdout.strip() or 'unavailable'}")
    else:
        print_result("INFO", f"{service} AppArmor status unsupported or unavailable")


def report_external_egress(service: str) -> None:
    script = """
import urllib.request
try:
    urllib.request.urlopen("http://example.com", timeout=3)
except Exception as exc:
    print(type(exc).__name__)
    raise SystemExit(0)
else:
    print("reachable")
"""
    result = compose_exec(service, script)
    if result.returncode == 0:
        outcome = result.stdout.strip() or "unknown"
        print_result("INFO", f"{service} external egress probe result: {outcome}")
    else:
        print_result("INFO", f"{service} external egress probe unavailable")


def main() -> int:
    config = load_compose_config()
    check_static_config(config)

    for service in SERVICES:
        check_non_root(service)
        check_tmp_writable(service)
        check_root_write_fails(service)
        info_runtime_status(service)
        report_external_egress(service)

    check_message_bus_logs_writable()
    print_result("PASS", "hardening validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
