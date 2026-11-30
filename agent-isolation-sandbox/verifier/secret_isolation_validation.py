import json
import subprocess
import sys


SERVICES = ("gateway", "message_bus", "worker", "reviewer")
SECRET_NAME_INDICATORS = (
    "API_KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PRIVATE_KEY",
    "CREDENTIAL",
)
APPROVED_SECRET_ENV_NAMES = {
    "gateway": {"CONNEXIN_GATEWAY_TOKEN"},
}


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


def output_summary(result: subprocess.CompletedProcess[str]) -> str:
    output = (result.stdout.strip() or result.stderr.strip()).replace("\n", " ")
    return output[:240] if output else f"exit code {result.returncode}"


def check_no_compose_secrets(config: dict) -> None:
    require(not config.get("secrets"), "no top-level Compose secrets are configured")

    for service in SERVICES:
        svc = service_config(config, service)
        require(not svc.get("secrets"), f"{service} has no Compose secrets configured")


def check_bind_mounts(config: dict) -> None:
    for service in SERVICES:
        svc = service_config(config, service)
        bind_mounts = [volume for volume in svc.get("volumes", []) if volume.get("type") == "bind"]
        unexpected = []

        for volume in bind_mounts:
            source = str(volume.get("source", ""))
            target = volume.get("target")
            approved_message_bus_logs = (
                service == "message_bus"
                and source.endswith("/logs")
                and target == "/app/logs"
            )
            if not approved_message_bus_logs:
                unexpected.append(f"{source}:{target}")

        require(not unexpected, f"{service} has no suspicious bind mounts")

    worker_binds = [
        volume for volume in service_config(config, "worker").get("volumes", [])
        if volume.get("type") == "bind"
    ]
    reviewer_binds = [
        volume for volume in service_config(config, "reviewer").get("volumes", [])
        if volume.get("type") == "bind"
    ]
    require(not worker_binds, "worker has no host bind mounts")
    require(not reviewer_binds, "reviewer has no host bind mounts")


def check_runtime_secret_files(service: str) -> None:
    script = r'''
from pathlib import Path
import fnmatch

findings = []
common_roots = [Path("/app"), Path("/home")]
direct_checks = [
    Path("/app/.env"),
    Path("/root/.env"),
    Path("/root/.ssh"),
    Path("/root/id_rsa"),
    Path("/root/id_ed25519"),
]

for path in direct_checks:
    try:
        if path.exists():
            findings.append(str(path))
    except OSError:
        pass

for root in common_roots:
    if not root.exists():
        continue
    for path in root.rglob("*"):
        name = path.name
        if name == ".env":
            findings.append(str(path))
        elif name == ".ssh" and path.is_dir():
            findings.append(str(path))
        elif name in {"id_rsa", "id_ed25519"}:
            findings.append(str(path))
        elif fnmatch.fnmatch(name, "*.pem") or fnmatch.fnmatch(name, "*.key"):
            findings.append(str(path))

print("\n".join(sorted(set(findings))))
'''
    result = compose_exec(service, script)
    if result.returncode != 0:
        fail(f"{service} secret file check failed: {output_summary(result)}")

    findings = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    require(not findings, f"{service} has no .env, .ssh, or common private key files")


def check_environment_names(service: str) -> None:
    indicators_json = json.dumps(SECRET_NAME_INDICATORS)
    approved_json = json.dumps(sorted(APPROVED_SECRET_ENV_NAMES.get(service, set())))
    script = f'''
import os

indicators = {indicators_json}
approved_names = set({approved_json})
suspicious = []
for name in os.environ:
    upper_name = name.upper()
    if name in approved_names:
        continue
    if any(indicator in upper_name for indicator in indicators):
        suspicious.append(name)

print("\\n".join(sorted(suspicious)))
'''
    result = compose_exec(service, script)
    if result.returncode != 0:
        fail(f"{service} environment variable name check failed: {output_summary(result)}")

    suspicious_names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if suspicious_names:
        fail(
            f"{service} has suspicious environment variable names: "
            f"{', '.join(suspicious_names)}"
        )
    approved_names = APPROVED_SECRET_ENV_NAMES.get(service, set())
    if approved_names:
        print_result("PASS", f"{service} has no unapproved secret-like environment variable names")
    else:
        print_result("PASS", f"{service} has no obvious secret-like environment variable names")


def main() -> int:
    config = load_compose_config()

    for service in SERVICES:
        service_config(config, service)
        print_result("PASS", f"service {service} exists")

    check_no_compose_secrets(config)
    check_bind_mounts(config)

    for service in SERVICES:
        check_runtime_secret_files(service)
        check_environment_names(service)

    print_result("INFO", "image-layer scanning is out of scope")
    print_result("INFO", "nonstandard-path content scanning is out of scope to avoid leaking secret values")
    print_result("PASS", "secret isolation validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
