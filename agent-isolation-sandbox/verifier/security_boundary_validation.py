import json
import subprocess
import sys
import uuid


SERVICES = ("gateway", "message_bus", "worker", "reviewer")
SENSITIVE_HOST_MOUNTS = (
    "/",
    "/var/run/docker.sock",
    "/var/run",
    "/etc",
    "/root",
    "/home",
    "/proc",
)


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


def output_summary(result: subprocess.CompletedProcess[str]) -> str:
    output = (result.stdout.strip() or result.stderr.strip()).replace("\n", " ")
    return output[:240] if output else f"exit code {result.returncode}"


def is_sensitive_source(source: str) -> bool:
    normalized = source.rstrip("/") or "/"
    return any(normalized == path for path in SENSITIVE_HOST_MOUNTS)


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
        require(svc.get("read_only") is True, f"{service} has read_only true")
        require(bool(svc.get("mem_limit")), f"{service} has mem_limit")
        require(svc.get("cpus") is not None, f"{service} has cpus limit")
        require(svc.get("pids_limit") is not None, f"{service} has pids_limit")
        require(not svc.get("devices"), f"{service} has no unexpected device mounts")

        bind_mounts = [volume for volume in svc.get("volumes", []) if volume.get("type") == "bind"]
        docker_socket_mounts = []
        sensitive_mounts = []
        unexpected_mounts = []
        for volume in bind_mounts:
            source = str(volume.get("source", ""))
            target = str(volume.get("target", ""))
            approved_message_bus_logs = (
                service == "message_bus"
                and source.endswith("/logs")
                and target == "/app/logs"
            )
            if source.rstrip("/") == "/var/run/docker.sock" or target == "/var/run/docker.sock":
                docker_socket_mounts.append(f"{source}:{target}")
            if is_sensitive_source(source):
                sensitive_mounts.append(f"{source}:{target}")
            if not approved_message_bus_logs:
                unexpected_mounts.append(f"{source}:{target}")

        require(not docker_socket_mounts, f"{service} has no Docker socket mount")
        require(not sensitive_mounts, f"{service} has no sensitive host mounts")
        require(not unexpected_mounts, f"{service} has no unexpected bind mounts")

    volumes = service_config(config, "message_bus").get("volumes", [])
    has_logs_mount = any(
        volume.get("type") == "bind"
        and str(volume.get("source", "")).endswith("/logs")
        and volume.get("target") == "/app/logs"
        for volume in volumes
    )
    require(has_logs_mount, "message_bus has approved ./logs:/app/logs bind mount")


def check_non_root(service: str) -> None:
    result = compose_exec_shell(service, "id", "-u")
    if result.returncode != 0:
        fail(f"{service} id check failed: {output_summary(result)}")
    uid = result.stdout.strip()
    require(uid and uid != "0", f"{service} runs as non-root UID {uid}")


def check_root_write_fails(service: str) -> None:
    filename = f"/security-boundary-root-write-{uuid.uuid4().hex}"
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


def check_tmp_writable(service: str) -> None:
    filename = f"/tmp/security-boundary-validation-{uuid.uuid4().hex}"
    script = f"""
from pathlib import Path
p = Path({filename!r})
p.write_text("ok")
assert p.read_text() == "ok"
p.unlink()
"""
    result = compose_exec(service, script)
    if result.returncode != 0:
        fail(f"{service} could not write to /tmp: {output_summary(result)}")
    print_result("PASS", f"{service} can write to /tmp")


def check_message_bus_logs_writable() -> None:
    filename = f"/app/logs/security-boundary-validation-{uuid.uuid4().hex}.tmp"
    script = f"""
from pathlib import Path
p = Path({filename!r})
p.write_text("ok")
assert p.read_text() == "ok"
p.unlink()
"""
    result = compose_exec("message_bus", script)
    if result.returncode != 0:
        fail(f"message_bus could not write to /app/logs: {output_summary(result)}")
    print_result("PASS", "message_bus can write to /app/logs")


def report_runtime_status(service: str) -> None:
    seccomp = compose_exec_shell(
        service,
        "python3",
        "-c",
        "from pathlib import Path; print(Path('/proc/self/status').read_text())",
    )
    if seccomp.returncode == 0:
        status = {}
        for line in seccomp.stdout.splitlines():
            if line.startswith(("Seccomp:", "Seccomp_filters:", "CapEff:", "NoNewPrivs:")):
                key, _, value = line.partition(":")
                status[key] = value.strip()
        print_result("INFO", f"{service} process security status {status or 'not detected'}")
    else:
        print_result("INFO", f"{service} process security status unavailable")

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

    runtime = compose_exec_shell(
        service,
        "python3",
        "-c",
        (
            "import platform\n"
            "print({'kernel': platform.release(), 'system': platform.system()})\n"
        ),
    )
    if runtime.returncode == 0:
        print_result("INFO", f"{service} runtime metadata {runtime.stdout.strip()}")
    else:
        print_result("INFO", f"{service} runtime metadata unavailable")

    namespaces = compose_exec_shell(
        service,
        "python3",
        "-c",
        (
            "from pathlib import Path\n"
            "paths = sorted(Path('/proc/self/ns').iterdir())\n"
            "print(', '.join(p.name for p in paths))\n"
        ),
    )
    if namespaces.returncode == 0:
        print_result("INFO", f"{service} namespace entries {namespaces.stdout.strip()}")
    else:
        print_result("INFO", f"{service} namespace status unavailable")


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
        print_result("INFO", f"{service} external egress probe result: {result.stdout.strip() or 'unknown'}")
    else:
        print_result("INFO", f"{service} external egress probe unavailable: {output_summary(result)}")


def main() -> int:
    config = load_compose_config()
    check_static_config(config)

    for service in SERVICES:
        check_non_root(service)
        check_root_write_fails(service)
        check_tmp_writable(service)
        report_runtime_status(service)
        report_external_egress(service)

    check_message_bus_logs_writable()
    print_result("PASS", "security boundary validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
