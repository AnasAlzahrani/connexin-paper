#!/usr/bin/env python3
"""Host-side AgentCom self-service installer.

The installer is intentionally local and thin. It verifies a pinned release
archive, renders the same Peer configuration used by the Ansible kit, and then
hands lifecycle work to the installed agentcom-peer command.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import http.client
import ipaddress
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import secrets
import ssl
import unicodedata
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
NETBIRD_PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(item) for item in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))
TAILSCALE_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
DEFAULT_INSTALL_ROOT = Path("~/.local/share/agentcom-peer")
WILL_NOT_MODIFY = (
    "SSH configuration",
    "Tailscale configuration",
    "unrelated firewall rules",
    "Docker",
    "unrelated services",
    "unrelated agents",
    "unrelated files",
)
NETBIRD_APT_KEY_URL = "https://pkgs.netbird.io/debian/public.key"
NETBIRD_APT_SOURCE = "deb [signed-by=/usr/share/keyrings/netbird-archive-keyring.gpg] https://pkgs.netbird.io/debian stable main\n"
PAIRING_CODE_PATTERN = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")
CONTROL_CHARS = {chr(value) for value in range(32)} | {chr(127)}


@dataclass(frozen=True)
class EnvironmentState:
    linux: bool
    python_ok: bool
    agentcom_installed: bool
    netbird_installed: bool
    netbird_connected: bool
    netbird_ipv4: str | None
    tailscale_installed: bool
    tailscale_ipv4: str | None


@dataclass(frozen=True)
class InstallPlan:
    requested_changes: list[str]
    listen_host: str
    advertised_url: str
    network_state: str
    install_root: Path
    release_id: str
    existing_state: str
    credential_status: str


@dataclass(frozen=True)
class PairingSecrets:
    temp_dir: tempfile.TemporaryDirectory[str]
    credential_file: Path
    netbird_setup_key_file: Path | None
    request_id: str
    request_secret: str
    netbird_setup_key_id: str | None


def sanitize(text: object, limit: int = 4000) -> str:
    value = str(text)
    value = re.sub(r"(?i)(api[_-]?key|token|secret|credential|bearer)=\S+", r"\1=[REDACTED]", value)
    if len(value) > limit:
        return value[:limit] + "...[truncated]"
    return value


def require_identity(value: str, label: str) -> str:
    if not isinstance(value, str) or not IDENTITY_PATTERN.fullmatch(value):
        raise ValueError(f"{label} must use only letters, digits, '.', '_', ':', or '-' and be 1-128 characters")
    return value


def require_human_text(value: str, label: str) -> str:
    text = value.strip()
    if not text:
        raise ValueError(f"{label} is required")
    if any(char in CONTROL_CHARS for char in text):
        raise ValueError(f"{label} must not contain control characters")
    return text


def slugify_human_text(value: str, *, fallback: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:48].strip("-") or fallback


def generate_identity(agent_name: str) -> dict[str, str]:
    name = require_human_text(agent_name, "Agent name")
    base = slugify_human_text(name, fallback="agent")
    suffix = secrets.token_hex(4)
    return {
        "node_id": f"node-{suffix}",
        "agent_id": f"agent-{base}-{suffix}",
        "skill_id": f"skill.{base}.{suffix}",
    }


def validate_url(value: str, label: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(f"{label} must be an HTTP(S) URL without query or fragment")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError(f"{label} port must be between 1 and 65535")
    return value.rstrip("/")


def validate_provider_base_url(value: str, label: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
        raise ValueError(f"{label} must be an HTTP(S) URL without query or fragment")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError(f"{label} port must be between 1 and 65535")
    return value.rstrip("/")


def validate_secret_file(path: Path, label: str) -> None:
    if not path.is_file():
        raise ValueError(f"{label} file does not exist or is not a regular file")
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError(f"{label} file must be mode 0600 or stricter")
    if not path.read_text(encoding="utf-8").strip():
        raise ValueError(f"{label} file must be non-empty")


def validate_sha256(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value or ""):
        raise ValueError("release checksum must be a 64-character SHA-256 value")
    return value.lower()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_https_pairing_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.params or parsed.query or parsed.fragment:
        raise ValueError("pairing URL must be HTTPS and must not include query or fragment")
    return value.rstrip("/")


def https_json(
    method: str,
    base_url: str,
    path: str,
    *,
    pinned_cert_sha256: str,
    payload: dict[str, object] | None = None,
    bearer: str | None = None,
    timeout: float = 10.0,
) -> dict[str, object]:
    base_url = validate_https_pairing_url(base_url)
    fingerprint = validate_sha256(pinned_cert_sha256)
    parsed = urlparse(base_url)
    assert parsed.hostname is not None
    body = None if payload is None else json.dumps(payload, sort_keys=True).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    context = ssl._create_unverified_context()
    connection = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=timeout, context=context)
    try:
        connection.request(method, parsed.path.rstrip("/") + path, body=body, headers=headers)
        sock = connection.sock
        if sock is None:
            raise ValueError("pairing TLS connection was not established")
        actual_fingerprint = hashlib.sha256(sock.getpeercert(binary_form=True)).hexdigest()
        if not secrets.compare_digest(actual_fingerprint, fingerprint):
            raise ValueError("PAIRING_TLS_FINGERPRINT_MISMATCH")
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
    finally:
        connection.close()
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError("pairing controller returned malformed JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("pairing controller returned unexpected JSON")
    if response.status >= 400:
        raise ValueError(str(data.get("error") or f"pairing controller HTTP {response.status}"))
    return data


def verify_archive(path: Path, expected_sha256: str) -> None:
    expected = validate_sha256(expected_sha256)
    if not path.is_file():
        raise ValueError("release archive does not exist or is not a regular file")
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(f"release archive checksum mismatch: expected {expected}, got {actual}")
    try:
        with tarfile.open(path, "r:gz") as archive:
            for member in archive.getmembers():
                name = member.name
                if name.startswith("/") or ".." in Path(name).parts:
                    raise ValueError("release archive contains an unsafe path")
    except tarfile.TarError as exc:
        raise ValueError("release archive is not a valid gzip tar archive") from exc


def validate_ipv4(candidate: str, *, provider: str) -> str:
    stripped = candidate.strip()
    if not stripped or any(char.isspace() for char in stripped):
        raise ValueError(f"{provider} detection returned an invalid IPv4 address")
    try:
        address = ipaddress.IPv4Address(stripped)
    except ipaddress.AddressValueError as exc:
        raise ValueError(f"{provider} detection returned an invalid IPv4 address") from exc
    if provider == "tailscale" and address not in TAILSCALE_NETWORK:
        raise ValueError("Tailscale detection returned an address outside 100.64.0.0/10")
    if provider == "netbird" and not any(address in network for network in NETBIRD_PRIVATE_NETWORKS):
        raise ValueError("NetBird detection returned an address outside approved private ranges")
    return str(address)


def run_command(argv: list[str], *, timeout: float = 2.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, check=False, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(argv, 124, stdout=exc.stdout or "", stderr=exc.stderr or "timeout")


def privileged_command(argv: list[str]) -> list[str]:
    if os.geteuid() == 0:
        return argv
    if shutil.which("sudo") is None:
        raise ValueError("ADMIN_PRIVILEGE_REQUIRED")
    return ["sudo", *argv]


def run_checked(argv: list[str], *, timeout: float = 120.0, secret_label: str | None = None) -> None:
    try:
        result = subprocess.run(argv, check=False, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{secret_label or argv[0]} timed out") from exc
    if result.returncode != 0:
        detail = sanitize(result.stderr or result.stdout or f"exit code {result.returncode}", 1000)
        raise ValueError(f"{secret_label or argv[0]} failed: {detail}")


def detect_tailscale_ipv4() -> str | None:
    if shutil.which("tailscale") is None:
        return None
    result = run_command(["tailscale", "ip", "-4"])
    if result.returncode != 0:
        return None
    try:
        return validate_ipv4(result.stdout, provider="tailscale")
    except ValueError:
        return None


def parse_ip_json_for_interface(output: str, *, provider: str) -> str:
    try:
        data = json.loads(output)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{provider} detection did not produce machine-readable interface JSON") from exc
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError(f"{provider} detection did not return exactly one interface")
    addr_info = data[0].get("addr_info")
    if not isinstance(addr_info, list):
        raise ValueError(f"{provider} detection did not return address information")
    candidates = [item.get("local") for item in addr_info if isinstance(item, dict) and item.get("family") == "inet"]
    if len(candidates) != 1:
        raise ValueError(f"{provider} detection did not return exactly one IPv4 address")
    return validate_ipv4(candidates[0], provider=provider)


def detect_netbird_ipv4(interface: str = "wt0") -> str | None:
    result = run_command(["ip", "-j", "-4", "addr", "show", "dev", interface])
    if result.returncode != 0:
        return None
    try:
        return parse_ip_json_for_interface(result.stdout, provider="netbird")
    except ValueError:
        return None


def install_netbird_client() -> None:
    if shutil.which("apt-get") is None or shutil.which("gpg") is None:
        raise ValueError("NETBIRD_INSTALL_REQUIRES_DEBIAN_UBUNTU_APT")
    run_checked(privileged_command(["apt-get", "update"]), timeout=180, secret_label="apt update")
    run_checked(privileged_command(["apt-get", "install", "-y", "ca-certificates", "gnupg"]), timeout=180, secret_label="apt prerequisites")
    with tempfile.TemporaryDirectory(prefix="agentcom-netbird-key.") as tmp:
        key_path = Path(tmp) / "netbird-public.key"
        source_path = Path(tmp) / "netbird.list"
        try:
            urllib.request.urlretrieve(NETBIRD_APT_KEY_URL, key_path)
        except OSError as exc:
            raise ValueError("NETBIRD_PACKAGE_KEY_DOWNLOAD_FAILED") from exc
        source_path.write_text(NETBIRD_APT_SOURCE, encoding="utf-8")
        run_checked(privileged_command(["gpg", "--dearmor", "--yes", "--output", "/usr/share/keyrings/netbird-archive-keyring.gpg", str(key_path)]), timeout=60, secret_label="NetBird package key install")
        run_checked(privileged_command(["install", "-m", "0644", str(source_path), "/etc/apt/sources.list.d/netbird.list"]), timeout=30, secret_label="NetBird package repository install")
    run_checked(privileged_command(["apt-get", "update"]), timeout=180, secret_label="apt update")
    run_checked(privileged_command(["apt-get", "install", "-y", "netbird"]), timeout=300, secret_label="NetBird package install")


def start_netbird_service() -> None:
    if shutil.which("systemctl") is not None:
        run_checked(privileged_command(["systemctl", "enable", "--now", "netbird"]), timeout=60, secret_label="NetBird service start")
        return
    run_checked(privileged_command(["netbird", "service", "start"]), timeout=60, secret_label="NetBird service start")


def enroll_netbird(setup_key_file: Path) -> str:
    validate_secret_file(setup_key_file, "NetBird setup-key")
    if shutil.which("netbird") is None:
        raise ValueError("NETBIRD_CLIENT_NOT_INSTALLED")
    run_checked(["netbird", "up", "--setup-key-file", str(setup_key_file)], timeout=120, secret_label="NetBird enrollment")
    status = run_command(["netbird", "status"], timeout=10)
    if status.returncode != 0 or "connected" not in (status.stdout + status.stderr).lower():
        raise ValueError("NETBIRD_ENROLLMENT_FAILED")
    netbird_ip = detect_netbird_ipv4()
    if netbird_ip is None:
        raise ValueError("NETBIRD_IP_NOT_READY")
    return netbird_ip


def prepare_netbird_after_approval(args: argparse.Namespace, plan: InstallPlan, state: EnvironmentState) -> str:
    if plan.network_state == "NETBIRD_READY":
        if not state.netbird_ipv4:
            raise ValueError("NETBIRD_IP_NOT_READY")
        return state.netbird_ipv4
    if not state.netbird_installed:
        if not args.allow_netbird_install:
            raise ValueError("NETBIRD_INSTALL_REQUIRES_EXPLICIT_APPROVAL")
        install_netbird_client()
    start_netbird_service()
    if args.netbird_setup_key_file is None:
        raise ValueError("NETBIRD_SETUP_KEY_REQUIRED")
    return enroll_netbird(args.netbird_setup_key_file)


def inspect_environment(install_root: Path, *, netbird_interface: str = "wt0") -> EnvironmentState:
    netbird_installed = shutil.which("netbird") is not None
    netbird_connected = False
    if netbird_installed:
        status = run_command(["netbird", "status"])
        netbird_connected = status.returncode == 0 and "connected" in (status.stdout + status.stderr).lower()
    return EnvironmentState(
        linux=platform.system() == "Linux",
        python_ok=sys.version_info >= (3, 12),
        agentcom_installed=(install_root / ".agentcom-install.json").exists(),
        netbird_installed=netbird_installed,
        netbird_connected=netbird_connected,
        netbird_ipv4=detect_netbird_ipv4(netbird_interface) if netbird_installed else None,
        tailscale_installed=shutil.which("tailscale") is not None,
        tailscale_ipv4=detect_tailscale_ipv4(),
    )


def make_pairing_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return raw[:4] + "-" + raw[4:]


def prompt_default_identity(args: argparse.Namespace, input_fn: object = input) -> None:
    explicit_internal = bool(args.node_id or args.agent_id or args.skill_id)
    if explicit_internal:
        for attr, label in (("node_id", "Node id"), ("agent_id", "Agent id"), ("skill_id", "Skill id")):
            if getattr(args, attr):
                continue
            answer = str(input_fn(f"{label}: ")).strip()
            setattr(args, attr, answer)
        if not args.display_name:
            args.display_name = args.agent_id
        return

    if not args.display_name:
        while True:
            try:
                args.display_name = require_human_text(str(input_fn("Agent name: ")), "Agent name")
                break
            except ValueError as exc:
                print(f"agentcom-installer: {sanitize(exc)}", file=sys.stderr)
    if not args.skill_description:
        while True:
            try:
                args.skill_description = require_human_text(str(input_fn("What does this Agent do? ")), "Agent description")
                break
            except ValueError as exc:
                print(f"agentcom-installer: {sanitize(exc)}", file=sys.stderr)

    generated = generate_identity(args.display_name)
    args.node_id = generated["node_id"]
    args.agent_id = generated["agent_id"]
    args.skill_id = generated["skill_id"]
    args.skill_name = args.skill_name or args.display_name

    advanced = str(input_fn("Advanced configuration? [y/N] ")).strip().lower()
    if advanced not in {"y", "yes"}:
        return
    print("")
    print("Advanced configuration")
    print("----------------------")
    for attr, label in (("node_id", "Node id"), ("agent_id", "Agent id"), ("skill_id", "Skill id")):
        current = getattr(args, attr)
        answer = str(input_fn(f"{label} [{current}]: ")).strip()
        if answer:
            setattr(args, attr, answer)


def prompt_agent_backend(args: argparse.Namespace, input_fn: object = input) -> None:
    if args.agent_adapter or not args.prompt_agent_backend:
        return
    print("")
    print("Configure Agent backend?")
    print("1. Existing local Agent")
    print("2. OpenAI-compatible LLM")
    print("3. Local HTTP Agent")
    print("4. CLI/subprocess Agent")
    print("5. Skip for now")
    choice = str(input_fn("Select backend [5]: ")).strip()
    if choice in {"", "5"}:
        return
    if choice == "2":
        args.agent_adapter = "openai-compatible"
        base_url = str(input_fn("LLM base URL [https://api.openai.com/v1]: ")).strip()
        if base_url:
            args.llm_base_url = base_url
        while not args.llm_model:
            args.llm_model = str(input_fn("LLM model: ")).strip()
        key_file = str(input_fn("Existing protected API key file [hidden input]: ")).strip()
        if key_file:
            args.llm_api_key_file = Path(key_file).expanduser()
            args.prompt_llm_api_key = False
        else:
            args.prompt_llm_api_key = True
        return
    raise ValueError("selected Agent backend is not implemented in this MVP installer")


def choose_network(args: argparse.Namespace, state: EnvironmentState, input_fn: object = input) -> None:
    if args.network != "auto":
        return
    if state.tailscale_ipv4:
        print("")
        print("Existing network detected:")
        print("")
        print("Tailscale")
        print("Connected")
        print(f"Address: {state.tailscale_ipv4}")
        answer = str(input_fn("Reuse existing Tailscale for AgentCom? [Y/n] ")).strip().lower()
        if answer in {"", "y", "yes"}:
            args.network = "tailscale"
            return
        print("")
        print("Available network providers:")
        print("1. Direct")
        print("2. NetBird")
        choice = str(input_fn("Select network provider [1]: ")).strip()
        if choice in {"", "1", "direct"}:
            args.network = "direct"
            return
        if choice in {"2", "netbird"}:
            args.network = "netbird"
            return
        raise ValueError("unsupported network provider selection")
    if args.allow_netbird_install:
        print("")
        print("No reusable existing overlay network was detected.")
        answer = str(input_fn("Use NetBird for AgentCom? [Y/n] ")).strip().lower()
        if answer in {"", "y", "yes"}:
            args.network = "netbird"
            return
    args.network = "direct"


def request_pairing(args: argparse.Namespace, state: EnvironmentState) -> PairingSecrets:
    if not args.pairing_url or not args.pairing_ca_sha256:
        raise ValueError("--pairing-url and --pairing-ca-sha256 are required for controller-assisted provisioning")
    request_id = secrets.token_urlsafe(32)
    request_secret = secrets.token_urlsafe(32)
    pairing_code = make_pairing_code()
    metadata = {
        "node_id": require_identity(args.node_id, "node id"),
        "agent_id": require_identity(args.agent_id, "agent id"),
        "display_name": args.display_name,
        "skill_id": require_identity(args.skill_id, "skill id"),
        "capability_description": args.skill_description,
        "network": args.network,
        "netbird_setup_required": args.network == "netbird" and not (state.netbird_connected and state.netbird_ipv4),
        "agentcom_installed": state.agentcom_installed,
        "tailscale_detected": state.tailscale_installed,
        "netbird_detected": state.netbird_installed,
    }
    payload = {
        "request_id": request_id,
        "request_secret_sha256": sha256_text(request_secret),
        "pairing_code": pairing_code,
        "ttl_seconds": args.pairing_ttl_seconds,
        "metadata": metadata,
    }
    https_json("POST", args.pairing_url, "/v1/pairing-requests", pinned_cert_sha256=args.pairing_ca_sha256, payload=payload, timeout=args.pairing_http_timeout)
    print("")
    print("Pairing")
    print("-------")
    print(f"Pairing code: {pairing_code}")
    print("Waiting for controller approval...")
    deadline = time.monotonic() + args.pairing_timeout
    while time.monotonic() < deadline:
        time.sleep(args.pairing_poll_interval)
        data = https_json("GET", args.pairing_url, f"/v1/pairing-requests/{request_id}", pinned_cert_sha256=args.pairing_ca_sha256, bearer=request_secret, timeout=args.pairing_http_timeout)
        status = data.get("status")
        if status == "PENDING":
            continue
        if status == "REJECTED":
            raise ValueError("PAIRING_REJECTED")
        if status == "EXPIRED":
            raise ValueError("PAIRING_EXPIRED")
        if status != "APPROVED":
            raise ValueError("PAIRING_FAILED")
        provisioning = data.get("provisioning")
        if not isinstance(provisioning, dict):
            raise ValueError("PAIRING_PROVISIONING_MALFORMED")
        credential = provisioning.get("agentcom_credential")
        if not isinstance(credential, str) or not credential.strip():
            raise ValueError("PAIRING_AGENTCOM_CREDENTIAL_MISSING")
        temp_dir = tempfile.TemporaryDirectory(prefix="agentcom-pairing.")
        base = Path(temp_dir.name)
        credential_file = base / "agentcom-peer.credential"
        write_private_file(credential_file, credential.strip() + "\n")
        netbird_file = None
        setup_key = provisioning.get("netbird_setup_key")
        if setup_key is not None:
            if not isinstance(setup_key, str) or not setup_key.strip():
                temp_dir.cleanup()
                raise ValueError("PAIRING_NETBIRD_SETUP_KEY_MALFORMED")
            netbird_file = base / "netbird.setup-key"
            write_private_file(netbird_file, setup_key.strip() + "\n")
        setup_key_id = provisioning.get("netbird_setup_key_id")
        if setup_key_id is not None and not isinstance(setup_key_id, str):
            temp_dir.cleanup()
            raise ValueError("PAIRING_NETBIRD_SETUP_KEY_MALFORMED")
        print("Pairing approved.")
        return PairingSecrets(temp_dir=temp_dir, credential_file=credential_file, netbird_setup_key_file=netbird_file, request_id=request_id, request_secret=request_secret, netbird_setup_key_id=setup_key_id)
    raise ValueError("PAIRING_APPROVAL_TIMEOUT")


def report_pairing_netbird_state(args: argparse.Namespace, pairing: PairingSecrets, state: str) -> None:
    if not pairing.netbird_setup_key_id:
        return
    try:
        https_json(
            "POST",
            args.pairing_url,
            f"/v1/pairing-requests/{pairing.request_id}/netbird-{state}",
            pinned_cert_sha256=args.pairing_ca_sha256,
            payload={},
            bearer=pairing.request_secret,
            timeout=args.pairing_http_timeout,
        )
    except Exception as exc:
        print(f"agentcom-installer: NetBird setup-key cleanup status unavailable: {sanitize(exc, 300)}", file=sys.stderr)


def config_fingerprint(config: dict[str, object], release_id: str) -> str:
    non_secret = {
        "release_id": release_id,
        "node_id": config["node_id"],
        "agent_id": config["agent_id"],
        "display_name": config["display_name"],
        "listen_host": config["listen_host"],
        "listen_port": config["listen_port"],
        "advertised_url": config["advertised_url"],
        "skill_id": config["skills"][0]["id"],
        "agent_adapter": config.get("agent_adapter"),
    }
    return hashlib.sha256(json.dumps(non_secret, sort_keys=True).encode("utf-8")).hexdigest()


def build_config(args: argparse.Namespace, install_root: Path, listen_host: str, advertised_url: str) -> dict[str, object]:
    runtime_dir = install_root / "runtime"
    credential_path = runtime_dir / "credentials" / "peer.credential"
    skill_id = require_identity(args.skill_id, "skill id")
    config: dict[str, object] = {
        "node_id": require_identity(args.node_id, "node id"),
        "agent_id": require_identity(args.agent_id, "agent id"),
        "peer_id": require_identity(args.agent_id, "agent id"),
        "display_name": args.display_name,
        "listen_host": listen_host,
        "listen_port": args.listen_port,
        "advertised_url": advertised_url,
        "supported_a2a_version": "1.0",
        "binding": "HTTP+JSON",
        "skills": [{"id": skill_id, "name": args.skill_name or args.display_name or skill_id, "description": args.skill_description or skill_id, "tags": [], "input_modes": ["text/plain"], "output_modes": ["text/plain"]}],
        "capabilities": {"streaming": False, "push_notifications": False, "extended_agent_card": False},
        "driver_type": "reference",
        "credential_secret_file": str(credential_path),
        "persistence_path": str(runtime_dir / "peer.sqlite3"),
        "hosted_agent_ids": [args.agent_id],
        "pairing_policy": {"require_approval": True, "allow_incoming": True, "allow_outgoing": True, "allowed_peer_ids": []},
        "audit": {"enabled": True, "redact_secrets": True},
    }
    if args.agent_adapter:
        if args.agent_adapter != "openai-compatible":
            raise ValueError("unsupported agent adapter")
        if not args.llm_model:
            raise ValueError("--llm-model is required with --agent-adapter")
        if args.llm_api_key_file is None:
            raise ValueError("--llm-api-key-file is required with --agent-adapter")
        validate_secret_file(args.llm_api_key_file, "LLM API key")
        config["agent_adapter"] = {
            "provider": "openai-compatible",
            "skill_id": skill_id,
            "model": args.llm_model,
            "base_url": validate_provider_base_url(args.llm_base_url, "LLM base URL"),
            "api_key_file": str(runtime_dir / "credentials" / "llm-api.key"),
            "system_instruction": args.llm_system_instruction or "",
            "timeout_seconds": args.llm_timeout_seconds,
            "max_output_tokens": args.llm_max_output_tokens,
            "max_response_chars": args.llm_max_response_chars,
        }
    return config


def plan_install(args: argparse.Namespace, state: EnvironmentState, install_root: Path, release_id: str) -> tuple[InstallPlan, dict[str, object]]:
    if not state.linux:
        raise ValueError("Linux host required")
    if not state.python_ok:
        raise ValueError("Python 3.12 or newer required")
    listen_host = args.listen_host
    advertised_url = args.advertised_url
    network_state = "DIRECT_READY"
    changes = ["install AgentCom Peer", "provision AgentCom authentication", "configure Agent identity"]
    if args.network == "tailscale":
        if state.tailscale_ipv4 is None:
            raise ValueError("TAILSCALE_NOT_READY")
        listen_host = state.tailscale_ipv4 if args.listen_host_derived else listen_host
        advertised_url = f"http://{state.tailscale_ipv4}:{args.listen_port}"
        network_state = "TAILSCALE_READY"
    elif args.network == "netbird":
        if state.netbird_connected and state.netbird_ipv4:
            listen_host = state.netbird_ipv4 if args.listen_host_derived else listen_host
            advertised_url = f"http://{state.netbird_ipv4}:{args.listen_port}"
            network_state = "NETBIRD_READY"
        else:
            network_state = "NETBIRD_NOT_READY"
            changes.insert(0, "enroll this host in the approved AgentCom NetBird network")
            if not state.netbird_installed:
                changes.insert(0, "install NetBird client using the official package repository")
                if not args.allow_netbird_install:
                    raise ValueError("NETBIRD_INSTALL_REQUIRES_EXPLICIT_APPROVAL")
            if args.netbird_setup_key_file is None and not args.pairing_url:
                raise ValueError("NETBIRD_SETUP_KEY_REQUIRED")
            if args.netbird_setup_key_file is not None:
                validate_secret_file(args.netbird_setup_key_file, "NetBird setup-key")
            listen_host = "pending NetBird setup"
            advertised_url = "pending NetBird setup"
    elif args.network != "direct":
        raise ValueError("unsupported network provider")
    if args.network == "direct":
        advertised_url = validate_url(advertised_url or f"http://{listen_host}:{args.listen_port}", "advertised URL")
    if args.network != "netbird" or network_state == "NETBIRD_READY":
        validate_url(advertised_url, "advertised URL")
    if args.node_id == args.agent_id:
        raise ValueError("node_id and agent_id must be distinct")
    config = build_config(args, install_root, listen_host, advertised_url)
    fingerprint = config_fingerprint(config, release_id)
    existing_state = "fresh"
    manifest_path = install_root / ".agentcom-install.json"
    if manifest_path.exists():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if existing.get("release_id") == release_id and existing.get("config_fingerprint") == fingerprint:
            existing_state = "same-release-config"
            changes = ["validate existing AgentCom installation"]
        elif args.approve_upgrade:
            existing_state = "approved-upgrade"
            changes.insert(0, "upgrade existing managed AgentCom installation")
        else:
            raise ValueError("different managed AgentCom installation exists; explicit upgrade approval required")
    elif install_root.exists() and any(install_root.iterdir()):
        allowed = {"runtime", "releases"}
        unexpected = [path.name for path in install_root.iterdir() if path.name not in allowed]
        if unexpected:
            raise ValueError("unrecognized existing installation directory; refusing to modify")
        existing_state = "managed-partial"
    if args.agent_adapter:
        changes.append("configure optional Agent Connector")
    credential_status = "controller-assisted provisioning" if args.pairing_url else "protected file handoff"
    return InstallPlan(changes, listen_host, advertised_url, network_state, install_root, release_id, existing_state, credential_status), config


def format_plan(state: EnvironmentState, plan: InstallPlan) -> str:
    lines = [
        "AgentCom Setup",
        "",
        "Environment",
        "-----------",
        f"Linux                     {'PASS' if state.linux else 'FAIL'}",
        f"Python                    {'PASS' if state.python_ok else 'FAIL'}",
        f"AgentCom                  {'installed' if state.agentcom_installed else 'not installed'}",
        f"NetBird                   {'connected' if state.netbird_connected else 'installed' if state.netbird_installed else 'not installed'}",
        f"Tailscale                 {'connected: ' + state.tailscale_ipv4 if state.tailscale_ipv4 else 'detected' if state.tailscale_installed else 'not detected'}",
        "",
        "Requested changes",
        "-----------------",
    ]
    lines.extend(f"- {item}" for item in plan.requested_changes)
    lines.extend(["", "Will NOT modify", "---------------"])
    lines.extend(f"- {item}" for item in WILL_NOT_MODIFY)
    lines.extend([
        "",
        f"Network state: {plan.network_state}",
        f"AgentCom listen address: {plan.listen_host}",
        f"AgentCom advertised endpoint: {plan.advertised_url}",
        f"Install root: {plan.install_root}",
        f"Release: {plan.release_id}",
        f"Credential: {plan.credential_status}",
    ])
    return "\n".join(lines)


def confirm_plan(args: argparse.Namespace, rendered_plan: str, input_fn: object = input) -> None:
    print(rendered_plan)
    if args.check:
        return
    if args.approve:
        return
    answer = str(input_fn("Proceed? [y/N] ")).strip().lower()
    if answer not in {"y", "yes"}:
        raise ValueError("installation rejected")


def safe_extract_archive(archive_path: Path, destination: Path) -> None:
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as archive:
        archive.extractall(destination, filter="data")


def safe_extract_release_root(archive_path: Path, destination: Path) -> None:
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="agentcom-release.") as tmp:
        staging = Path(tmp)
        safe_extract_archive(archive_path, staging)
        entries = list(staging.iterdir())
        if len(entries) != 1 or not entries[0].is_dir():
            raise ValueError("release archive has unexpected top-level layout")
        release_root = entries[0]
        if not (release_root / "agentcom_installer.py").is_file() or not (release_root / "agentcom-peer").is_file():
            raise ValueError("release archive is missing required AgentCom entry points")
        for entry in release_root.iterdir():
            shutil.move(str(entry), destination / entry.name)


def write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    path.chmod(0o600)


def copy_secret_file(source: Path, destination: Path) -> None:
    validate_secret_file(source, destination.name)
    write_private_file(destination, source.read_text(encoding="utf-8").strip() + "\n")


def prompt_llm_secret_if_needed(args: argparse.Namespace) -> tempfile.TemporaryDirectory[str] | None:
    if not args.agent_adapter or args.llm_api_key_file is not None:
        return None
    if not args.prompt_llm_api_key:
        raise ValueError("--llm-api-key-file is required with --agent-adapter unless --prompt-llm-api-key is used")
    secret = getpass.getpass("LLM API key (input hidden): ").strip()
    if not secret:
        raise ValueError("LLM API key is required")
    temp_dir = tempfile.TemporaryDirectory(prefix="agentcom-llm.")
    path = Path(temp_dir.name) / "llm-api.key"
    write_private_file(path, secret + "\n")
    args.llm_api_key_file = path
    return temp_dir


def upgrade_existing_install(args: argparse.Namespace, install_root: Path, release_id: str) -> int:
    from agentcom_update import apply_local_archive_update

    print("AgentCom Managed Upgrade")
    print("------------------------")
    print(f"Install root: {install_root}")
    print(f"New release: {release_id}")
    print("")
    print("Will preserve existing AgentCom identity, credentials, network settings, LLM configuration, registry, and Room state.")
    print("Will not reinstall Tailscale, NetBird, SSH, firewall, Docker, or unrelated services.")
    if not args.approve_upgrade:
        answer = input("Proceed? [y/N]: ").strip()
        if answer not in {"y", "Y"}:
            raise ValueError("upgrade rejected")
    apply_local_archive_update(
        install_root=install_root,
        archive_path=args.release_archive,
        release_id=release_id,
        version=args.product_version,
        sha256=args.release_sha256,
        update_manifest_url=args.update_manifest_url or None,
    )
    print("READY: AgentCom upgraded")
    return 0


def install_release(args: argparse.Namespace, plan: InstallPlan, config: dict[str, object]) -> None:
    from agentcom_update import install_stable_launcher

    install_root = plan.install_root
    manifest_path = install_root / ".agentcom-install.json"
    if plan.existing_state == "same-release-config" and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        peer = Path(str(manifest["release_dir"])) / "agentcom-peer"
        config_path = Path(str(manifest["config_path"]))
        validate = subprocess.run([str(peer), "validate", "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=30)
        if validate.returncode != 0:
            raise ValueError(f"agentcom-peer validate failed: {sanitize(validate.stderr or validate.stdout)}")
        status = subprocess.run([str(peer), "status", "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=30)
        if args.start and status.returncode != 0:
            start = subprocess.run([str(peer), "start", "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=30)
            if start.returncode != 0:
                raise ValueError(f"agentcom-peer start failed: {sanitize(start.stderr or start.stdout)}")
        install_stable_launcher(install_root, args.bin_dir)
        return
    release_dir = install_root / "releases" / plan.release_id
    runtime_dir = install_root / "runtime"
    credentials_dir = runtime_dir / "credentials"
    for directory in (install_root, install_root / "releases", runtime_dir, credentials_dir):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    if not release_dir.exists():
        safe_extract_release_root(args.release_archive, release_dir)
    config_path = runtime_dir / "peer.json"
    write_private_file(config_path, json.dumps(config, indent=2, sort_keys=True) + "\n")
    copy_secret_file(args.credential_file, credentials_dir / "peer.credential")
    if args.agent_adapter:
        copy_secret_file(args.llm_api_key_file, credentials_dir / "llm-api.key")
    manifest = {
        "release_id": plan.release_id,
        "product_version": args.product_version,
        "artifact_sha256": args.release_sha256.lower(),
        "config_fingerprint": config_fingerprint(config, plan.release_id),
        "release_dir": str(release_dir),
        "config_path": str(config_path),
        "runtime_dir": str(runtime_dir),
        "bin_dir": str(args.bin_dir.expanduser()),
    }
    if args.update_manifest_url:
        manifest["update_manifest_url"] = args.update_manifest_url
    write_private_file(install_root / ".agentcom-install.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    peer = release_dir / "agentcom-peer"
    for command in ("validate", "preflight"):
        result = subprocess.run([str(peer), command, "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=30)
        if result.returncode != 0:
            raise ValueError(f"agentcom-peer {command} failed: {sanitize(result.stderr or result.stdout)}")
    if args.start:
        result = subprocess.run([str(peer), "start", "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=30)
        if result.returncode != 0:
            raise ValueError(f"agentcom-peer start failed: {sanitize(result.stderr or result.stdout)}")
    install_stable_launcher(install_root, args.bin_dir)


def uninstall(args: argparse.Namespace) -> int:
    install_root = args.install_root.expanduser()
    manifest_path = install_root / ".agentcom-install.json"
    if not manifest_path.exists():
        print("AgentCom installation already absent")
        return 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    config_path = Path(str(manifest["config_path"]))
    release_dir = Path(str(manifest["release_dir"]))
    peer = release_dir / "agentcom-peer"
    if peer.exists() and config_path.exists():
        subprocess.run([str(peer), "stop", "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=20)
        subprocess.run([str(peer), "remove", "--config", str(config_path), "--yes"], check=False, text=True, capture_output=True, timeout=20)
    managed = {config_path, Path(str(manifest["runtime_dir"])) / "credentials" / "peer.credential", Path(str(manifest["runtime_dir"])) / "credentials" / "llm-api.key", manifest_path}
    for path in managed:
        if path.exists():
            path.unlink()
    if release_dir.exists():
        shutil.rmtree(release_dir)
    for directory in (Path(str(manifest["runtime_dir"])) / "credentials", Path(str(manifest["runtime_dir"])), install_root / "releases", install_root):
        if directory.exists():
            try:
                directory.rmdir()
            except OSError:
                raise ValueError(f"unexpected files remain in managed directory: {directory}")
    print("AgentCom installation removed")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom-installer")
    parser.add_argument("--release-archive", type=Path)
    parser.add_argument("--release-sha256", default="")
    parser.add_argument("--release-id", default="")
    parser.add_argument("--product-version", default="0.18.4")
    parser.add_argument("--update-manifest-url", default="")
    parser.add_argument("--install-root", type=Path, default=DEFAULT_INSTALL_ROOT)
    parser.add_argument("--bin-dir", type=Path)
    parser.add_argument("--network", choices=("auto", "direct", "tailscale", "netbird"), default="direct")
    parser.add_argument("--allow-netbird-install", action="store_true")
    parser.add_argument("--netbird-setup-key-file", type=Path)
    parser.add_argument("--credential-file", type=Path)
    parser.add_argument("--node-id", default="")
    parser.add_argument("--agent-id", default="")
    parser.add_argument("--display-name", default="")
    parser.add_argument("--skill-id", default="")
    parser.add_argument("--skill-name", default="")
    parser.add_argument("--skill-description", default="")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=18443)
    parser.add_argument("--advertised-url", default="")
    parser.add_argument("--agent-adapter", choices=("openai-compatible",))
    parser.add_argument("--prompt-agent-backend", action="store_true")
    parser.add_argument("--llm-api-key-file", type=Path)
    parser.add_argument("--prompt-llm-api-key", action="store_true")
    parser.add_argument("--llm-base-url", default="https://api.openai.com/v1")
    parser.add_argument("--llm-model", default="")
    parser.add_argument("--llm-system-instruction", default="")
    parser.add_argument("--llm-timeout-seconds", type=float, default=30.0)
    parser.add_argument("--llm-max-output-tokens", type=int, default=128)
    parser.add_argument("--llm-max-response-chars", type=int, default=4000)
    parser.add_argument("--pairing-url", default="")
    parser.add_argument("--pairing-ca-sha256", default="")
    parser.add_argument("--pairing-timeout", type=float, default=900.0)
    parser.add_argument("--pairing-http-timeout", type=float, default=10.0)
    parser.add_argument("--pairing-poll-interval", type=float, default=2.0)
    parser.add_argument("--pairing-ttl-seconds", type=int, default=900)
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--approve-upgrade", action="store_true")
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.set_defaults(listen_host_derived=True)
    return parser


def run(argv: list[str] | None = None, *, input_fn: object = input) -> int:
    args = build_parser().parse_args(argv)
    pairing_secrets: PairingSecrets | None = None
    llm_temp_dir: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.uninstall:
            return uninstall(args)
        if args.release_archive is None:
            raise ValueError("--release-archive is required")
        if not args.upgrade and not args.pairing_url and args.credential_file is None:
            raise ValueError("--credential-file is required unless controller pairing is used")
        if not 1 <= args.listen_port <= 65535:
            raise ValueError("--listen-port must be between 1 and 65535")
        verify_archive(args.release_archive, args.release_sha256)
        release_id = args.release_id or args.release_sha256[:16].lower()
        if not IDENTITY_PATTERN.fullmatch(release_id):
            raise ValueError("release id must be a safe identifier")
        install_root = args.install_root.expanduser()
        if args.bin_dir is None:
            default_root = DEFAULT_INSTALL_ROOT.expanduser()
            args.bin_dir = Path("~/.local/bin").expanduser() if install_root == default_root else install_root.parent / "bin"
        if args.upgrade:
            return upgrade_existing_install(args, install_root, release_id)
        state = inspect_environment(install_root)
        prompt_default_identity(args, input_fn)
        if not args.node_id or not args.agent_id or not args.skill_id:
            raise ValueError("--node-id, --agent-id, and --skill-id are required")
        if not args.display_name:
            args.display_name = args.agent_id
        if args.skill_description:
            args.skill_description = require_human_text(args.skill_description, "Agent description")
        if args.display_name:
            args.display_name = require_human_text(args.display_name, "Agent name")
        prompt_agent_backend(args, input_fn)
        choose_network(args, state, input_fn)
        if args.check and args.pairing_url and args.credential_file is None:
            temp_dir = tempfile.TemporaryDirectory(prefix="agentcom-pairing-check.")
            credential_file = Path(temp_dir.name) / "agentcom-peer.credential"
            write_private_file(credential_file, "check-placeholder\n")
            pairing_secrets = PairingSecrets(temp_dir=temp_dir, credential_file=credential_file, netbird_setup_key_file=None, request_id="", request_secret="", netbird_setup_key_id=None)
            args.credential_file = credential_file
        elif args.pairing_url:
            pairing_secrets = request_pairing(args, state)
            args.credential_file = pairing_secrets.credential_file
            if pairing_secrets.netbird_setup_key_file is not None:
                args.netbird_setup_key_file = pairing_secrets.netbird_setup_key_file
        assert args.credential_file is not None
        validate_secret_file(args.credential_file, "AgentCom credential")
        llm_temp_dir = prompt_llm_secret_if_needed(args)
        plan, config = plan_install(args, state, install_root, release_id)
        confirm_plan(args, format_plan(state, plan), input_fn)
        if args.check:
            print("READY_CHECK: no changes made")
            return 0
        if args.network == "netbird":
            try:
                netbird_ip = prepare_netbird_after_approval(args, plan, state)
            except Exception:
                if pairing_secrets is not None:
                    report_pairing_netbird_state(args, pairing_secrets, "unused")
                raise
            if pairing_secrets is not None:
                report_pairing_netbird_state(args, pairing_secrets, "consumed")
            args.listen_host = netbird_ip
            args.advertised_url = f"http://{netbird_ip}:{args.listen_port}"
            plan = InstallPlan(
                requested_changes=plan.requested_changes,
                listen_host=netbird_ip,
                advertised_url=args.advertised_url,
                network_state="NETBIRD_READY",
                install_root=plan.install_root,
                release_id=plan.release_id,
                existing_state=plan.existing_state,
                credential_status=plan.credential_status,
            )
            config = build_config(args, install_root, netbird_ip, args.advertised_url)
        install_release(args, plan, config)
        print("READY: AgentCom installed")
        return 0
    except Exception as exc:
        print(f"agentcom-installer: {sanitize(exc)}", file=sys.stderr)
        return 1
    finally:
        if pairing_secrets is not None:
            pairing_secrets.temp_dir.cleanup()
        if llm_temp_dir is not None:
            llm_temp_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(run())
