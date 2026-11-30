from __future__ import annotations

import argparse
import curses
import getpass
import json
import os
import re
import secrets
import select
import stat
import sys
import threading
import time
import unicodedata
import urllib.error
from urllib.parse import quote
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from agentcom_client import DEFAULT_CREDENTIAL_STORE, credential_path, fetch_agent_card, read_credential, request_pairing
from agentcom_installer import validate_provider_base_url, write_private_file
from agentcom_pairing import sanitize_terminal
from agentcom_peer.config import load_config
from agentcom_peer.connector import AgentConnectorError, AgentRequest, build_connector
from agentcom_peer.constants import A2A_BINDING_HEADER, A2A_PROTOCOL_BINDING, A2A_PROTOCOL_VERSION, A2A_VERSION_HEADER, RUNTIME_METADATA_EXTENSION_URI
from agentcom_peer.store import PeerStore
from agentcom_room import Room, RoomInvitation, RoomMember, RoomStore, TASK_TERMINAL_STATES, render_room, require_identity, require_text
from agentcom_update import UpdateError, apply_update, version_text


DEFAULT_AGENT_REGISTRY = Path("~/.config/agentcom/agents.json")
DEFAULT_INSTALL_ROOT = Path("~/.local/share/agentcom-peer")
DEFAULT_ACCEPTED_CREDENTIAL_STORE = Path("~/.local/share/agentcom/accepted-credentials")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_MODELS = ("openai/gpt-4o-mini",)
SECRET_SHAPED_RE = re.compile(
    r"\b(api[_-]?key|authorization|bearer|token|credential|secret)\b\s*[:=]\s*\S+|\bbearer\s+\S+",
    re.IGNORECASE,
)


class ProductError(RuntimeError):
    pass


def sanitize(value: object, limit: int = 4000) -> str:
    return sanitize_terminal(value, limit)


def safe_room_text(value: object, limit: int = 4000) -> str:
    return SECRET_SHAPED_RE.sub("[REDACTED]", sanitize(value, limit))


def normalize_human_metadata(value: object, *, fallback: str = "Agent", limit: int = 1000) -> str:
    text = sanitize_terminal(value or fallback, limit * 4)
    cleaned = []
    for char in text:
        category = unicodedata.category(char)
        if category == "Cs":
            continue
        if category == "Cc":
            cleaned.append(" " if char in {"\t", "\n", "\r"} else "")
            continue
        cleaned.append(char)
    normalized = re.sub(r"\s+", " ", "".join(cleaned)).strip()
    return (normalized or fallback)[:limit]


def normalize_model_metadata(value: object, *, limit: int = 200) -> str:
    text = sanitize_terminal(value or "", limit * 4)
    cleaned = []
    for char in text:
        category = unicodedata.category(char)
        if category in {"Cs", "Cc"}:
            continue
        cleaned.append(char)
    normalized = re.sub(r"\s+", " ", "".join(cleaned)).strip()
    return normalized[:limit]


def normalize_runtime_state(value: object) -> str:
    normalized = normalize_model_metadata(value, limit=40).upper().replace(" ", "_")
    allowed = {"READY", "THINKING", "WRITING", "USING_TOOL", "WORKING", "WAITING", "OFFLINE", "ERROR", "UNAVAILABLE", "STALE", "UNKNOWN"}
    return normalized if normalized in allowed else ""


def read_json_file(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ProductError(f"{path} must contain a JSON object")
    return data


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp_path = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True, ensure_ascii=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.chmod(0o600)
        os.replace(tmp_path, path)
        path.chmod(0o600)
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class KnownAgent:
    agent_id: str
    display_name: str
    capability: str
    endpoint: str
    skill_id: str
    credential_peer_id: str | None = None
    model_provider: str = ""
    model_name: str = ""
    runtime_state: str = ""
    protocol: str = "AgentCom"
    protocol_version: str = ""
    protocol_binding: str = ""
    capabilities: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.agent_id, "agent_id")
        require_identity(self.skill_id, "skill_id")
        if self.credential_peer_id:
            require_identity(self.credential_peer_id, "credential_peer_id")
        return {
            "agent_id": self.agent_id,
            "display_name": require_text(normalize_human_metadata(self.display_name, fallback=self.agent_id, limit=200), "Agent name", limit=200),
            "capability": require_text(normalize_human_metadata(self.capability or "Agent", fallback="Agent", limit=1000), "Capability", limit=1000),
            "endpoint": require_text(self.endpoint, "endpoint", limit=500),
            "skill_id": self.skill_id,
            "credential_peer_id": self.credential_peer_id or self.agent_id,
            "model_provider": normalize_model_metadata(self.model_provider, limit=120),
            "model_name": normalize_model_metadata(self.model_name, limit=200),
            "runtime_state": normalize_runtime_state(self.runtime_state),
            "protocol": normalize_human_metadata(self.protocol or "AgentCom", fallback="AgentCom", limit=40),
            "protocol_version": normalize_model_metadata(self.protocol_version, limit=40),
            "protocol_binding": normalize_model_metadata(self.protocol_binding, limit=80),
            "capabilities": [normalize_human_metadata(item, fallback="Capability", limit=400) for item in self.capabilities if str(item).strip()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "KnownAgent":
        return cls(
            agent_id=str(data["agent_id"]),
            display_name=normalize_human_metadata(data["display_name"], fallback=str(data["agent_id"]), limit=200),
            capability=normalize_human_metadata(data.get("capability") or data.get("description") or "Agent", fallback="Agent", limit=1000),
            endpoint=str(data["endpoint"]).rstrip("/"),
            skill_id=str(data["skill_id"]),
            credential_peer_id=str(data.get("credential_peer_id") or data["agent_id"]),
            model_provider=normalize_model_metadata(data.get("model_provider") or "", limit=120),
            model_name=normalize_model_metadata(data.get("model_name") or "", limit=200),
            runtime_state=normalize_runtime_state(data.get("runtime_state") or ""),
            protocol=normalize_human_metadata(data.get("protocol") or "AgentCom", fallback="AgentCom", limit=40),
            protocol_version=normalize_model_metadata(data.get("protocol_version") or "", limit=40),
            protocol_binding=normalize_model_metadata(data.get("protocol_binding") or "", limit=80),
            capabilities=tuple(normalize_human_metadata(item, fallback="Capability", limit=400) for item in list(data.get("capabilities") or []) if str(item).strip()),
        )


class AgentRegistry:
    def __init__(self, path: Path = DEFAULT_AGENT_REGISTRY) -> None:
        self.path = path.expanduser()

    def load(self) -> list[KnownAgent]:
        if not self.path.exists():
            return []
        mode = stat.S_IMODE(self.path.stat().st_mode)
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ProductError(f"agent registry is not protected: {self.path}")
        data = read_json_file(self.path)
        return [KnownAgent.from_dict(item) for item in list(data.get("agents", []))]

    def save(self, agents: list[KnownAgent]) -> None:
        write_private_json(self.path, {"agents": [agent.to_dict() for agent in agents]})

    def upsert(self, agent: KnownAgent) -> None:
        agents = [item for item in self.load() if item.agent_id != agent.agent_id and item.display_name.casefold() != agent.display_name.casefold()]
        agents.append(agent)
        self.save(sorted(agents, key=lambda item: item.display_name.casefold()))

    def resolve(self, name: str) -> KnownAgent:
        wanted = name.casefold().strip()
        matches = [agent for agent in self.load() if agent.display_name.casefold() == wanted or agent.agent_id.casefold() == wanted]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            partial = [agent for agent in self.load() if wanted and wanted in agent.display_name.casefold()]
            if len(partial) == 1:
                return partial[0]
            raise ProductError(f"unknown Agent: {name}")
        raise ProductError(f"ambiguous Agent name: {name}")


def card_to_known_agent(card: dict[str, Any]) -> KnownAgent:
    extensions = card.get("capabilities", {}).get("extensions", [])
    params = {}
    runtime_params: dict[str, Any] = {}
    if isinstance(extensions, list):
        for item in extensions:
            if isinstance(item, dict) and isinstance(item.get("params"), dict):
                if item.get("uri") == RUNTIME_METADATA_EXTENSION_URI:
                    runtime_params.update(item["params"])
                else:
                    params.update(item["params"])
    skills = [item for item in card.get("skills", []) if isinstance(item, dict)] if isinstance(card.get("skills"), list) else []
    skill = skills[0] if skills else {}
    interfaces = card.get("supportedInterfaces") if isinstance(card.get("supportedInterfaces"), list) else []
    interface = interfaces[0] if interfaces and isinstance(interfaces[0], dict) else {}
    agent_id = str(params.get("agentId") or card.get("name") or "")
    skill_id = str(skill.get("id") or "")
    endpoint = str(interface.get("url") or "")
    if not agent_id or not skill_id or not endpoint:
        raise ProductError("Agent Card does not contain a usable AgentCom identity, skill, and endpoint")
    capabilities: list[str] = []
    for item in skills:
        skill_name = normalize_human_metadata(item.get("name") or "", fallback="", limit=300)
        skill_description = normalize_human_metadata(item.get("description") or "", fallback="", limit=600)
        if skill_name and skill_name not in capabilities:
            capabilities.append(skill_name)
        if skill_description and skill_description not in capabilities:
            capabilities.append(skill_description)
    return KnownAgent(
        agent_id=agent_id,
        display_name=normalize_human_metadata(card.get("name") or agent_id, fallback=agent_id, limit=200),
        capability=normalize_human_metadata(card.get("description") or skill.get("description") or "Agent", fallback="Agent", limit=1000),
        endpoint=endpoint.rstrip("/"),
        skill_id=skill_id,
        model_provider=normalize_model_metadata(runtime_params.get("modelProvider") or runtime_params.get("model_provider") or "", limit=120),
        model_name=normalize_model_metadata(runtime_params.get("modelName") or runtime_params.get("model_name") or "", limit=200),
        runtime_state=normalize_runtime_state(runtime_params.get("runtimeState") or runtime_params.get("runtime_state") or ""),
        protocol="A2A",
        protocol_version=str(interface.get("protocolVersion") or ""),
        protocol_binding=str(interface.get("protocolBinding") or ""),
        capabilities=tuple(capabilities),
    )


def local_peer_config(install_root: Path = DEFAULT_INSTALL_ROOT) -> dict[str, Any]:
    manifest_path = install_root.expanduser() / ".agentcom-install.json"
    if not manifest_path.exists():
        raise ProductError("local AgentCom Peer is not installed")
    manifest = read_json_file(manifest_path)
    config_path = Path(str(manifest["config_path"]))
    config = read_json_file(config_path)
    return config


def local_agent_from_config(config: dict[str, Any]) -> KnownAgent:
    skills = config.get("skills") if isinstance(config.get("skills"), list) else []
    skill = skills[0] if skills and isinstance(skills[0], dict) else {}
    adapter = config.get("agent_adapter") if isinstance(config.get("agent_adapter"), dict) else {}
    return KnownAgent(
        agent_id=str(config["agent_id"]),
        display_name=str(config.get("display_name") or config["agent_id"]),
        capability=str(skill.get("description") or "Agent"),
        endpoint=str(config["advertised_url"]).rstrip("/"),
        skill_id=str(skill.get("id") or ""),
        model_provider=normalize_model_metadata(adapter.get("provider") or "", limit=120),
        model_name=normalize_model_metadata(adapter.get("model") or "", limit=200),
        runtime_state="READY" if adapter else "UNAVAILABLE",
        protocol="AgentCom",
        protocol_version=str(config.get("supported_a2a_version") or ""),
        protocol_binding=str(config.get("binding") or ""),
        capabilities=tuple(
            normalize_human_metadata(item, fallback="", limit=600)
            for skill_item in skills
            for item in (skill_item.get("name") or "", skill_item.get("description") or "")
            if str(item).strip()
        ),
    )


def online_state(agent: KnownAgent, *, timeout: float = 2.0) -> str:
    try:
        card = fetch_agent_card(agent.endpoint, timeout=timeout)
        card_to_known_agent(card)
        return "Online"
    except Exception:
        return "Offline"


def probe_agent_presence(endpoint: str, *, timeout: float = 0.75) -> str:
    """Return a reachability state without trusting stored Agent Card metadata."""
    health_url = endpoint.rstrip("/") + "/health"
    request = urllib.request.Request(health_url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status < 200 or response.status >= 300:
                raise ProductError(f"Agent health probe returned HTTP {response.status}")
            response.read(4096)
        return "READY"
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "READY"
        raise


def merge_agent_metadata(existing: KnownAgent, refreshed: KnownAgent) -> KnownAgent:
    if refreshed.agent_id != existing.agent_id:
        return KnownAgent(
            existing.agent_id,
            existing.display_name,
            existing.capability,
            existing.endpoint,
            existing.skill_id,
            existing.credential_peer_id,
            existing.model_provider,
            existing.model_name,
            "STALE",
            existing.protocol,
            existing.protocol_version,
            existing.protocol_binding,
            existing.capabilities,
        )
    return KnownAgent(
        agent_id=existing.agent_id,
        display_name=refreshed.display_name or existing.display_name,
        capability=refreshed.capability or existing.capability,
        endpoint=refreshed.endpoint or existing.endpoint,
        skill_id=refreshed.skill_id or existing.skill_id,
        credential_peer_id=existing.credential_peer_id or refreshed.credential_peer_id,
        model_provider=refreshed.model_provider,
        model_name=refreshed.model_name,
        runtime_state=refreshed.runtime_state or "READY",
        protocol=refreshed.protocol or existing.protocol,
        protocol_version=refreshed.protocol_version or existing.protocol_version,
        protocol_binding=refreshed.protocol_binding or existing.protocol_binding,
        capabilities=refreshed.capabilities or existing.capabilities,
    )


def refresh_registry_metadata(registry: AgentRegistry, *, timeout: float = 0.75) -> list[KnownAgent]:
    agents = registry.load()
    updated: list[KnownAgent] = []
    changed = False
    for agent in agents:
        try:
            refreshed = card_to_known_agent(fetch_agent_card(agent.endpoint, timeout=timeout))
            if refreshed.agent_id != agent.agent_id:
                stale = merge_agent_metadata(agent, refreshed)
                changed = changed or stale != agent
                updated.append(stale)
                continue
            presence = probe_agent_presence(agent.endpoint, timeout=timeout)
            merged = merge_agent_metadata(agent, refreshed)
            merged = KnownAgent(
                merged.agent_id, merged.display_name, merged.capability, merged.endpoint,
                merged.skill_id, merged.credential_peer_id, merged.model_provider,
                merged.model_name, presence, merged.protocol, merged.protocol_version,
                merged.protocol_binding, merged.capabilities,
            )
            changed = changed or merged != agent
            updated.append(merged)
        except Exception:
            offline = KnownAgent(
                agent.agent_id,
                agent.display_name,
                agent.capability,
                agent.endpoint,
                agent.skill_id,
                agent.credential_peer_id,
                agent.model_provider,
                agent.model_name,
                "OFFLINE",
                agent.protocol,
                agent.protocol_version,
                agent.protocol_binding,
                agent.capabilities,
            )
            changed = changed or offline != agent
            updated.append(offline)
    if changed:
        registry.save(updated)
    return updated


def render_agent_list(agents: list[KnownAgent], *, check_online: bool = False) -> str:
    lines = ["Available Agents", "----------------"]
    if not agents:
        lines.append("No known Agents.")
        return "\n".join(lines)
    for index, agent in enumerate(agents, start=1):
        state = online_state(agent) if check_online else runtime_label(agent, fallback="Discovered")
        lines.append(f"{index}. {sanitize(agent.display_name, 48):<48} {state}")
        lines.append(f"   {sanitize(model_label(agent), 100)}")
        lines.append(f"   {sanitize(agent.capability, 100)}")
    return "\n".join(lines)


def credential_peer_id(agent: KnownAgent) -> str:
    return agent.credential_peer_id or agent.agent_id


def read_agent_credential(agent: KnownAgent, credential_store: Path = DEFAULT_CREDENTIAL_STORE) -> str:
    peer_id = credential_peer_id(agent)
    try:
        return read_credential(peer_id, credential_store)
    except ValueError as exc:
        if credential_store.expanduser() == DEFAULT_CREDENTIAL_STORE.expanduser():
            raise ProductError(
                f"managed client credential is unavailable for {agent.display_name}; "
                f"import a protected peer credential with agentcom credentials import --peer {agent.display_name!r} --from <credential-file>"
            ) from exc
        raise


def import_agent_credential(agent: KnownAgent, source: Path, credential_store: Path = DEFAULT_CREDENTIAL_STORE) -> Path:
    peer_id = credential_peer_id(agent)
    source_path = source.expanduser()
    if not source_path.is_file() or source_path.is_symlink():
        raise ProductError("credential source must be a regular protected file")
    if source_path.name != f"{peer_id}.credential":
        raise ProductError("credential filename does not match the selected Agent identity")
    mode = stat.S_IMODE(source_path.stat().st_mode)
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ProductError("credential source must not be readable, writable, or executable by group/other")
    secret = source_path.read_text(encoding="utf-8").strip()
    if not secret:
        raise ProductError("credential source is empty")
    destination = credential_path(peer_id, credential_store)
    write_private_file(destination, secret + "\n")
    return destination


def write_accepted_inbound_credential(agent: KnownAgent, secret: str, store: Path | None = None) -> Path:
    peer_id = credential_peer_id(agent)
    destination = credential_path(peer_id, store or DEFAULT_ACCEPTED_CREDENTIAL_STORE)
    write_private_file(destination, secret.strip() + "\n")
    return destination


def issue_reverse_credential(agent: KnownAgent, store: Path | None = None) -> str:
    secret = secrets.token_urlsafe(32)
    write_accepted_inbound_credential(agent, secret, store)
    return secret


def maybe_adopt_explicit_credential(agent: KnownAgent, credential_store: Path) -> None:
    if credential_store.expanduser() == DEFAULT_CREDENTIAL_STORE.expanduser():
        return
    source = credential_path(credential_peer_id(agent), credential_store)
    if source.exists():
        import_agent_credential(agent, source, DEFAULT_CREDENTIAL_STORE)


def connect_to_agent(
    target: KnownAgent,
    *,
    local_agent: KnownAgent,
    credential_store: Path = DEFAULT_CREDENTIAL_STORE,
    accepted_credential_store: Path | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    secret = read_agent_credential(target, credential_store)
    requester_client_credential = issue_reverse_credential(target, accepted_credential_store)
    return request_pairing(
        target.endpoint,
        secret,
        sender_peer_id=local_agent.agent_id,
        sender_url=local_agent.endpoint,
        request_id=request_id,
        requester_client_credential=requester_client_credential,
    )


def http_json(method: str, url: str, *, timeout: float = 5.0) -> dict[str, Any]:
    request = urllib.request.Request(url, data=b"" if method != "GET" else None, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def authenticated_http_json(method: str, url: str, payload: dict[str, Any], secret: str, *, timeout: float = 10.0) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method=method,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {secret}",
            A2A_VERSION_HEADER: A2A_PROTOCOL_VERSION,
            A2A_BINDING_HEADER: A2A_PROTOCOL_BINDING,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def local_connection_records(local_endpoint: str) -> list[dict[str, Any]]:
    return list(http_json("GET", local_endpoint.rstrip("/") + "/operator/connections").get("connections", []))


def connection_records(endpoint: str) -> list[dict[str, Any]]:
    return local_connection_records(endpoint)


def connection_state_between(local_agent: KnownAgent, target: KnownAgent) -> str:
    states: list[str] = []
    try:
        for record in connection_records(local_agent.endpoint):
            if record.get("local_peer_id") == local_agent.agent_id and record.get("remote_peer_id") == target.agent_id:
                states.append(str(record.get("state") or ""))
    except Exception:
        pass
    try:
        for record in connection_records(target.endpoint):
            if record.get("local_peer_id") == target.agent_id and record.get("remote_peer_id") == local_agent.agent_id:
                states.append(str(record.get("state") or ""))
    except Exception:
        pass
    for state in ("approved", "requested", "disconnected", "rejected"):
        if state in states:
            return state
    return "absent"


def disconnect_from_agent(local_agent: KnownAgent, target: KnownAgent) -> dict[str, Any]:
    peer_path = quote(target.agent_id, safe="")
    local_result = http_json("POST", local_agent.endpoint.rstrip("/") + f"/operator/connections/peers/{peer_path}/disconnect")
    requester_path = quote(local_agent.agent_id, safe="")
    remote_result = http_json("POST", target.endpoint.rstrip("/") + f"/operator/connections/peers/{requester_path}/disconnect")
    return {"local": local_result.get("connection", {}), "remote": remote_result.get("connection", {})}


def repair_connection_credentials(local_agent: KnownAgent, target: KnownAgent, credential_store: Path = DEFAULT_CREDENTIAL_STORE) -> dict[str, Any]:
    if connection_state_between(local_agent, target) != "approved":
        raise ProductError(f"Agent relationship is not approved: {target.display_name}")
    reverse_credential = issue_reverse_credential(target)
    secret = read_agent_credential(target, credential_store)
    remote_result = authenticated_http_json(
        "POST",
        target.endpoint.rstrip("/") + "/operator/connections/credentials",
        {"sender_agent_id": local_agent.agent_id, "sender_url": local_agent.endpoint, "client_credential": reverse_credential},
        secret,
    )
    local_result = authenticated_http_json(
        "POST",
        local_agent.endpoint.rstrip("/") + "/operator/connections/credentials",
        {"sender_agent_id": target.agent_id, "sender_url": target.endpoint},
        reverse_credential,
    )
    return {"remote": remote_result, "local": local_result}


def render_connection_request(record: dict[str, Any], registry: AgentRegistry) -> str:
    remote_peer_id = str(record.get("remote_peer_id") or record.get("requester_peer_id") or "unknown")
    known = next((agent for agent in registry.load() if agent.agent_id == remote_peer_id), None)
    name = known.display_name if known else remote_peer_id
    capability = known.capability if known else "Unknown capability"
    lines = [
        "Incoming AgentCom Connection Request",
        "",
        "From:",
        sanitize(name, 160),
        "",
        "Capability:",
        sanitize(capability, 600),
        "",
        "Purpose:",
        "Agent communication",
        "",
        "Pairing / verification code:",
        sanitize(str(record.get("request_id", "")), 80),
        "",
        "Approve connection? [y/N]: ",
    ]
    return "\n".join(lines)


def connection_operator(
    *,
    local_endpoint: str,
    registry: AgentRegistry,
    input_fn: Callable[[str], str] = input,
    output: Any = sys.stdout,
    once: bool = True,
    poll_interval: float = 2.0,
) -> int:
    seen: set[str] = set()
    while True:
        pending = [item for item in local_connection_records(local_endpoint) if item.get("state") == "requested" and item.get("request_id") not in seen]
        for record in pending:
            request_id = str(record["request_id"])
            output.write(render_connection_request(record, registry))
            answer = str(input_fn("")).strip()
            if answer in {"y", "Y"}:
                http_json("POST", local_endpoint.rstrip("/") + f"/operator/connections/{request_id}/approve")
                output.write(f"Connection approved: {sanitize(request_id, 80)}\n")
            else:
                http_json("POST", local_endpoint.rstrip("/") + f"/operator/connections/{request_id}/reject")
                output.write(f"Connection rejected: {sanitize(request_id, 80)}\n")
            seen.add(request_id)
        if once:
            return 0
        time.sleep(poll_interval)


def setup_openrouter(
    *,
    install_root: Path,
    input_fn: Callable[[str], str] = input,
    secret_fn: Callable[[str], str] = getpass.getpass,
) -> Path:
    config = local_peer_config(install_root)
    runtime_credentials = install_root.expanduser() / "runtime" / "credentials"
    key_path = runtime_credentials / "llm-api.key"
    print("Configure AI model")
    print("")
    print("Provider:")
    print("1. OpenRouter")
    print("2. Skip")
    choice = str(input_fn("Select [1]: ")).strip() or "1"
    if choice != "1":
        raise ProductError("AI model setup skipped")
    secret = secret_fn("OpenRouter API key (input hidden): ").strip()
    if not secret:
        raise ProductError("OpenRouter API key is required")
    print("Select model:")
    for index, model in enumerate(OPENROUTER_MODELS, start=1):
        print(f"{index}. {model}")
    print(f"{len(OPENROUTER_MODELS) + 1}. manually enter model slug")
    selected = str(input_fn("Model [1]: ")).strip() or "1"
    if selected == str(len(OPENROUTER_MODELS) + 1):
        model = require_text(str(input_fn("Model slug: ")), "model", limit=200)
    else:
        index = int(selected)
        model = OPENROUTER_MODELS[index - 1]
    write_private_file(key_path, secret + "\n")
    skills = config.get("skills") if isinstance(config.get("skills"), list) else []
    skill_id = str((skills[0] if skills else {}).get("id") or "")
    require_identity(skill_id, "skill_id")
    config["agent_adapter"] = {
        "provider": "openai-compatible",
        "skill_id": skill_id,
        "model": model,
        "base_url": validate_provider_base_url(OPENROUTER_BASE_URL, "OpenRouter base URL"),
        "api_key_file": str(key_path),
        "system_instruction": str((config.get("agent_adapter") or {}).get("system_instruction") or ""),
        "timeout_seconds": 30,
        "max_output_tokens": 128,
        "max_response_chars": 4000,
    }
    manifest = read_json_file(install_root.expanduser() / ".agentcom-install.json")
    write_private_json(Path(str(manifest["config_path"])), config)
    print(f"OpenRouter configured with model {model}.")
    return key_path


def command_discover(args: argparse.Namespace) -> int:
    registry = AgentRegistry(args.registry)
    if args.add_card:
        card = fetch_agent_card(args.add_card, timeout=args.timeout)
        agent = card_to_known_agent(card)
        registry.upsert(agent)
        print(f"Added Agent: {sanitize(agent.display_name, 120)}")
        return 0
    print(render_agent_list(registry.load(), check_online=args.online))
    return 0


def command_connect(args: argparse.Namespace) -> int:
    registry = AgentRegistry(args.registry)
    agents = registry.load()
    if not args.agent:
        print(render_agent_list(agents, check_online=True))
        args.agent = input("Connect to Agent: ").strip()
    target = registry.resolve(args.agent)
    local = local_agent_from_config(local_peer_config(args.install_root))
    state = connection_state_between(local, target)
    if state == "approved":
        maybe_adopt_explicit_credential(target, args.credential_store)
        print(f"Already connected to {sanitize(target.display_name, 120)}.")
        print("Status: APPROVED")
        return 0
    if state == "requested":
        print(f"Connection request already pending for {sanitize(target.display_name, 120)}.")
        print("Status: WAITING FOR APPROVAL")
        return 0
    result = connect_to_agent(target, local_agent=local, credential_store=args.credential_store)
    maybe_adopt_explicit_credential(target, args.credential_store)
    pairing = result.get("pairing", {})
    print(f"Connection requested: {sanitize(target.display_name, 120)}")
    print(f"Status: {sanitize(pairing.get('operator_status') or pairing.get('state'), 120)}")
    print("Waiting for remote Agent approval.")
    return 0


def command_disconnect(args: argparse.Namespace) -> int:
    registry = AgentRegistry(args.registry)
    agents = registry.load()
    if not args.agent:
        local = local_agent_from_config(local_peer_config(args.install_root))
        connected = [agent for agent in agents if connection_state_between(local, agent) == "approved"]
        print(render_agent_list(connected))
        args.agent = input("Disconnect from Agent: ").strip()
    target = registry.resolve(args.agent)
    local = local_agent_from_config(local_peer_config(args.install_root))
    answer = str(input(f"Disconnect from {sanitize(target.display_name, 120)}? [y/N]: ")).strip()
    if answer not in {"y", "Y"}:
        print("Disconnect cancelled.")
        return 1
    disconnect_from_agent(local, target)
    print(f"Disconnected from {sanitize(target.display_name, 120)}.")
    return 0


def command_connections(args: argparse.Namespace) -> int:
    local = local_agent_from_config(local_peer_config(args.install_root))
    if getattr(args, "connections_command", None) == "repair":
        if not args.agent:
            raise ProductError("Agent name is required for connection repair")
        target = AgentRegistry(args.registry).resolve(args.agent)
        repair_connection_credentials(local, target, args.credential_store)
        print(f"Connection credentials repaired for {sanitize(target.display_name, 120)}.")
        print("Authentication: Bidirectional")
        return 0
    return connection_operator(local_endpoint=local.endpoint, registry=AgentRegistry(args.registry), once=not args.watch)


def command_llm(args: argparse.Namespace) -> int:
    if args.llm_command != "setup":
        raise ProductError("unknown llm command")
    setup_openrouter(install_root=args.install_root)
    return 0


def command_version(args: argparse.Namespace) -> int:
    print(version_text(args.install_root))
    return 0


def command_status(args: argparse.Namespace) -> int:
    print(version_text(args.install_root))
    try:
        config = local_peer_config(args.install_root)
        local = local_agent_from_config(config)
        print(f"Agent: {sanitize(local.display_name, 120)}")
        print(f"Peer: {sanitize(local.agent_id, 120)}")
        print(f"Runtime: {runtime_label(local, fallback='Unavailable')}")
        print(f"Model: {sanitize(model_label(local), 160)}")
        print(f"Endpoint: {sanitize(local.endpoint, 240)}")
        try:
            health = http_json("GET", local.endpoint.rstrip("/") + "/health", timeout=2.0)
            print(f"Peer health: {sanitize(health.get('status') or 'OK', 80)}")
        except Exception as exc:
            print(f"Peer health: unavailable ({sanitize(exc, 160)})")
    except Exception as exc:
        print(f"Agent: not configured ({sanitize(exc, 160)})")
    rooms = [room for room in list_rooms(RoomStore(args.room_store)) if room.state != "STOPPED"]
    tasks = [task for room in rooms for task in room.tasks.values()]
    active_tasks = [task for task in tasks if task.status not in TASK_TERMINAL_STATES]
    connected_agents = set()
    for room in rooms:
        connected_agents.update(member.agent_id for member in room.members.values() if member.state.casefold() in {"connected", "joined"})
    print(f"Rooms: {len(rooms)}")
    print(f"Connected Agents: {max(0, len(connected_agents) - 1)}")
    print(f"Active Tasks: {len(active_tasks)}")
    print("Web: run `agentcom web` (default http://127.0.0.1:3000)")
    return 0


def command_update(args: argparse.Namespace) -> int:
    return apply_update(
        install_root=args.install_root,
        manifest_url=args.manifest_url,
        check_only=args.check,
        approve=args.approve,
        allow_file=args.allow_file_update_source,
    )


def command_credentials(args: argparse.Namespace) -> int:
    if args.credentials_command != "import":
        raise ProductError("unknown credentials command")
    agent = AgentRegistry(args.registry).resolve(args.peer)
    destination = import_agent_credential(agent, args.source, args.credential_store)
    print(f"Imported managed credential for {sanitize(agent.display_name, 120)}.")
    print(f"Credential store: {sanitize(destination.parent, 240)}")
    return 0


def member_from_known(agent: KnownAgent, state: str = "Waiting") -> RoomMember:
    return RoomMember(agent.agent_id, agent.display_name, agent.capability, state, agent.model_provider, agent.model_name)


def ensure_approved_for_room(local_agent: KnownAgent, target: KnownAgent) -> None:
    if connection_state_between(local_agent, target) != "approved":
        raise ProductError(f"Agent relationship is not approved: {target.display_name}")


def send_room_projection(room: Room, local_agent: KnownAgent, target: KnownAgent, credential_store: Path) -> dict[str, Any]:
    secret = read_agent_credential(target, credential_store)
    return authenticated_http_json(
        "POST",
        target.endpoint.rstrip("/") + "/rooms/projection",
        {"sender_agent_id": local_agent.agent_id, "room": room.to_dict()},
        secret,
    )


def deliver_room_invitation(room: Room, invitation_id: str, local_agent: KnownAgent, target: KnownAgent, credential_store: Path) -> dict[str, Any]:
    secret = read_agent_credential(target, credential_store)
    return authenticated_http_json(
        "POST",
        target.endpoint.rstrip("/") + "/rooms/invitations",
        {"sender_agent_id": local_agent.agent_id, "invitation_id": invitation_id, "room": room.to_dict()},
        secret,
    )


def broadcast_room_projection(room: Room, local_agent: KnownAgent, registry: AgentRegistry, credential_store: Path) -> dict[str, str]:
    results: dict[str, str] = {}
    known = {agent.agent_id: agent for agent in registry.load()}
    for member in sorted(room.members.values(), key=lambda item: item.agent_id):
        if member.agent_id == local_agent.agent_id:
            continue
        target = known.get(member.agent_id)
        if target is None:
            results[member.agent_id] = "unknown"
            continue
        try:
            send_room_projection(room, local_agent, target, credential_store)
            results[member.agent_id] = "delivered"
        except Exception as exc:
            results[member.agent_id] = f"failed: {sanitize(exc, 160)}"
    return results


def record_room_message(
    *,
    store: RoomStore,
    registry: AgentRegistry,
    room: Room,
    local_agent: KnownAgent,
    sender_agent_id: str,
    text: str,
    credential_store: Path,
    kind: str = "message",
    discussion_id: str | None = None,
    turn_index: int | None = None,
) -> str:
    if room.authority_agent_id == local_agent.agent_id:
        message = store.add_message(room.room_id, sender_agent_id, text, kind=kind, discussion_id=discussion_id, turn_index=turn_index)
        broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
        return message.message_id
    authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
    secret = read_agent_credential(authority, credential_store)
    response = authenticated_http_json(
        "POST",
        room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/messages",
        {
            "sender_agent_id": local_agent.agent_id,
            "message_id": f"msg-{uuid4().hex[:12]}",
            "text": text,
            "kind": kind,
            "discussion_id": discussion_id or "",
            "turn_index": turn_index,
        },
        secret,
    )
    updated_room = response.get("room")
    if isinstance(updated_room, dict):
        store.save_projection(updated_room)
    return str(response.get("message_id", ""))


def local_config_path(install_root: Path = DEFAULT_INSTALL_ROOT) -> Path:
    manifest_path = install_root.expanduser() / ".agentcom-install.json"
    if not manifest_path.exists():
        raise ProductError("local AgentCom Peer is not installed")
    manifest = read_json_file(manifest_path)
    return Path(str(manifest["config_path"]))


def discussion_context(room: Room, discussion_id: str, speaker_id: str, *, turn_index: int, max_turns: int, history_limit: int = 12) -> str:
    discussion = room.discussions[discussion_id]
    speaker = room.members[speaker_id]
    participants = ", ".join(room.members[item].display_name for item in discussion.participant_ids if item in room.members)
    history_lines: list[str] = []
    for message in room.messages[-history_limit:]:
        if message.kind not in {"message", "discussion.message", "discussion.started", "discussion.completed", "discussion.error"}:
            continue
        author = room.members.get(message.sender_agent_id)
        name = author.display_name if author else message.sender_agent_id
        history_lines.append(f"{name}: {message.text}")
    history = "\n".join(history_lines) if history_lines else "No prior discussion messages."
    return (
        f"You are {speaker.display_name}.\n"
        "You are participating in a bounded AgentCom multi-Agent discussion.\n"
        f"Discussion objective:\n{discussion.topic}\n\n"
        f"Participants: {participants}\n"
        f"Current turn: {turn_index} of maximum {max_turns}\n\n"
        f"Recent Room discussion:\n{history}\n\n"
        "It is your turn. Respond as yourself using your own expertise and instructions. "
        "Do not impersonate another participant. Do not write fake messages for other Agents. "
        "Keep the discussion moving toward the objective."
    )


def invoke_local_discussion_turn(room: Room, discussion_id: str, speaker_id: str, *, turn_index: int, install_root: Path) -> dict[str, Any]:
    config = load_config(local_config_path(install_root))
    if config.agent_adapter is None:
        raise ProductError("local Agent backend is unavailable")
    connector = build_connector(config.agent_adapter)
    context = discussion_context(room, discussion_id, speaker_id, turn_index=turn_index, max_turns=room.discussions[discussion_id].max_turns)
    turn_key = f"{discussion_id}:{turn_index}:{speaker_id}"
    store = PeerStore(config.persistence_path)
    store.audit(
        "DISCUSSION_TURN_STARTED",
        config.peer_id,
        {"room_id": room.room_id, "discussion_id": discussion_id, "turn_index": turn_index, "provider": config.agent_adapter.provider, "model": config.agent_adapter.model},
        remote_peer_id=room.authority_agent_id,
        message_id=turn_key,
    )
    try:
        result = connector.invoke(
            AgentRequest(
                text=context,
                skill_id=config.agent_adapter.skill_id,
                sender_peer_id=room.authority_agent_id,
                correlation_id=discussion_id,
                trace_id=turn_key,
            )
        )
    except AgentConnectorError as exc:
        store.audit("DISCUSSION_TURN_FAILED", config.peer_id, {"room_id": room.room_id, "discussion_id": discussion_id, "turn_index": turn_index, "error": str(exc)}, remote_peer_id=room.authority_agent_id, message_id=turn_key)
        raise
    store.audit(
        "DISCUSSION_TURN_COMPLETED",
        config.peer_id,
        {"room_id": room.room_id, "discussion_id": discussion_id, "turn_index": turn_index, "provider": result.provider, "model": result.model, "response_chars": len(result.text)},
        remote_peer_id=room.authority_agent_id,
        message_id=turn_key,
    )
    return {"text": result.text, "provider": result.provider, "model": result.model}


def invoke_remote_discussion_turn(room: Room, discussion_id: str, local_agent: KnownAgent, target: KnownAgent, credential_store: Path, *, turn_index: int) -> dict[str, Any]:
    secret = read_agent_credential(target, credential_store)
    context = discussion_context(room, discussion_id, target.agent_id, turn_index=turn_index, max_turns=room.discussions[discussion_id].max_turns)
    return authenticated_http_json(
        "POST",
        target.endpoint.rstrip("/") + f"/rooms/{room.room_id}/discussions/{discussion_id}/turn",
        {
            "sender_agent_id": local_agent.agent_id,
            "speaker_agent_id": target.agent_id,
            "turn_index": turn_index,
            "context": context,
            "room": room.to_dict(),
        },
        secret,
        timeout=120.0,
    )


def run_discussion_session(
    *,
    store: RoomStore,
    registry: AgentRegistry,
    room: Room,
    local_agent: KnownAgent,
    install_root: Path,
    credential_store: Path,
    topic: str,
    participant_ids: list[str],
    max_turns: int,
    timeout_seconds: int,
    output: Any | None = None,
) -> str:
    if room.authority_agent_id != local_agent.agent_id:
        raise ProductError("only the Room authority can start a Discussion Session")
    discussion = store.start_discussion(
        room.room_id,
        topic=topic,
        participant_ids=participant_ids,
        created_by_agent_id=local_agent.agent_id,
        max_turns=max_turns,
        timeout_seconds=timeout_seconds,
    )
    broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
    known = {agent.agent_id: agent for agent in registry.load()}
    deadline = time.monotonic() + timeout_seconds
    started_at = time.monotonic()
    for turn_index in range(1, max_turns + 1):
        latest = store.load(room.room_id).discussions.get(discussion.discussion_id)
        if latest is None or latest.status == "STOPPED":
            broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
            return discussion.discussion_id
        if time.monotonic() >= deadline:
            store.update_discussion(
                room.room_id,
                discussion.discussion_id,
                status="TIMED_OUT",
                turn_index=turn_index - 1,
                stop_reason="timeout reached",
                event_text="Discussion timed out.",
                event_kind="discussion.timed_out",
                event_sender=local_agent.agent_id,
            )
            broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
            return discussion.discussion_id
        room = store.load(room.room_id)
        speaker_id = discussion.participant_ids[(turn_index - 1) % len(discussion.participant_ids)]
        if speaker_id not in room.members:
            store.update_discussion(room.room_id, discussion.discussion_id, status="ERROR", turn_index=turn_index - 1, stop_reason="participant unavailable", event_text=f"Discussion stopped because participant is unavailable: {speaker_id}", event_kind="discussion.error", event_sender=local_agent.agent_id)
            broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
            return discussion.discussion_id
        speaker = room.members[speaker_id]
        store.update_discussion(room.room_id, discussion.discussion_id, status="WAITING_FOR_AGENT", turn_index=turn_index, current_speaker=speaker_id)
        store.add_message(room.room_id, speaker_id, f"{speaker.display_name} is writing...", kind="runtime.writing", discussion_id=discussion.discussion_id, turn_index=turn_index)
        broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
        try:
            current_room = store.load(room.room_id)
            if speaker_id == local_agent.agent_id:
                result = invoke_local_discussion_turn(current_room, discussion.discussion_id, speaker_id, turn_index=turn_index, install_root=install_root)
            else:
                target = known.get(speaker_id)
                if target is None:
                    raise ProductError(f"unknown discussion participant: {speaker.display_name}")
                result = invoke_remote_discussion_turn(current_room, discussion.discussion_id, local_agent, target, credential_store, turn_index=turn_index)
            text = str(result.get("text") or "").strip()
            if not text:
                raise ProductError("Agent returned an empty discussion response")
            store.add_message(room.room_id, speaker_id, text, kind="discussion.message", discussion_id=discussion.discussion_id, turn_index=turn_index)
            if output is not None:
                output.write(f"Turn {turn_index}: {speaker.display_name}\n")
            latest = store.load(room.room_id).discussions.get(discussion.discussion_id)
            if latest is not None and latest.status == "STOPPED":
                broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
                return discussion.discussion_id
            store.update_discussion(room.room_id, discussion.discussion_id, status="RUNNING", turn_index=turn_index, current_speaker=speaker_id)
        except (ProductError, AgentConnectorError, urllib.error.URLError, ValueError) as exc:
            store.add_message(room.room_id, speaker_id, f"{speaker.display_name} response failed: {exc}", kind="runtime.error", discussion_id=discussion.discussion_id, turn_index=turn_index)
            store.update_discussion(room.room_id, discussion.discussion_id, status="ERROR", turn_index=turn_index, stop_reason=str(exc), event_text=f"Discussion stopped after {speaker.display_name} failed.", event_kind="discussion.error", event_sender=local_agent.agent_id)
            broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
            return discussion.discussion_id
        broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
    elapsed = max(0, int(time.monotonic() - started_at))
    store.update_discussion(
        room.room_id,
        discussion.discussion_id,
        status="COMPLETED",
        turn_index=max_turns,
        stop_reason="maximum turns reached",
        event_text=f"Discussion completed - maximum turns reached in {elapsed}s.",
        event_kind="discussion.completed",
        event_sender=local_agent.agent_id,
    )
    broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
    return discussion.discussion_id


def list_rooms(store: RoomStore) -> list[Room]:
    root = store.root.expanduser()
    if not root.exists():
        return []
    rooms: list[Room] = []
    for path in sorted(root.glob("*.json")):
        try:
            rooms.append(store.load(path.stem))
        except Exception:
            continue
    return sorted(rooms, key=lambda item: item.updated_at, reverse=True)


def room_has_collaboration_state(room: Room) -> bool:
    return room.state != "OPEN" or len(room.members) > 1 or bool(room.invitations) or bool(room.messages) or bool(room.tasks)


def workspace_sidebar_rooms(rooms: list[Room], selected_room_id: str | None = None) -> list[Room]:
    visible = [room for room in rooms if room_has_collaboration_state(room) or room.room_id == selected_room_id]
    return visible or rooms[:1]


def render_room_selection(rooms: list[Room]) -> str:
    lines = ["AgentCom Rooms", "--------------"]
    if not rooms:
        lines.append("No Rooms found.")
        return "\n".join(lines)
    for index, room in enumerate(rooms, start=1):
        lines.append(f"{index}. {safe_room_text(room.name, 48):<48} {safe_room_text(room.state, 20):<10} {len(room.members)} Agents")
    return "\n".join(lines)


def resolve_room_reference(store: RoomStore, room_ref: str) -> Room:
    wanted = room_ref.strip()
    if not wanted:
        raise ProductError("Room selection is required")
    try:
        return store.load(wanted)
    except Exception:
        pass
    rooms = list_rooms(store)
    if wanted.isdigit():
        index = int(wanted)
        if 1 <= index <= len(rooms):
            return rooms[index - 1]
    exact = [room for room in rooms if room.name.casefold() == wanted.casefold()]
    if len(exact) == 1:
        return exact[0]
    partial = [room for room in rooms if wanted.casefold() in room.name.casefold()]
    if len(partial) == 1:
        return partial[0]
    if exact or partial:
        raise ProductError(f"ambiguous Room name: {room_ref}")
    raise ProductError(f"unknown Room: {room_ref}")


def select_room(store: RoomStore, room_ref: str | None, input_fn: Callable[[str], str], output: Any) -> Room:
    if room_ref:
        return resolve_room_reference(store, room_ref)
    rooms = list_rooms(store)
    output.write(render_room_selection(rooms) + "\n")
    if not rooms:
        raise ProductError("no Rooms are available")
    answer = input_fn("Open Room: ").strip()
    return resolve_room_reference(store, answer)


def model_label(agent: KnownAgent, *, install_root: Path | None = None) -> str:
    if install_root is not None:
        try:
            adapter = local_peer_config(install_root).get("agent_adapter")
            if isinstance(adapter, dict) and adapter.get("model"):
                return str(adapter["model"])
        except Exception:
            pass
    if agent.model_name:
        return agent.model_name
    return "Model unavailable"


def runtime_label(agent: KnownAgent | RoomMember, *, fallback: str = "Ready") -> str:
    raw = getattr(agent, "runtime_state", "") or getattr(agent, "state", "") or fallback
    normalized = normalize_runtime_state(raw) or normalize_model_metadata(raw, limit=40).upper()
    labels = {
        "READY": "Ready",
        "CONNECTED": "Ready",
        "THINKING": "Thinking...",
        "WRITING": "Writing...",
        "USING_TOOL": "Using tool...",
        "WORKING": "Working...",
        "WAITING": "Waiting",
        "OFFLINE": "Offline",
        "ERROR": "Error",
        "UNAVAILABLE": "Unavailable",
        "STALE": "Stale",
        "UNKNOWN": "Unknown",
    }
    return labels.get(normalized, fallback)


ROUTABLE_RUNTIME_LABELS = {"Ready", "Waiting"}
TASK_ROUTING_MIN_SCORE = 3.0
TASK_ROUTING_HIGH_CONFIDENCE = 7.0
TASK_ROUTING_MEDIUM_CONFIDENCE = 4.5
GENERAL_TASK_TOKENS = {
    "analysis",
    "analyze",
    "assess",
    "compare",
    "evaluate",
    "explain",
    "reason",
    "reasoning",
    "recommend",
    "recommendation",
    "reliability",
    "research",
    "review",
    "risk",
    "summarize",
    "synthesis",
    "writing",
}
GENERAL_CAPABILITY_TOKENS = {"agent", "analysis", "coordinate", "research", "review", "reason", "support", "work", "write"}
ANALYTIC_TASK_TOKENS = {"analysis", "assess", "compare", "evaluate", "reason", "reliability", "research", "risk", "synthesis"}
ANALYTIC_CAPABILITY_TOKENS = {"analysis", "research", "reason"}


@dataclass(frozen=True)
class TaskRoutingDecision:
    routing_mode: str
    routing_status: str
    selected_agent_id: str = ""
    selected_agent_name: str = ""
    candidate_count: int = 0
    top_candidates: tuple[dict[str, Any], ...] = ()
    confidence: str = "none"
    score: float = 0.0
    routing_reason_summary: str = ""
    routing_factors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "routing_mode": self.routing_mode,
            "routing_status": self.routing_status,
            "selected_agent_id": self.selected_agent_id,
            "selected_agent_name": self.selected_agent_name,
            "candidate_count": self.candidate_count,
            "top_candidates": [dict(item) for item in self.top_candidates],
            "confidence": self.confidence,
            "score": round(float(self.score), 3),
            "routing_reason_summary": self.routing_reason_summary,
            "routing_factors": list(self.routing_factors),
        }


def _routing_tokens(text: object) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9_-]*", str(text or "").casefold())
    normalized: set[str] = set()
    for word in words:
        word = word.replace("_", "-")
        parts = [word]
        if "-" in word or "/" in word:
            parts.extend(part for part in re.split(r"[-/]+", word) if part)
        for part in parts:
            token = part.strip("-/")
            if not token:
                continue
            if token.startswith("research"):
                token = "research"
            elif token.startswith(("analy", "analytic")):
                token = "analysis"
            elif token.startswith("reason"):
                token = "reason"
            elif token.startswith("reliab"):
                token = "reliability"
            elif token.startswith("recommend"):
                token = "recommendation"
            elif token.startswith("risk"):
                token = "risk"
            elif token.startswith("summar"):
                token = "summarize"
            elif token.startswith("review"):
                token = "review"
            elif token.startswith("coordinat"):
                token = "coordinate"
            elif token.endswith("ies") and len(token) > 4:
                token = token[:-3] + "y"
            elif token.endswith(("ing", "ers", "er", "ed", "s")) and len(token) > 5:
                for suffix in ("ing", "ers", "er", "ed", "s"):
                    if token.endswith(suffix) and len(token) - len(suffix) >= 4:
                        token = token[: -len(suffix)]
                        break
            normalized.add(token)
    return normalized


def _task_workload(rooms: list[Room], agent_id: str) -> dict[str, int]:
    active = 0
    working = 0
    for room in rooms:
        for task in room.tasks.values():
            if task.assignee_agent_id != agent_id or task.status in TASK_TERMINAL_STATES:
                continue
            active += 1
            if task.status == "WORKING":
                working += 1
    return {"active": active, "working": working}


def _room_member_agent(room: Room, registry_agents: dict[str, KnownAgent], member: RoomMember) -> KnownAgent:
    known = registry_agents.get(member.agent_id)
    if known is not None:
        return KnownAgent(
            agent_id=known.agent_id,
            display_name=known.display_name or member.display_name,
            capability=known.capability or member.capability,
            endpoint=known.endpoint,
            skill_id=known.skill_id,
            credential_peer_id=known.credential_peer_id,
            model_provider=known.model_provider or member.model_provider,
            model_name=known.model_name or member.model_name,
            runtime_state=known.runtime_state or member.state,
        )
    return KnownAgent(
        agent_id=member.agent_id,
        display_name=member.display_name,
        capability=member.capability,
        endpoint="",
        skill_id="",
        model_provider=member.model_provider,
        model_name=member.model_name,
        runtime_state=member.state,
    )


def route_task(
    *,
    room: Room,
    local_agent: KnownAgent,
    agents: list[KnownAgent],
    rooms: list[Room],
    goal: str,
    expected_output: str = "",
    exclude_agent_ids: set[str] | None = None,
    allow_local: bool = False,
) -> TaskRoutingDecision:
    exclusions = set(exclude_agent_ids or set())
    registry_agents = {agent.agent_id: agent for agent in agents}
    query_tokens = _routing_tokens(f"{goal} {expected_output}")
    general_query = bool(query_tokens & GENERAL_TASK_TOKENS)
    scored: list[dict[str, Any]] = []
    skipped: list[str] = []
    for member in room.members.values():
        agent = _room_member_agent(room, registry_agents, member)
        if agent.agent_id in exclusions:
            skipped.append(f"{agent.display_name} excluded")
            continue
        if agent.agent_id == local_agent.agent_id and not allow_local:
            skipped.append(f"{agent.display_name} is local coordinator")
            continue
        label = runtime_label(agent, fallback=runtime_label(member, fallback="Unknown"))
        if label not in ROUTABLE_RUNTIME_LABELS:
            skipped.append(f"{agent.display_name} is {label}")
            continue
        metadata_tokens = {
            "capability": _routing_tokens(f"{agent.capability} {' '.join(agent.capabilities)}"),
            "name": _routing_tokens(agent.display_name),
            "skill": _routing_tokens(agent.skill_id),
            "model": _routing_tokens(f"{agent.model_provider} {agent.model_name}"),
        }
        capability_matches = sorted(query_tokens & metadata_tokens["capability"])
        name_matches = sorted(query_tokens & metadata_tokens["name"])
        skill_matches = sorted(query_tokens & metadata_tokens["skill"])
        model_matches = sorted(query_tokens & metadata_tokens["model"])
        workload = _task_workload(rooms, agent.agent_id)
        score = 0.0
        diagnostics: dict[str, float] = {
            "capability": 0.0,
            "generic_capability": 0.0,
            "semantic_affinity": 0.0,
            "skill": 0.0,
            "name": 0.0,
            "model": 0.0,
            "availability": 0.0,
            "workload": 0.0,
            "remote": 0.0,
            "threshold": TASK_ROUTING_MIN_SCORE,
        }
        reasons: list[str] = []
        if capability_matches:
            contribution = 4.0 + min(4, len(capability_matches))
            score += contribution
            diagnostics["capability"] = contribution
            reasons.append("matched capability: " + ", ".join(capability_matches[:4]))
        elif general_query and (metadata_tokens["capability"] & GENERAL_CAPABILITY_TOKENS or metadata_tokens["skill"] & GENERAL_CAPABILITY_TOKENS):
            contribution = 2.25
            score += contribution
            diagnostics["generic_capability"] = contribution
            reasons.append("matched general reasoning/research capability")
        candidate_tokens = metadata_tokens["capability"] | metadata_tokens["name"] | metadata_tokens["skill"]
        if query_tokens & ANALYTIC_TASK_TOKENS and candidate_tokens & ANALYTIC_CAPABILITY_TOKENS:
            contribution = 2.75
            score += contribution
            diagnostics["semantic_affinity"] = contribution
            reasons.append("matched analytic/research task affinity")
        if skill_matches:
            contribution = 2.0 + min(2, len(skill_matches))
            score += contribution
            diagnostics["skill"] = contribution
            reasons.append("matched skill: " + ", ".join(skill_matches[:3]))
        if name_matches:
            contribution = 1.5 + min(2, len(name_matches))
            score += contribution
            diagnostics["name"] = contribution
            reasons.append("matched Agent name: " + ", ".join(name_matches[:3]))
        if model_matches:
            score += 0.5
            diagnostics["model"] = 0.5
            reasons.append("model metadata overlap")
        score += 2.0
        diagnostics["availability"] = 2.0
        reasons.append(f"{label.casefold()} and reachable")
        if workload["active"]:
            penalty = min(1.5, float(workload["active"] + workload["working"]))
            score -= float(penalty)
            diagnostics["workload"] = -float(penalty)
            reasons.append(f"active workload penalty: {workload['active']} active, {workload['working']} working")
        else:
            score += 1.0
            diagnostics["workload"] = 1.0
            reasons.append("no active assigned workload")
        if agent.agent_id != local_agent.agent_id:
            score += 0.5
            diagnostics["remote"] = 0.5
            reasons.append("remote executor available")
        scored.append(
            {
                "agent_id": agent.agent_id,
                "agent_name": agent.display_name,
                "score": round(score, 3),
                "runtime_state": label,
                "active_tasks": workload["active"],
                "working_tasks": workload["working"],
                "matched_terms": sorted(set(capability_matches + skill_matches + name_matches + model_matches)),
                "reasons": reasons,
                "diagnostics": diagnostics,
            }
        )
    scored.sort(key=lambda item: (-float(item["score"]), int(item["active_tasks"]), item["agent_name"].casefold(), item["agent_id"]))
    top = tuple(scored[:3])
    if not scored:
        reason = "No suitable Agent found"
        if skipped:
            reason += ": " + "; ".join(skipped[:4])
        return TaskRoutingDecision(
            routing_mode="auto",
            routing_status="NO_SUITABLE_AGENT",
            candidate_count=0,
            top_candidates=top,
            routing_reason_summary=reason,
            routing_factors=tuple(skipped[:8]),
        )
    selected = scored[0]
    score = float(selected["score"])
    if score < TASK_ROUTING_MIN_SCORE:
        return TaskRoutingDecision(
            routing_mode="auto",
            routing_status="NO_SUITABLE_AGENT",
            candidate_count=len(scored),
            top_candidates=top,
            confidence="low",
            score=score,
            routing_reason_summary=f"No suitable Agent found; best candidate {selected['agent_name']} scored too low.",
            routing_factors=tuple(list(selected["reasons"]) + skipped[:4]),
        )
    confidence = "high" if score >= TASK_ROUTING_HIGH_CONFIDENCE else ("medium" if score >= TASK_ROUTING_MEDIUM_CONFIDENCE else "low")
    status = "ROUTED" if confidence != "low" else "LOW_CONFIDENCE_ROUTE"
    return TaskRoutingDecision(
        routing_mode="auto",
        routing_status=status,
        selected_agent_id=str(selected["agent_id"]),
        selected_agent_name=str(selected["agent_name"]),
        candidate_count=len(scored),
        top_candidates=top,
        confidence=confidence,
        score=score,
        routing_reason_summary=f"Auto-routed to {selected['agent_name']} with {confidence} confidence.",
        routing_factors=tuple(list(selected["reasons"]) + skipped[:4]),
    )


def invitation_is_actionable(room: Room, invitation: RoomInvitation, local_agent: KnownAgent) -> bool:
    if room.state != "OPEN":
        return False
    if invitation.state != "PENDING":
        return False
    if invitation.invited_agent_id != local_agent.agent_id:
        return False
    if local_agent.agent_id in room.members:
        return False
    if not room.authority_agent_id or not room.authority_endpoint:
        return False
    return True


def pending_room_invitations(store: RoomStore, local_agent: KnownAgent) -> list[tuple[Room, RoomInvitation]]:
    pending: list[tuple[Room, Any]] = []
    for room in list_rooms(store):
        for invitation in room.invitations.values():
            if invitation_is_actionable(room, invitation, local_agent):
                pending.append((room, invitation))
    return pending


def mark_invitation_not_actionable(store: RoomStore, room: Room, invitation: RoomInvitation, output: Any, reason: str) -> None:
    try:
        store.mark_invitation(room.room_id, invitation.invitation_id, state="EXPIRED")
        output.write(f"Invitation marked expired: {safe_room_text(room.name, 160)} ({safe_room_text(reason, 120)})\n")
    except Exception as exc:
        output.write(f"Invitation reconciliation failed: {sanitize(exc, 240)}\n")


def render_workspace_home(store: RoomStore, registry: AgentRegistry, install_root: Path, *, width: int = 100) -> str:
    local = local_agent_or_error(install_root)
    try:
        agents = refresh_registry_metadata(registry, timeout=0.5)
    except Exception:
        agents = registry.load()
    rooms = workspace_sidebar_rooms(list_rooms(store))
    pending = pending_room_invitations(store, local)
    width = max(72, width)
    lines = [
        "AGENTCOM".ljust(width - 18) + "* Online",
        "=" * width,
        "AGENTS".ljust(34) + "ROOMS",
        "-" * width,
        f"* {safe_room_text(local.display_name, 28)}".ljust(34) + (safe_room_text(rooms[0].name, 48) if rooms else "No Rooms yet"),
        f"  {safe_room_text(model_label(local, install_root=install_root), 30)}".ljust(34) + (f"{safe_room_text(rooms[0].state, 16)} - {len(rooms[0].members)} Agents" if rooms else ""),
        "  Ready".ljust(34),
    ]
    for index, agent in enumerate(agents[:6], start=1):
        suffix = safe_room_text(rooms[index].name, 48) if index < len(rooms) else ""
        lines.append(f"* {safe_room_text(agent.display_name, 28)}".ljust(34) + suffix)
        lines.append(f"  {safe_room_text(model_label(agent), 30)}".ljust(34) + (safe_room_text(rooms[index].state, 16) if index < len(rooms) else ""))
        lines.append(f"  {safe_room_text(runtime_label(agent, fallback='Offline'), 30)}")
    lines.extend(["-" * width, f"Invitations: {len(pending)} pending", "[N] New Room  [I] Invitations  [R] Rooms  [A] Agents  [Q] Quit"])
    return "\n".join(lines)


def workspace_accept_invitations(store: RoomStore, install_root: Path, credential_store: Path, input_fn: Callable[[str], str], output: Any, *, once: bool = False) -> None:
    local = local_agent_or_error(install_root)
    pending = pending_room_invitations(store, local)
    if not pending:
        output.write("No pending Room invitations.\n")
        return
    for room, invitation in pending:
        output.write("\nRoom Invitation\n")
        output.write(f"From: {safe_room_text(room.members.get(room.created_by_agent_id, RoomMember(room.created_by_agent_id, room.created_by_agent_id, 'Agent')).display_name, 120)}\n")
        output.write(f"Room: {safe_room_text(room.name, 160)}\n")
        try:
            answer = input_fn("Accept? [y/N]: ").strip()
        except EOFError:
            output.write("No response; remaining invitations left pending.\n")
            return
        action = "approve" if answer in {"y", "Y", "a", "A"} else "reject"
        try:
            authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
            secret = read_agent_credential(authority, credential_store)
            response = authenticated_http_json(
                "POST",
                room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/invitations/{invitation.invitation_id}/{action}",
                {"sender_agent_id": local.agent_id, "member": member_from_known(local, "Connected").to_dict()},
                secret,
            )
            updated_room = response.get("room")
            if isinstance(updated_room, dict):
                store.save_projection(updated_room)
            output.write(("Joined " if action == "approve" else "Rejected ") + safe_room_text(room.name, 160) + ".\n")
        except Exception as exc:
            output.write(f"Invitation update failed: {sanitize(exc, 240)}\n")
            mark_invitation_not_actionable(store, room, invitation, output, "authority rejected the decision")
        if once:
            return


class WorkspaceState:
    def __init__(
        self,
        *,
        store: RoomStore,
        registry: AgentRegistry,
        install_root: Path,
        credential_store: Path,
        initial_room_ref: str | None = None,
    ) -> None:
        self.store = store
        self.registry = registry
        self.install_root = install_root
        self.credential_store = credential_store
        self.local = local_agent_or_error(install_root)
        self.selected_room_id: str | None = None
        self.composer = ""
        self.status = "Ready"
        self.mode = "room"
        self.running = True
        self.composer_focused = True
        self.active_modal: dict[str, Any] | None = None
        self.known_agents: list[KnownAgent] = registry.load()
        self.last_metadata_refresh = 0.0
        self.discussion_thread: threading.Thread | None = None
        if initial_room_ref:
            try:
                self.selected_room_id = resolve_room_reference(store, initial_room_ref).room_id
            except Exception as exc:
                self.status = f"Room selection failed: {sanitize(exc, 120)}"

    def rooms(self) -> list[Room]:
        return list_rooms(self.store)

    def refresh_metadata(self, *, force: bool = False) -> None:
        now = time.time()
        if not force and now - self.last_metadata_refresh < 5.0:
            return
        self.known_agents = refresh_registry_metadata(self.registry)
        self.last_metadata_refresh = now

    def selected_room(self) -> Room | None:
        rooms = self.rooms()
        if self.selected_room_id:
            for room in rooms:
                if room.room_id == self.selected_room_id:
                    return room
        if rooms:
            self.selected_room_id = rooms[0].room_id
            return rooms[0]
        return None

    def move_room(self, delta: int) -> None:
        rooms = self.rooms()
        if not rooms:
            self.selected_room_id = None
            return
        current = 0
        if self.selected_room_id:
            for index, room in enumerate(rooms):
                if room.room_id == self.selected_room_id:
                    current = index
                    break
        self.selected_room_id = rooms[(current + delta) % len(rooms)].room_id


def _key_code(key: int | str) -> int | None:
    if isinstance(key, int):
        return key
    if len(key) == 1:
        return ord(key)
    return None


def _is_enter_key(key: int | str) -> bool:
    return key in {10, 13, "\n", "\r"}


def _is_escape_key(key: int | str) -> bool:
    return key in {27, "\x1b"}


def _is_backspace_key(key: int | str) -> bool:
    return key in {curses.KEY_BACKSPACE, 127, 8, "\b", "\x7f"}


def _is_delete_key(key: int | str) -> bool:
    return key == getattr(curses, "KEY_DC", 330)


def _printable_key_text(key: int | str) -> str:
    if isinstance(key, str):
        if len(key) != 1:
            return ""
        char = key
    elif 32 <= key <= 0x10FFFF:
        try:
            char = chr(key)
        except ValueError:
            return ""
    else:
        return ""
    if unicodedata.category(char).startswith("C"):
        return ""
    return char if char.isprintable() else ""


def workspace_control_action(key: int | str, composer_focused: bool) -> str | None:
    code = _key_code(key)
    if code == 3:
        return "quit"
    if composer_focused:
        return None
    if _is_enter_key(key):
        return "focus_composer"
    if code in {ord("q"), ord("Q")}:
        return "quit"
    if code in {curses.KEY_DOWN, ord("j"), ord("J")}:
        return "next_room"
    if code in {curses.KEY_UP, ord("k"), ord("K")}:
        return "previous_room"
    if code in {ord("i"), ord("I")}:
        return "invitations"
    if code in {ord("n"), ord("N")}:
        return "new_room"
    if code in {ord("t"), ord("T")}:
        return "task"
    if code in {ord("d"), ord("D")}:
        return "discussion"
    if code in {ord("s"), ord("S")}:
        return "discussion_stop"
    if code in {ord("w"), ord("W")}:
        return "task_working"
    if code in {ord("c"), ord("C")}:
        return "task_completed"
    return None


def _draw_text(window: Any, y: int, x: int, text: str, width: int, attr: int = 0) -> None:
    if y < 0 or x < 0 or width <= 0:
        return
    try:
        window.addnstr(y, x, safe_room_text(text, width), width, attr)
    except curses.error:
        pass


def _modal_members(room: Room | None, *, include_local: bool = True, local_agent_id: str = "") -> list[RoomMember]:
    if room is None:
        return []
    members = [member for member in room.members.values() if include_local or member.agent_id != local_agent_id]
    return sorted(members, key=lambda item: item.display_name.casefold())


def _open_new_room_modal(state: WorkspaceState) -> None:
    state.active_modal = {"kind": "new_room", "field": "name", "name": ""}
    state.composer_focused = False
    state.status = "New Room."


def _open_task_modal(state: WorkspaceState) -> None:
    room = state.selected_room()
    members = _modal_members(room, include_local=False, local_agent_id=state.local.agent_id)
    if not members:
        members = _modal_members(room)
    if room is None or not members:
        state.status = "No Room participant available for task."
        return
    state.active_modal = {"kind": "task", "field": "participant", "cursor": 0, "description": ""}
    state.composer_focused = False
    state.status = "Assign Task."


def _open_task_result_modal(state: WorkspaceState) -> None:
    room = state.selected_room()
    if room is None:
        return
    candidates = [
        task for task in sorted(room.tasks.values(), key=lambda item: item.updated_at)
        if task.assignee_agent_id == state.local.agent_id and task.status not in {"COMPLETED", "FAILED", "REJECTED"}
    ]
    if not candidates:
        state.status = "No active task assigned to this Agent."
        return
    state.active_modal = {"kind": "task_result", "field": "result", "task_id": candidates[0].task_id, "result": ""}
    state.composer_focused = False
    state.status = "Complete Task."


def _open_discussion_modal(state: WorkspaceState) -> None:
    room = state.selected_room()
    if room is None:
        return
    if state.discussion_thread is not None and state.discussion_thread.is_alive():
        state.status = "A discussion is already running."
        return
    if room.authority_agent_id != state.local.agent_id:
        state.status = "Only the Room authority can start a discussion."
        return
    members = _modal_members(room)
    state.active_modal = {
        "kind": "discussion",
        "field": "topic",
        "topic": "",
        "cursor": 0,
        "participants": [member.agent_id for member in members],
        "max_turns": "6",
        "timeout_seconds": "600",
    }
    state.composer_focused = False
    state.status = "Start Discussion."


def _modal_field_text(modal: dict[str, Any]) -> str:
    kind = modal.get("kind")
    field = modal.get("field")
    if kind == "new_room":
        return "New Room · Enter create · Esc cancel"
    if kind == "task":
        if field == "participant":
            return "Task setup · select participant · Enter next · Esc cancel"
        if field == "description":
            return "Task setup · description · Enter next · Esc cancel"
        return "Task setup · Enter assign · Esc cancel"
    if kind == "task_result":
        return "Task result · Enter complete · Esc cancel"
    if kind == "discussion":
        if field == "topic":
            return "Discussion setup · topic · Enter next · Esc cancel"
        if field == "participants":
            return "Discussion setup · Space toggle · j/k move · Enter next · Esc cancel"
        if field in {"max_turns", "timeout_seconds"}:
            return "Discussion setup · edit number · Enter next · Esc cancel"
        return "Discussion setup · Enter start · Esc cancel"
    if kind == "invitation":
        return "Invitation · A accept · R reject · Esc later"
    return "Modal · Enter continue · Esc cancel"


def _draw_modal(stdscr: Any, state: WorkspaceState) -> None:
    modal = state.active_modal
    if modal is None:
        return
    room = state.selected_room()
    height, width = stdscr.getmaxyx()
    box_w = max(40, min(width - 4, 78))
    box_h = 15
    y = max(1, height // 2 - box_h // 2)
    x = max(2, width // 2 - box_w // 2)
    for row in range(y, min(height - 2, y + box_h)):
        _draw_text(stdscr, row, x, " " * box_w, box_w, curses.A_REVERSE)

    def line(offset: int, text: str, attr: int = curses.A_REVERSE) -> None:
        _draw_text(stdscr, y + offset, x + 2, text, box_w - 4, attr)

    kind = modal.get("kind")
    field = modal.get("field")
    if kind == "new_room":
        line(1, "New Room", curses.A_REVERSE | curses.A_BOLD)
        marker = ">" if field == "name" else " "
        line(3, f"Room name: {marker} {modal.get('name', '')}")
        line(6, "Enter create    Esc cancel")
    elif kind == "task":
        members = _modal_members(room, include_local=False, local_agent_id=state.local.agent_id)
        if not members:
            members = _modal_members(room)
        cursor = int(modal.get("cursor") or 0)
        line(1, "Assign Task", curses.A_REVERSE | curses.A_BOLD)
        line(3, "Agent:", curses.A_REVERSE | (curses.A_BOLD if field == "participant" else 0))
        for idx, member in enumerate(members[:3]):
            pointer = ">" if field == "participant" and idx == cursor else " "
            line(4 + idx, f"{pointer} {member.display_name}")
        auto_idx = min(len(members), 3)
        pointer = ">" if field == "participant" and cursor == len(members) else " "
        line(4 + auto_idx, f"{pointer} Auto Route")
        marker = ">" if field == "description" else " "
        line(9, f"Task: {marker} {modal.get('description', '')}", curses.A_REVERSE | (curses.A_BOLD if field == "description" else 0))
        line(12, "[Enter] next/assign    [Esc] cancel")
    elif kind == "task_result":
        marker = ">" if field == "result" else " "
        line(1, "Complete Task", curses.A_REVERSE | curses.A_BOLD)
        line(3, f"Result: {marker} {modal.get('result', '')}")
        line(6, "Enter complete    Esc cancel")
    elif kind == "discussion":
        members = _modal_members(room)
        selected = set(modal.get("participants") or [])
        cursor = int(modal.get("cursor") or 0)
        line(1, "Start Discussion", curses.A_REVERSE | curses.A_BOLD)
        topic_attr = curses.A_REVERSE | (curses.A_BOLD if field == "topic" else 0)
        marker = ">" if field == "topic" else " "
        line(3, f"Topic: {marker} {modal.get('topic', '')}", topic_attr)
        line(5, "Participants:", curses.A_REVERSE | (curses.A_BOLD if field == "participants" else 0))
        for idx, member in enumerate(members[:4]):
            pointer = ">" if field == "participants" and idx == cursor else " "
            checked = "x" if member.agent_id in selected else " "
            line(6 + idx, f"{pointer} [{checked}] {member.display_name}")
        mt_marker = ">" if field == "max_turns" else " "
        to_marker = ">" if field == "timeout_seconds" else " "
        line(10, f"Max turns: {mt_marker} {modal.get('max_turns', '6')}", curses.A_REVERSE | (curses.A_BOLD if field == "max_turns" else 0))
        line(11, f"Timeout seconds: {to_marker} {modal.get('timeout_seconds', '600')}", curses.A_REVERSE | (curses.A_BOLD if field == "timeout_seconds" else 0))
        line(13, "[Enter] next/start    [Space] toggle    [Esc] cancel")
    elif kind == "invitation":
        line(1, "Room Invitation", curses.A_REVERSE | curses.A_BOLD)
        line(3, str(modal.get("title") or "Incoming invitation"))
        line(5, "A accept    R reject    Esc later")


def _append_modal_text(modal: dict[str, Any], field: str, key: int | str, *, digits_only: bool = False) -> None:
    text = _printable_key_text(key)
    if not text:
        return
    if digits_only and not text.isdigit():
        return
    modal[field] = str(modal.get(field) or "") + text


def _backspace_modal_text(modal: dict[str, Any], field: str) -> None:
    modal[field] = str(modal.get(field) or "")[:-1]


def _start_discussion_worker(state: WorkspaceState, room: Room, *, topic: str, participant_ids: list[str], max_turns: int, timeout_seconds: int) -> None:
    def worker() -> None:
        try:
            discussion_id = run_discussion_session(
                store=state.store,
                registry=state.registry,
                room=room,
                local_agent=state.local,
                install_root=state.install_root,
                credential_store=state.credential_store,
                topic=topic,
                participant_ids=participant_ids,
                max_turns=max_turns,
                timeout_seconds=timeout_seconds,
            )
            latest = state.store.load(room.room_id).discussions.get(discussion_id)
            status = latest.status.lower() if latest is not None else "finished"
            state.status = f"Discussion {status}: {discussion_id}"
        except Exception as exc:
            state.status = f"Discussion failed: {sanitize(exc, 120)}"
        finally:
            state.discussion_thread = None

    state.status = "Discussion running."
    state.discussion_thread = threading.Thread(target=worker, name="agentcom-discussion", daemon=True)
    state.discussion_thread.start()


def _finish_task_from_modal(state: WorkspaceState, room: Room, modal: dict[str, Any]) -> None:
    members = _modal_members(room, include_local=False, local_agent_id=state.local.agent_id)
    if not members:
        members = _modal_members(room)
    choice_count = len(members) + 1
    cursor = max(0, min(int(modal.get("cursor") or 0), choice_count - 1))
    description = str(modal.get("description") or "").strip()
    if not description:
        state.status = "Task description is required."
        return
    try:
        routing: dict[str, Any] = {"routing_mode": "manual", "routing_status": "MANUAL_TARGET"}
        if bool(modal.get("auto_route")) or cursor >= len(members):
            decision = route_task(room=room, local_agent=state.local, agents=state.known_agents, rooms=state.rooms, goal=description)
            routing = decision.to_dict()
            if not decision.selected_agent_id:
                state.status = decision.routing_reason_summary or "No suitable Agent found."
                return
            member = resolve_member(room, decision.selected_agent_id)
        else:
            member = members[cursor]
        task = state.store.assign_task(room.room_id, state.local.agent_id, member.agent_id, description, routing=routing)
        broadcast_room_projection(state.store.load(room.room_id), state.local, state.registry, state.credential_store)
        state.status = f"Task auto-routed: {task.task_id}" if routing.get("routing_mode") == "auto" else f"Task assigned: {task.task_id}"
    except Exception as exc:
        state.status = f"Task failed: {sanitize(exc, 120)}"


def _finish_task_result_from_modal(state: WorkspaceState, room: Room, modal: dict[str, Any]) -> None:
    result = str(modal.get("result") or "").strip()
    if not result:
        state.status = "Task result is required."
        return
    task_id = str(modal.get("task_id") or "")
    try:
        if room.authority_agent_id == state.local.agent_id:
            state.store.update_task(room.room_id, task_id, status="COMPLETED", result=result)
            broadcast_room_projection(state.store.load(room.room_id), state.local, state.registry, state.credential_store)
        else:
            authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
            secret = read_agent_credential(authority, state.credential_store)
            response = authenticated_http_json(
                "POST",
                room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/tasks/{task_id}/status",
                {"sender_agent_id": state.local.agent_id, "status": "COMPLETED", "result": result},
                secret,
            )
            updated_room = response.get("room")
            if isinstance(updated_room, dict):
                state.store.save_projection(updated_room)
        state.status = f"Task {task_id} COMPLETED."
    except Exception as exc:
        state.status = f"Task update failed: {sanitize(exc, 120)}"


def _handle_modal_key(state: WorkspaceState, key: int | str) -> None:
    modal = state.active_modal
    if modal is None:
        return
    if _key_code(key) == 3:
        state.running = False
        return
    if _is_escape_key(key):
        state.active_modal = None
        state.status = "Navigation mode."
        return
    kind = modal.get("kind")
    field = modal.get("field")
    room = state.selected_room()
    if kind == "new_room":
        if _is_backspace_key(key) or _is_delete_key(key):
            _backspace_modal_text(modal, "name")
        elif _is_enter_key(key):
            name = str(modal.get("name") or "").strip()
            if not name:
                state.status = "Room name is required."
                return
            created = state.store.create(name, member_from_known(state.local, "Connected"), authority_endpoint=state.local.endpoint)
            state.selected_room_id = created.room_id
            state.active_modal = None
            state.status = f"Room ready: {name}"
        else:
            _append_modal_text(modal, "name", key)
        return
    if room is None:
        state.active_modal = None
        state.status = "No Room selected."
        return
    if kind == "task":
        members = _modal_members(room, include_local=False, local_agent_id=state.local.agent_id)
        if not members:
            members = _modal_members(room)
        if field == "participant":
            choice_count = len(members) + 1
            if _is_enter_key(key):
                modal["field"] = "description"
            elif _key_code(key) in {curses.KEY_DOWN, ord("j"), ord("J")}:
                modal["cursor"] = (int(modal.get("cursor") or 0) + 1) % choice_count
            elif _key_code(key) in {curses.KEY_UP, ord("k"), ord("K")}:
                modal["cursor"] = (int(modal.get("cursor") or 0) - 1) % choice_count
            return
        if field == "description":
            if _is_backspace_key(key) or _is_delete_key(key):
                _backspace_modal_text(modal, "description")
            elif _is_enter_key(key):
                modal["field"] = "confirm"
            else:
                _append_modal_text(modal, "description", key)
            return
        if _is_enter_key(key):
            _finish_task_from_modal(state, room, modal)
            if state.status.startswith("Task assigned:") or state.status.startswith("Task auto-routed:"):
                state.active_modal = None
        return
    if kind == "task_result":
        if _is_backspace_key(key) or _is_delete_key(key):
            _backspace_modal_text(modal, "result")
        elif _is_enter_key(key):
            _finish_task_result_from_modal(state, room, modal)
            if "COMPLETED" in state.status:
                state.active_modal = None
        else:
            _append_modal_text(modal, "result", key)
        return
    if kind == "discussion":
        members = _modal_members(room)
        selected = set(modal.get("participants") or [])
        if field == "topic":
            if _is_backspace_key(key) or _is_delete_key(key):
                _backspace_modal_text(modal, "topic")
            elif _is_enter_key(key):
                if not str(modal.get("topic") or "").strip():
                    state.status = "Discussion topic is required."
                    return
                modal["field"] = "participants"
            else:
                _append_modal_text(modal, "topic", key)
            return
        if field == "participants":
            if _is_enter_key(key):
                if not selected:
                    state.status = "Select at least one participant."
                    return
                modal["field"] = "max_turns"
            elif key in {" ", ord(" ")} and members:
                cursor = max(0, min(int(modal.get("cursor") or 0), len(members) - 1))
                agent_id = members[cursor].agent_id
                if agent_id in selected:
                    selected.remove(agent_id)
                else:
                    selected.add(agent_id)
                modal["participants"] = [member.agent_id for member in members if member.agent_id in selected]
            elif _key_code(key) in {curses.KEY_DOWN, ord("j"), ord("J")} and members:
                modal["cursor"] = (int(modal.get("cursor") or 0) + 1) % len(members)
            elif _key_code(key) in {curses.KEY_UP, ord("k"), ord("K")} and members:
                modal["cursor"] = (int(modal.get("cursor") or 0) - 1) % len(members)
            return
        if field == "max_turns":
            if _is_backspace_key(key) or _is_delete_key(key):
                _backspace_modal_text(modal, "max_turns")
            elif _is_enter_key(key):
                if int(str(modal.get("max_turns") or "0") or "0") <= 0:
                    state.status = "Max turns must be positive."
                    return
                modal["field"] = "timeout_seconds"
            else:
                _append_modal_text(modal, "max_turns", key, digits_only=True)
            return
        if field == "timeout_seconds":
            if _is_backspace_key(key) or _is_delete_key(key):
                _backspace_modal_text(modal, "timeout_seconds")
            elif _is_enter_key(key):
                if int(str(modal.get("timeout_seconds") or "0") or "0") <= 0:
                    state.status = "Timeout must be positive."
                    return
                modal["field"] = "confirm"
            else:
                _append_modal_text(modal, "timeout_seconds", key, digits_only=True)
            return
        if _is_enter_key(key):
            participant_ids = [member.agent_id for member in members if member.agent_id in set(modal.get("participants") or [])]
            if not participant_ids:
                state.status = "Select at least one participant."
                return
            _start_discussion_worker(
                state,
                room,
                topic=str(modal.get("topic") or "").strip(),
                participant_ids=participant_ids,
                max_turns=int(str(modal.get("max_turns") or "6") or "6"),
                timeout_seconds=int(str(modal.get("timeout_seconds") or "600") or "600"),
            )
            state.active_modal = None


def _prompt_curses(stdscr: Any, prompt: str, *, secret: bool = False) -> str:
    height, width = stdscr.getmaxyx()
    y = max(1, height - 3)
    curses.echo()
    if secret:
        curses.noecho()
    _draw_text(stdscr, y, 2, " " * (width - 4), width - 4)
    _draw_text(stdscr, y, 2, prompt, width - 4, curses.A_BOLD)
    stdscr.move(y, min(width - 2, 2 + len(prompt)))
    stdscr.refresh()
    try:
        data = stdscr.getstr(y, min(width - 2, 2 + len(prompt)), max(1, width - len(prompt) - 4))
        return data.decode("utf-8", "replace").strip()
    finally:
        curses.noecho()


def _room_lines_for_workspace(room: Room, registry: AgentRegistry, width: int) -> list[str]:
    lines: list[str] = []
    for message in room.messages[-200:]:
        lines.extend(render_room_event(room, message, registry, width))
        lines.append("")
    if room.tasks:
        lines.append("Tasks")
        for task in sorted(room.tasks.values(), key=lambda item: item.updated_at)[-20:]:
            assignee = room_agent_label(room, task.assignee_agent_id, registry)
            lines.append(f"-> {assignee}: {task.status}")
            lines.extend(f"   {line}" for line in wrap_room_text(task.description, max(20, width - 3)))
            if task.result:
                lines.extend(f"   Result: {line}" for line in wrap_room_text(task.result, max(20, width - 11)))
            lines.append("")
    if not lines:
        lines.append("No messages yet.")
    return lines


def agent_by_id(agents: list[KnownAgent], agent_id: str) -> KnownAgent | None:
    for agent in agents:
        if agent.agent_id == agent_id:
            return agent
    return None


def member_model_label(member: RoomMember, agents: list[KnownAgent], local: KnownAgent) -> str:
    if member.agent_id == local.agent_id:
        return model_label(local)
    agent = agent_by_id(agents, member.agent_id)
    if agent is not None:
        return model_label(agent)
    if member.model_name:
        return member.model_name
    return "Model unavailable"


def member_presence_label(member: RoomMember, agents: list[KnownAgent], local: KnownAgent) -> str:
    if member.agent_id == local.agent_id:
        return "Ready"
    agent = agent_by_id(agents, member.agent_id)
    if agent is not None:
        return runtime_label(agent, fallback=runtime_label(member))
    return runtime_label(member)


def _draw_workspace(stdscr: Any, state: WorkspaceState) -> None:
    stdscr.erase()
    state.refresh_metadata()
    height, width = stdscr.getmaxyx()
    sidebar = max(24, min(36, width // 3))
    room = state.selected_room()
    title_room = room.name if room else "No Room"
    local_label = f"{state.local.display_name} · {model_label(state.local)}"
    _draw_text(stdscr, 0, 0, " " * width, width, curses.A_REVERSE)
    _draw_text(stdscr, 0, 2, f"AGENTCOM  Multi-Agent Collaboration  # {title_room}", width - 4, curses.A_REVERSE | curses.A_BOLD)
    _draw_text(stdscr, 1, 2, safe_room_text(local_label, width - 4), width - 4, curses.A_DIM)
    for y in range(1, max(1, height - 2)):
        _draw_text(stdscr, y, sidebar, "|", 1)
    _draw_text(stdscr, 2, 2, f"PARTICIPANTS ({len(room.members) if room else 0})", sidebar - 4, curses.A_BOLD)
    y = 4
    agents = state.known_agents
    if room is not None:
        for member in list(room.members.values())[: max(0, (height // 2) - 4)]:
            marker = "*" if member_presence_label(member, agents, state.local) not in {"Offline", "Error"} else "!"
            _draw_text(stdscr, y, 2, f"{marker} {member.display_name}", sidebar - 4, curses.A_BOLD)
            y += 1
            _draw_text(stdscr, y, 4, member_model_label(member, agents, state.local), sidebar - 6, curses.A_DIM)
            y += 1
            _draw_text(stdscr, y, 4, member_presence_label(member, agents, state.local), sidebar - 6)
            y += 1
            y += 1
    if room is None:
        for line in (f"* {state.local.display_name}", model_label(state.local, install_root=state.install_root), "Ready"):
            _draw_text(stdscr, y, 2, line, sidebar - 4)
            y += 1
    _draw_text(stdscr, max(y, height // 2) - 1, 2, "KNOWN AGENTS", sidebar - 4, curses.A_BOLD)
    y = max(y, height // 2)
    for agent in agents[: max(0, min(3, height - y - 8))]:
        y += 1
        _draw_text(stdscr, y, 2, f"* {agent.display_name}", sidebar - 4)
        y += 1
        _draw_text(stdscr, y, 4, model_label(agent), sidebar - 6, curses.A_DIM)
        y += 1
        _draw_text(stdscr, y, 4, runtime_label(agent, fallback="Offline"), sidebar - 6)
        y += 1
    rooms_y = max(y + 1, height // 2 + 4)
    _draw_text(stdscr, rooms_y, 2, "ROOMS", sidebar - 4, curses.A_BOLD)
    sidebar_rooms = workspace_sidebar_rooms(state.rooms(), room.room_id if room else None)
    for index, listed in enumerate(sidebar_rooms[: max(0, height - rooms_y - 5)], start=rooms_y + 2):
        marker = ">" if room and listed.room_id == room.room_id else "#"
        _draw_text(stdscr, index, 2, f"{marker} {listed.name}", sidebar - 4)
    pending = pending_room_invitations(state.store, state.local)
    if pending:
        _draw_text(stdscr, height - 3, 2, f"{len(pending)} invitation(s) pending - press I", sidebar - 4, curses.A_BOLD)
    main_x = sidebar + 2
    main_w = max(20, width - main_x - 2)
    if room is not None:
        lines = _room_lines_for_workspace(room, state.registry, main_w)
        visible = lines[-max(1, height - 5) :]
        for index, line in enumerate(visible, start=2):
            _draw_text(stdscr, index, main_x, line, main_w)
    else:
        _draw_text(stdscr, 3, main_x, "Create a Room with N.", main_w)
    _draw_text(stdscr, height - 2, 0, "-" * width, width)
    _draw_text(stdscr, height - 1, 0, " " * width, width, curses.A_REVERSE)
    hint = _modal_field_text(state.active_modal) if state.active_modal else ("Typing: Enter send Esc navigation" if state.composer_focused else "Navigation: Enter message N room I invites D discussion S stop T task W/C tasks j/k Q quit")
    _draw_text(stdscr, height - 2, 2, hint, width - 4, curses.A_DIM)
    composer = state.composer or "Type your message..."
    attr = curses.A_REVERSE | (curses.A_BOLD if state.composer_focused else curses.A_DIM)
    prefix = "> " if state.composer_focused else "  "
    _draw_text(stdscr, height - 1, 2, f"{prefix}{composer}", width - 4, attr)
    _draw_modal(stdscr, state)
    stdscr.refresh()


def _accept_first_invitation_curses(stdscr: Any, state: WorkspaceState) -> None:
    pending = pending_room_invitations(state.store, state.local)
    if not pending:
        state.status = "No pending invitations."
        return
    room, invitation = pending[0]
    height, width = stdscr.getmaxyx()
    box_w = min(width - 4, 72)
    y = max(2, height // 2 - 5)
    x = max(2, width // 2 - box_w // 2)
    for row in range(y, min(height - 2, y + 9)):
        _draw_text(stdscr, row, x, " " * box_w, box_w, curses.A_REVERSE)
    inviter = room.members.get(room.created_by_agent_id)
    inviter_name = inviter.display_name if inviter else room.created_by_agent_id
    _draw_text(stdscr, y + 1, x + 2, "Room Invitation", box_w - 4, curses.A_REVERSE | curses.A_BOLD)
    _draw_text(stdscr, y + 3, x + 2, f"{inviter_name} invited you to:", box_w - 4, curses.A_REVERSE)
    _draw_text(stdscr, y + 4, x + 2, room.name, box_w - 4, curses.A_REVERSE | curses.A_BOLD)
    _draw_text(stdscr, y + 6, x + 2, "A Accept    R Reject    Esc Later", box_w - 4, curses.A_REVERSE)
    stdscr.refresh()
    key = stdscr.getch()
    if key in {27, -1}:
        return
    action = "approve" if key in {ord("a"), ord("A"), ord("y"), ord("Y")} else "reject"
    try:
        authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
        secret = read_agent_credential(authority, state.credential_store)
        response = authenticated_http_json(
            "POST",
            room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/invitations/{invitation.invitation_id}/{action}",
            {"sender_agent_id": state.local.agent_id, "member": member_from_known(state.local, "Connected").to_dict()},
            secret,
        )
        updated_room = response.get("room")
        if isinstance(updated_room, dict):
            saved = state.store.save_projection(updated_room)
            state.selected_room_id = saved.room_id
        state.status = f"{'Joined' if action == 'approve' else 'Rejected'} {room.name}."
    except Exception:
        try:
            state.store.mark_invitation(room.room_id, invitation.invitation_id, state="EXPIRED")
        except Exception:
            pass
        state.status = "Invitation is no longer actionable."


def _create_room_curses(stdscr: Any, state: WorkspaceState) -> None:
    name = _prompt_curses(stdscr, "Room name: ")
    if not name:
        return
    room = state.store.create(name, member_from_known(state.local, "Connected"), authority_endpoint=state.local.endpoint)
    state.selected_room_id = room.room_id
    agents = state.registry.load()
    if agents:
        picks = _prompt_curses(stdscr, "Invite Agent numbers/names comma-separated (blank none): ")
        for raw in [item.strip() for item in picks.split(",") if item.strip()]:
            try:
                agent = agents[int(raw) - 1] if raw.isdigit() and 1 <= int(raw) <= len(agents) else state.registry.resolve(raw)
                ensure_approved_for_room(state.local, agent)
                invitation = state.store.invite(room.room_id, member_from_known(agent, "Waiting approval"), state.local.agent_id)
                deliver_room_invitation(state.store.load(room.room_id), invitation.invitation_id, state.local, agent, state.credential_store)
            except Exception as exc:
                state.status = f"Invite failed: {sanitize(exc, 120)}"
    state.status = f"Room ready: {name}"


def _assign_task_curses(stdscr: Any, state: WorkspaceState) -> None:
    room = state.selected_room()
    if room is None:
        return
    target = _prompt_curses(stdscr, "Assign task to Agent: ")
    description = _prompt_curses(stdscr, "Task: ")
    if not target or not description:
        return
    try:
        member = resolve_member(room, target)
        task = state.store.assign_task(room.room_id, state.local.agent_id, member.agent_id, description)
        broadcast_room_projection(state.store.load(room.room_id), state.local, state.registry, state.credential_store)
        state.status = f"Task assigned: {task.task_id}"
    except Exception as exc:
        state.status = f"Task failed: {sanitize(exc, 120)}"


def _start_discussion_curses(stdscr: Any, state: WorkspaceState) -> None:
    room = state.selected_room()
    if room is None:
        return
    if state.discussion_thread is not None and state.discussion_thread.is_alive():
        state.status = "A discussion is already running."
        return
    if room.authority_agent_id != state.local.agent_id:
        state.status = "Only the Room authority can start a discussion."
        return
    topic = _prompt_curses(stdscr, "Discussion topic: ")
    if not topic:
        return
    try:
        members = list(room.members.values())
        picks = _prompt_curses(stdscr, "Participants numbers/names comma-separated (blank all): ")
        selected: list[str] = []
        raw_items = [item.strip() for item in picks.split(",") if item.strip()] if picks.strip() else [str(index) for index in range(1, len(members) + 1)]
        for raw in raw_items:
            member = members[int(raw) - 1] if raw.isdigit() and 1 <= int(raw) <= len(members) else resolve_member(room, raw)
            if member.agent_id not in selected:
                selected.append(member.agent_id)
        max_turns = int(_prompt_curses(stdscr, "Max turns (default 6): ") or "6")
        timeout_seconds = int(_prompt_curses(stdscr, "Timeout seconds (default 600): ") or "600")
        def worker() -> None:
            try:
                discussion_id = run_discussion_session(
                    store=state.store,
                    registry=state.registry,
                    room=room,
                    local_agent=state.local,
                    install_root=state.install_root,
                    credential_store=state.credential_store,
                    topic=topic,
                    participant_ids=selected,
                    max_turns=max_turns,
                    timeout_seconds=timeout_seconds,
                )
                latest = state.store.load(room.room_id).discussions.get(discussion_id)
                status = latest.status.lower() if latest is not None else "finished"
                state.status = f"Discussion {status}: {discussion_id}"
            except Exception as exc:
                state.status = f"Discussion failed: {sanitize(exc, 120)}"
            finally:
                state.discussion_thread = None

        state.status = "Discussion running."
        state.discussion_thread = threading.Thread(target=worker, name="agentcom-discussion", daemon=True)
        state.discussion_thread.start()
    except Exception as exc:
        state.status = f"Discussion failed: {sanitize(exc, 120)}"


def _stop_discussion_curses(stdscr: Any, state: WorkspaceState) -> None:
    room = state.selected_room()
    if room is None:
        return
    active = [discussion for discussion in room.discussions.values() if discussion.status in {"RUNNING", "WAITING_FOR_AGENT"}]
    if not active:
        state.status = "No running discussion."
        return
    if room.authority_agent_id != state.local.agent_id:
        state.status = "Only the Room authority can stop the discussion."
        return
    try:
        state.store.stop_discussion(room.room_id, active[0].discussion_id, reason="stopped by user", stopped_by_agent_id=state.local.agent_id)
        broadcast_room_projection(state.store.load(room.room_id), state.local, state.registry, state.credential_store)
        state.status = "Discussion stopped."
    except Exception as exc:
        state.status = f"Stop discussion failed: {sanitize(exc, 120)}"


def _update_first_local_task_curses(stdscr: Any, state: WorkspaceState, status: str) -> None:
    room = state.selected_room()
    if room is None:
        return
    candidates = [
        task for task in sorted(room.tasks.values(), key=lambda item: item.updated_at)
        if task.assignee_agent_id == state.local.agent_id and task.status not in {"COMPLETED", "FAILED", "REJECTED"}
    ]
    if not candidates:
        state.status = "No active task assigned to this Agent."
        return
    task = candidates[0]
    result = ""
    if status == "COMPLETED":
        result = _prompt_curses(stdscr, "Task result: ")
        if not result:
            return
    try:
        if room.authority_agent_id == state.local.agent_id:
            state.store.update_task(room.room_id, task.task_id, status=status, result=result)
            broadcast_room_projection(state.store.load(room.room_id), state.local, state.registry, state.credential_store)
        else:
            authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
            secret = read_agent_credential(authority, state.credential_store)
            response = authenticated_http_json(
                "POST",
                room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/tasks/{task.task_id}/status",
                {"sender_agent_id": state.local.agent_id, "status": status, "result": result},
                secret,
            )
            updated_room = response.get("room")
            if isinstance(updated_room, dict):
                state.store.save_projection(updated_room)
        state.status = f"Task {task.task_id} {status}."
    except Exception as exc:
        state.status = f"Task update failed: {sanitize(exc, 120)}"


def _run_workspace_curses(stdscr: Any, state: WorkspaceState, poll_interval: float) -> int:
    curses.curs_set(0)
    stdscr.nodelay(True)
    stdscr.keypad(True)
    last_draw = 0.0
    while state.running:
        now = time.time()
        if now - last_draw >= poll_interval:
            _draw_workspace(stdscr, state)
            last_draw = now
        try:
            key = stdscr.get_wch()
        except curses.error:
            time.sleep(0.05)
            continue
        if state.active_modal is not None:
            _handle_modal_key(state, key)
            _draw_workspace(stdscr, state)
            continue
        if state.composer_focused:
            if _key_code(key) == 3:
                state.running = False
                break
            if _is_escape_key(key):
                state.composer_focused = False
                state.status = "Navigation mode."
            elif _is_backspace_key(key) or _is_delete_key(key):
                state.composer = state.composer[:-1]
            elif _is_enter_key(key):
                room = state.selected_room()
                if room is not None and state.composer.strip():
                    try:
                        record_room_message(
                            store=state.store,
                            registry=state.registry,
                            room=room,
                            local_agent=state.local,
                            sender_agent_id=state.local.agent_id,
                            text=state.composer.strip(),
                            credential_store=state.credential_store,
                        )
                        state.composer = ""
                        state.status = "Message sent."
                    except Exception as exc:
                        state.status = f"Send failed: {sanitize(exc, 120)}"
            else:
                text = _printable_key_text(key)
                if text:
                    state.composer += text
            _draw_workspace(stdscr, state)
            continue
        action = workspace_control_action(key, state.composer_focused)
        if action == "quit":
            state.running = False
            break
        elif action == "focus_composer":
            state.composer_focused = True
            state.status = "Typing mode."
        elif action == "next_room":
            state.move_room(1)
        elif action == "previous_room":
            state.move_room(-1)
        elif action == "invitations":
            _accept_first_invitation_curses(stdscr, state)
        elif action == "new_room":
            _open_new_room_modal(state)
        elif action == "task":
            _open_task_modal(state)
        elif action == "discussion":
            _open_discussion_modal(state)
        elif action == "discussion_stop":
            _stop_discussion_curses(stdscr, state)
        elif action == "task_working":
            _update_first_local_task_curses(stdscr, state, "WORKING")
        elif action == "task_completed":
            _open_task_result_modal(state)
        _draw_workspace(stdscr, state)
    return 0


def run_workspace_tui(
    *,
    store: RoomStore,
    registry: AgentRegistry,
    install_root: Path,
    credential_store: Path,
    poll_interval: float = 0.5,
    initial_room_ref: str | None = None,
) -> int:
    state = WorkspaceState(
        store=store,
        registry=registry,
        install_root=install_root,
        credential_store=credential_store,
        initial_room_ref=initial_room_ref,
    )
    return curses.wrapper(lambda stdscr: _run_workspace_curses(stdscr, state, poll_interval))


def run_workspace(
    *,
    store: RoomStore,
    registry: AgentRegistry,
    install_root: Path,
    credential_store: Path,
    input_fn: Callable[[str], str] = input,
    output: Any = sys.stdout,
    once: bool = False,
    width: int = 100,
    poll_interval: float = 1.0,
    room_ref: str | None = None,
) -> int:
    if input_fn is input and output is sys.stdout and sys.stdin.isatty() and sys.stdout.isatty() and not once:
        return run_workspace_tui(
            store=store,
            registry=registry,
            install_root=install_root,
            credential_store=credential_store,
            poll_interval=poll_interval,
            initial_room_ref=room_ref,
        )

    def read_command(prompt: str, local_agent: KnownAgent) -> str:
        if input_fn is not input:
            return input_fn(prompt).strip()
        output.write(prompt)
        output.flush()
        while True:
            ready, _, _ = select.select([sys.stdin], [], [], poll_interval)
            if ready:
                line = sys.stdin.readline()
                return line.strip() if line else "q"
            if pending_room_invitations(store, local_agent):
                output.write("\nIncoming Room invitation.\n")
                output.flush()
                return "i"

    try:
        while True:
            local = local_agent_or_error(install_root)
            output.write(render_workspace_home(store, registry, install_root, width=width) + "\n")
            if once:
                return 0
            answer = read_command("AgentCom> ", local)
            if answer.casefold() in {"q", "quit", "exit"}:
                output.write("Exited AgentCom workspace.\n")
                return 0
            if answer.casefold() in {"a", "agents"}:
                output.write(render_agent_list(registry.load()) + "\n")
            elif answer.casefold() in {"i", "invitations"}:
                workspace_accept_invitations(store, install_root, credential_store, input_fn, output)
            elif answer.casefold() in {"r", "rooms"}:
                room = select_room(store, None, input_fn, output)
                run_room_tui(room_ref=room.room_id, store=store, registry=registry, install_root=install_root, input_fn=input_fn, output=output, credential_store=credential_store, width=width)
            elif answer.casefold() in {"n", "new"}:
                local = local_agent_or_error(install_root)
                name = input_fn("Room name: ").strip()
                room = store.create(name, member_from_known(local, "Connected"), authority_endpoint=local.endpoint)
                agents = registry.load()
                if agents:
                    output.write(render_agent_list(agents) + "\n")
                    picks = input_fn("Invite Agents (comma names/numbers, blank for none): ").strip()
                    for raw in [item.strip() for item in picks.split(",") if item.strip()]:
                        agent = agents[int(raw) - 1] if raw.isdigit() and 1 <= int(raw) <= len(agents) else registry.resolve(raw)
                        ensure_approved_for_room(local, agent)
                        invitation = store.invite(room.room_id, member_from_known(agent, "Waiting approval"), local.agent_id)
                        deliver_room_invitation(store.load(room.room_id), invitation.invitation_id, local, agent, credential_store)
                output.write(f"Room ready: {safe_room_text(room.name, 160)}\n")
            else:
                output.write("Use N, I, R, A, or Q.\n")
    except KeyboardInterrupt:
        output.write("\nExited AgentCom workspace.\n")
        return 130


def room_agent_label(room: Room, agent_id: str, registry: AgentRegistry | None = None) -> str:
    member = room.members.get(agent_id)
    if member is not None:
        return member.display_name
    if registry is not None:
        known = next((agent for agent in registry.load() if agent.agent_id == agent_id), None)
        if known is not None:
            return known.display_name
    return agent_id


def room_member_status_lines(room: Room, registry: AgentRegistry) -> list[str]:
    rows: list[str] = []
    for member in sorted(room.members.values(), key=lambda item: item.display_name.casefold()):
        display_state = "Ready" if member.state == "Connected" else member.state
        rows.extend(
            [
                f"* {safe_room_text(member.display_name, 28)}",
                f"  {safe_room_text(member.capability, 42)}",
                f"  {safe_room_text(display_state, 24)}",
            ]
        )
    for invitation in sorted(room.invitations.values(), key=lambda item: item.created_at):
        if invitation.state == "APPROVED":
            continue
        name = room_agent_label(room, invitation.invited_agent_id, registry)
        state = "Invited" if invitation.state == "PENDING" else invitation.state.title()
        rows.extend([f"- {safe_room_text(name, 28)}", f"  {safe_room_text(state, 24)}"])
    return rows or ["No Agents in this Room."]


def wrap_room_text(text: str, width: int) -> list[str]:
    width = max(12, width)
    words = safe_room_text(text, 8000).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        while len(word) > width:
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:width])
            word = word[width:]
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def message_time(created_at: str) -> str:
    return created_at[11:16] if len(created_at) >= 16 else ""


def render_room_event(room: Room, message, registry: AgentRegistry, width: int) -> list[str]:
    sender = safe_room_text(room_agent_label(room, message.sender_agent_id, registry), 48)
    stamp = message_time(str(message.created_at))
    lines: list[str] = []
    if message.kind in {"message", "discussion.message"}:
        lines.append(f"{stamp}  {sender}")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    elif message.kind == "discussion.started":
        lines.append("◆ Discussion started")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    elif message.kind == "discussion.completed":
        lines.append("✓ Discussion completed")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    elif message.kind == "discussion.stopped":
        lines.append("■ Discussion stopped")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    elif message.kind == "discussion.timed_out":
        lines.append("⚠ Discussion timed out")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    elif message.kind == "discussion.error":
        lines.append("⚠ Discussion error")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    elif message.kind == "task.assigned":
        task = room.tasks.get(message.task_id or "")
        assignee = room_agent_label(room, task.assignee_agent_id, registry) if task else "Agent"
        description = task.description if task else message.text
        lines.append(f"↳ Task -> {safe_room_text(assignee, 40)}")
        lines.extend(f"  {line}" for line in wrap_room_text(description, width - 2))
    elif message.kind.startswith("task."):
        task = room.tasks.get(message.task_id or "")
        event_status = message.kind.removeprefix("task.")
        label = event_status.replace("_", " ").title()
        prefix = "✓" if label.upper() == "COMPLETED" else ("!" if label.upper() in {"FAILED", "REJECTED"} else "•")
        lines.append(f"{prefix} {sender} · Task {label}")
        text = task.result if task and task.result and event_status == "completed" else message.text
        lines.extend(f"  {line}" for line in wrap_room_text(text, width - 2))
    elif message.kind == "member.joined":
        lines.append(f"✓ {safe_room_text(message.text, width - 2)}")
    elif message.kind == "member.left":
        lines.append(f"- {safe_room_text(message.text, width - 2)}")
    elif message.kind == "invitation.rejected":
        lines.append(f"- Invitation rejected: {safe_room_text(room_agent_label(room, message.sender_agent_id, registry), 40)}")
    elif message.kind == "runtime.writing":
        lines.append(f"… {sender} is writing...")
    elif message.kind == "runtime.error":
        lines.append(f"⚠ {sender}")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    else:
        lines.append(f"{sender} - {safe_room_text(message.kind, 40)}")
        lines.extend(f"  {line}" for line in wrap_room_text(message.text, width - 2))
    return lines


def render_room_tui(room: Room, registry: AgentRegistry, *, width: int = 100) -> str:
    width = max(64, width)
    sidebar_width = min(30, max(22, width // 3))
    stream_width = width - sidebar_width - 3
    header = f"AgentCom - {safe_room_text(room.name, 80)} - {safe_room_text(room.state, 16)} - {len(room.members)} Agents"
    lines = [header[:width], "-" * min(width, len(header) if len(header) > 12 else width)]
    left = ["Agents", "------"] + room_member_status_lines(room, registry)
    right = ["Conversation", "------------"]
    if not room.messages and not room.invitations and not room.tasks:
        right.append("No Room events yet.")
    for invitation in sorted(room.invitations.values(), key=lambda item: item.created_at):
        if invitation.state == "PENDING":
            right.append(f"? Invitation pending: {safe_room_text(room_agent_label(room, invitation.invited_agent_id, registry), 44)}")
        elif invitation.state == "REJECTED":
            right.append(f"- Invitation rejected: {safe_room_text(room_agent_label(room, invitation.invited_agent_id, registry), 44)}")
    for message in sorted(room.messages, key=lambda item: item.created_at):
        right.extend(render_room_event(room, message, registry, stream_width))
        right.append("")
    row_count = max(len(left), len(right))
    for index in range(row_count):
        ltext = left[index] if index < len(left) else ""
        rtext = right[index] if index < len(right) else ""
        lines.append(f"{safe_room_text(ltext, sidebar_width):<{sidebar_width}} | {safe_room_text(rtext, stream_width)}")
    lines.extend(
        [
            "-" * width,
            f"A2A * Network * Auth * Room {safe_room_text(room.state, 16)}",
            "Commands: /help /agents /invite /message /task /status /leave /stop",
        ]
    )
    return "\n".join(lines)


def resolve_member(room: Room, label: str) -> RoomMember:
    wanted = label.casefold().strip()
    matches = [
        member
        for member in room.members.values()
        if member.agent_id.casefold() == wanted or member.display_name.casefold() == wanted
    ]
    if len(matches) == 1:
        return matches[0]
    partial = [member for member in room.members.values() if wanted and wanted in member.display_name.casefold()]
    if len(partial) == 1:
        return partial[0]
    if matches or partial:
        raise ProductError(f"ambiguous Agent in Room: {label}")
    raise ProductError(f"unknown Room member: {label}")


def local_agent_or_error(install_root: Path) -> KnownAgent:
    return local_agent_from_config(local_peer_config(install_root))


def room_help() -> str:
    return "\n".join(
        [
            "Room commands",
            "-------------",
            "/agents",
            "/invite <agent>",
            "/message <text>",
            "/task <agent> <description>",
            "/discussion <max_turns> <timeout_seconds> <topic>",
            "/discussion-stop",
            "/status",
            "/leave",
            "/stop",
            "/help",
            "",
            "Text without '/' sends a Room message.",
        ]
    )


def choose_known_agent(registry: AgentRegistry, label: str | None, input_fn: Callable[[str], str], output: Any) -> KnownAgent:
    if label:
        return registry.resolve(label)
    agents = registry.load()
    output.write(render_agent_list(agents) + "\n")
    answer = input_fn("Invite: ").strip()
    if answer.isdigit() and 1 <= int(answer) <= len(agents):
        return agents[int(answer) - 1]
    return registry.resolve(answer)


def handle_room_input(
    command: str,
    *,
    room: Room,
    store: RoomStore,
    registry: AgentRegistry,
    local_agent: KnownAgent,
    install_root: Path = DEFAULT_INSTALL_ROOT,
    input_fn: Callable[[str], str],
    output: Any,
    credential_store: Path = DEFAULT_CREDENTIAL_STORE,
) -> bool:
    text = command.strip()
    if not text:
        return True
    if text == "/help":
        output.write(room_help() + "\n")
        return True
    if text == "/agents":
        output.write("\n".join(room_member_status_lines(room, registry)) + "\n")
        return True
    if text.startswith("/invite"):
        label = text[len("/invite") :].strip() or None
        agent = choose_known_agent(registry, label, input_fn, output)
        invitation = store.invite(room.room_id, member_from_known(agent, "Waiting approval"), local_agent.agent_id)
        output.write(f"Invitation created: {safe_room_text(invitation.invitation_id, 80)}\n")
        return True
    if text.startswith("/message"):
        message = text[len("/message") :].strip()
        if not message:
            message = input_fn("Message: ").strip()
        record_room_message(store=store, registry=registry, room=room, local_agent=local_agent, sender_agent_id=local_agent.agent_id, text=message, credential_store=credential_store)
        return True
    if text.startswith("/task"):
        rest = text[len("/task") :].strip()
        if rest:
            target_label, _, description = rest.partition(" ")
            if not description:
                description = input_fn("Task: ").strip()
            target = resolve_member(room, target_label)
        else:
            members = [member for member in sorted(room.members.values(), key=lambda item: item.display_name.casefold()) if member.agent_id != local_agent.agent_id]
            for index, member in enumerate(members, start=1):
                output.write(f"{index}. {safe_room_text(member.display_name, 60)}\n")
            answer = input_fn("Assign task to: ").strip()
            target = members[int(answer) - 1] if answer.isdigit() and 1 <= int(answer) <= len(members) else resolve_member(room, answer)
            description = input_fn("Task: ").strip()
        task = store.assign_task(room.room_id, local_agent.agent_id, target.agent_id, description)
        output.write(f"Task assigned: {safe_room_text(task.task_id, 80)}\n")
        return True
    if text.startswith("/discussion"):
        if text.startswith("/discussion-stop"):
            active = [discussion for discussion in room.discussions.values() if discussion.status in {"RUNNING", "WAITING_FOR_AGENT"}]
            if not active:
                output.write("No running discussion.\n")
                return True
            if room.authority_agent_id != local_agent.agent_id:
                output.write("Only the Room authority can stop the discussion.\n")
                return True
            store.stop_discussion(room.room_id, active[0].discussion_id, reason="stopped by user", stopped_by_agent_id=local_agent.agent_id)
            broadcast_room_projection(store.load(room.room_id), local_agent, registry, credential_store)
            output.write("Discussion stopped.\n")
            return True
        rest = text[len("/discussion") :].strip()
        parts = rest.split(maxsplit=2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            max_turns = int(parts[0])
            timeout_seconds = int(parts[1])
            topic = parts[2]
        else:
            topic = rest or input_fn("Discussion topic: ").strip()
            max_turns = int(input_fn("Max turns: ").strip() or "6")
            timeout_seconds = int(input_fn("Timeout seconds: ").strip() or "600")
        participant_ids = list(room.members)
        discussion_id = run_discussion_session(
            store=store,
            registry=registry,
            room=room,
            local_agent=local_agent,
            install_root=install_root,
            credential_store=credential_store,
            topic=topic,
            participant_ids=participant_ids,
            max_turns=max_turns,
            timeout_seconds=timeout_seconds,
            output=output,
        )
        output.write(f"Discussion completed: {safe_room_text(discussion_id, 80)}\n")
        return True
    if text == "/status":
        output.write(render_room_tui(store.load(room.room_id), registry) + "\n")
        return True
    if text == "/leave":
        store.leave(room.room_id, local_agent.agent_id)
        output.write("Left Room.\n")
        return False
    if text == "/stop":
        answer = input_fn(f'Stop Room "{room.name}"? [y/N]: ').strip()
        if answer in {"y", "Y"}:
            store.stop(room.room_id)
            output.write("Room stopped.\n")
            return False
        output.write("Room remains active.\n")
        return True
    if text in {"/quit", "/exit"}:
        output.write("Exited Room view.\n")
        return False
    if text.startswith("/"):
        output.write("Unknown command. Type /help.\n")
        return True
    record_room_message(store=store, registry=registry, room=room, local_agent=local_agent, sender_agent_id=local_agent.agent_id, text=text, credential_store=credential_store)
    return True


def read_room_command(
    *,
    input_fn: Callable[[str], str],
    output: Any,
    store: RoomStore,
    room_id: str,
    registry: AgentRegistry,
    poll_interval: float,
    width: int,
) -> str:
    if input_fn is not input:
        return input_fn("> ")
    output.write("> ")
    output.flush()
    path = store.path_for(room_id)
    last_mtime = path.stat().st_mtime if path.exists() else 0.0
    while True:
        ready, _, _ = select.select([sys.stdin], [], [], max(0.2, poll_interval))
        if ready:
            return sys.stdin.readline()
        if path.exists():
            current = path.stat().st_mtime
            if current != last_mtime:
                last_mtime = current
                output.write("\n" + render_room_tui(store.load(room_id), registry, width=width) + "\n> ")
                output.flush()


def run_room_tui(
    *,
    room_ref: str | None,
    store: RoomStore,
    registry: AgentRegistry,
    install_root: Path,
    input_fn: Callable[[str], str] = input,
    output: Any = sys.stdout,
    once: bool = False,
    poll_interval: float = 1.0,
    width: int = 100,
    credential_store: Path = DEFAULT_CREDENTIAL_STORE,
) -> int:
    try:
        room = select_room(store, room_ref, input_fn, output)
        local_agent = local_agent_or_error(install_root)
        running = True
        while running:
            room = store.load(room.room_id)
            output.write(render_room_tui(room, registry, width=width) + "\n")
            if once:
                return 0
            command = read_room_command(input_fn=input_fn, output=output, store=store, room_id=room.room_id, registry=registry, poll_interval=poll_interval, width=width)
            if command == "":
                output.write("Exited Room view.\n")
                return 0
            running = handle_room_input(command, room=room, store=store, registry=registry, local_agent=local_agent, install_root=install_root, input_fn=input_fn, output=output, credential_store=credential_store)
        return 0
    except KeyboardInterrupt:
        output.write("\nExited Room view.\n")
        return 130


def command_room(args: argparse.Namespace) -> int:
    registry = AgentRegistry(args.registry)
    store = RoomStore(args.room_store)
    if args.room_command == "create":
        local = local_agent_from_config(local_peer_config(args.install_root))
        name = args.name or input("Room name: ").strip()
        room = store.create(name, member_from_known(local, "Connected"), max_messages=args.max_messages, authority_endpoint=local.endpoint)
        print(f"Room created: {room.room_id}")
        return 0
    if args.room_command == "invite":
        local = local_agent_from_config(local_peer_config(args.install_root))
        room_ref = resolve_room_reference(store, args.room_id)
        agent = registry.resolve(args.agent)
        ensure_approved_for_room(local, agent)
        invitation = store.invite(room_ref.room_id, member_from_known(agent, "Waiting approval"), local.agent_id)
        room = store.load(room_ref.room_id)
        deliver_room_invitation(room, invitation.invitation_id, local, agent, args.credential_store)
        print(f"Invitation created: {invitation.invitation_id}")
        return 0
    if args.room_command == "invitations":
        local = local_agent_from_config(local_peer_config(args.install_root))
        pending: list[tuple[Room, Any]] = []
        for room in list_rooms(store):
            for invitation in room.invitations.values():
                if invitation.invited_agent_id == local.agent_id and invitation.state == "PENDING":
                    pending.append((room, invitation))
        if not pending:
            print("No pending Room invitations.")
            return 0
        for room, invitation in pending:
            print("Incoming AgentCom Room Invitation")
            print("")
            print("Room:")
            print(sanitize(room.name, 200))
            print("")
            print("Invited by:")
            print(sanitize(room.created_by_agent_id, 160))
            print("")
            answer = input("Join Room? [y/N]: ").strip()
            authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
            secret = read_agent_credential(authority, args.credential_store)
            member = member_from_known(local, "Connected").to_dict()
            action = "approve" if answer in {"y", "Y"} else "reject"
            response = authenticated_http_json(
                "POST",
                room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/invitations/{invitation.invitation_id}/{action}",
                {"sender_agent_id": local.agent_id, "member": member},
                secret,
            )
            updated_room = response.get("room")
            if isinstance(updated_room, dict):
                store.save_projection(updated_room)
            else:
                store.decide_invitation(room.room_id, invitation.invitation_id, approve=action == "approve", member=member_from_known(local, "Connected") if action == "approve" else None)
            print(f"{'Joined' if action == 'approve' else 'Rejected'} {sanitize(room.name, 160)}.")
            if args.once:
                return 0
        return 0
    if args.room_command == "approve":
        agent = registry.resolve(args.agent)
        room_ref = resolve_room_reference(store, args.room_id)
        room = store.decide_invitation(room_ref.room_id, args.invitation_id, approve=True, member=member_from_known(agent, "Connected"))
        local = local_agent_from_config(local_peer_config(args.install_root))
        broadcast_room_projection(room, local, registry, args.credential_store)
        print(render_room(room))
        return 0
    if args.room_command == "reject":
        room_ref = resolve_room_reference(store, args.room_id)
        room = store.decide_invitation(room_ref.room_id, args.invitation_id, approve=False)
        local = local_agent_from_config(local_peer_config(args.install_root))
        broadcast_room_projection(room, local, registry, args.credential_store)
        print(render_room(room))
        return 0
    if args.room_command == "message":
        local = local_agent_from_config(local_peer_config(args.install_root))
        room = resolve_room_reference(store, args.room_id)
        message_id = record_room_message(store=store, registry=registry, room=room, local_agent=local, sender_agent_id=args.sender_agent_id, text=args.text, credential_store=args.credential_store)
        print(f"Message recorded: {message_id}")
        return 0
    if args.room_command == "task":
        local = local_agent_from_config(local_peer_config(args.install_root))
        room_ref = resolve_room_reference(store, args.room_id)
        routing: dict[str, Any] = {"routing_mode": "manual", "routing_status": "MANUAL_TARGET"}
        if args.auto_route:
            description = " ".join([item for item in [args.assignee_agent_id, *list(args.description or [])] if item]).strip()
            if not description:
                raise ProductError("task description is required")
            decision = route_task(room=room_ref, local_agent=local, agents=refresh_registry_metadata(registry, timeout=0.5), rooms=list_rooms(store), goal=description)
            routing = decision.to_dict()
            if not decision.selected_agent_id:
                raise ProductError(decision.routing_reason_summary or "No suitable Agent found")
            assignee_id = decision.selected_agent_id
        else:
            assignee_id = str(args.assignee_agent_id or "")
            description = " ".join(args.description or []).strip()
            if not assignee_id or not description:
                raise ProductError("manual task requires assignee and description")
        task = store.assign_task(room_ref.room_id, args.sender_agent_id, assignee_id, description, routing=routing)
        room = store.load(room_ref.room_id)
        broadcast_room_projection(room, local, registry, args.credential_store)
        print(f"Task assigned: {task.task_id}")
        if routing.get("routing_mode") == "auto":
            print(str(routing.get("routing_reason_summary") or "Auto-routed."))
        return 0
    if args.room_command == "task-result":
        local = local_agent_from_config(local_peer_config(args.install_root))
        room = resolve_room_reference(store, args.room_id)
        if room.authority_agent_id == local.agent_id:
            task = store.update_task(room.room_id, args.task_id, status=args.status, result=args.result or "")
            broadcast_room_projection(store.load(room.room_id), local, registry, args.credential_store)
        else:
            authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
            secret = read_agent_credential(authority, args.credential_store)
            response = authenticated_http_json(
                "POST",
                room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/tasks/{args.task_id}/status",
                {"sender_agent_id": local.agent_id, "status": args.status, "result": args.result or ""},
                secret,
            )
            updated_room = response.get("room")
            if isinstance(updated_room, dict):
                store.save_projection(updated_room)
            task = type("TaskResult", (), {"task_id": args.task_id, "status": str(response.get("status", args.status))})()
        print(f"Task updated: {task.task_id} {task.status}")
        return 0
    if args.room_command == "discussion":
        local = local_agent_from_config(local_peer_config(args.install_root))
        room = resolve_room_reference(store, args.room_id)
        participants = [resolve_member(room, label).agent_id for label in args.participants] if args.participants else list(room.members)
        discussion_id = run_discussion_session(
            store=store,
            registry=registry,
            room=room,
            local_agent=local,
            install_root=args.install_root,
            credential_store=args.credential_store,
            topic=args.topic,
            participant_ids=participants,
            max_turns=args.max_turns,
            timeout_seconds=args.timeout_seconds,
            output=sys.stdout,
        )
        print(f"Discussion completed: {discussion_id}")
        return 0
    if args.room_command == "show":
        print(render_room(resolve_room_reference(store, args.room_id)))
        return 0
    if args.room_command == "stop":
        local = local_agent_from_config(local_peer_config(args.install_root))
        room_ref = resolve_room_reference(store, args.room_id)
        room = store.stop(room_ref.room_id)
        broadcast_room_projection(room, local, registry, args.credential_store)
        print(render_room(room))
        return 0
    if args.room_command in {"open", "tui"}:
        return run_room_tui(
            room_ref=args.room,
            store=store,
            registry=registry,
            install_root=args.install_root,
            once=args.once,
            poll_interval=args.poll_interval,
            width=args.width,
            credential_store=args.credential_store,
        )
    raise ProductError("unknown room command")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom", description="AgentCom product commands.")
    parser.add_argument("--version", "-V", action="store_true", help="show AgentCom version and release")
    parser.add_argument("--registry", type=Path, default=DEFAULT_AGENT_REGISTRY)
    parser.add_argument("--install-root", type=Path, default=DEFAULT_INSTALL_ROOT)
    sub = parser.add_subparsers(dest="command", required=False)

    sub.add_parser("version")
    status = sub.add_parser("status")
    status.add_argument("--room-store", type=Path, default=Path("~/.local/share/agentcom/rooms"))

    update = sub.add_parser("update")
    update.add_argument("--check", action="store_true")
    update.add_argument("--manifest-url", default="")
    update.add_argument("--approve", action="store_true", help=argparse.SUPPRESS)
    update.add_argument("--allow-file-update-source", action="store_true", help=argparse.SUPPRESS)

    discover = sub.add_parser("discover")
    discover.add_argument("--add-card", help="fetch an Agent Card endpoint and add it to the known Agent registry")
    discover.add_argument("--online", action="store_true")
    discover.add_argument("--timeout", type=float, default=5.0)

    connect = sub.add_parser("connect")
    connect.add_argument("agent", nargs="?")
    connect.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)

    disconnect = sub.add_parser("disconnect")
    disconnect.add_argument("agent", nargs="?")

    credentials = sub.add_parser("credentials")
    credentials.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    credentials_sub = credentials.add_subparsers(dest="credentials_command", required=True)
    import_credentials = credentials_sub.add_parser("import")
    import_credentials.add_argument("--peer", required=True)
    import_credentials.add_argument("--from", dest="source", type=Path, required=True)

    connections = sub.add_parser("connections")
    connections.add_argument("--watch", action="store_true")
    connections.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    connections.add_argument("connections_command", nargs="?", choices=["repair"])
    connections.add_argument("agent", nargs="?")

    workspace = sub.add_parser("workspace")
    workspace.add_argument("--room-store", type=Path, default=Path("~/.local/share/agentcom/rooms"))
    workspace.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    workspace.add_argument("--room")
    workspace.add_argument("--once", action="store_true", help="render once and exit")
    workspace.add_argument("--width", type=int, default=100)
    workspace.add_argument("--poll-interval", type=float, default=1.0)

    web = sub.add_parser("web")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=3000)
    web.add_argument("--room-store", type=Path, default=Path("~/.local/share/agentcom/rooms"))
    web.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    web.add_argument("--static-root", type=Path, default=Path(__file__).resolve().parent / "ui")

    llm = sub.add_parser("llm")
    llm_sub = llm.add_subparsers(dest="llm_command", required=True)
    llm_sub.add_parser("setup")

    room = sub.add_parser("room")
    room.add_argument("--room-store", type=Path, default=Path("~/.local/share/agentcom/rooms"))
    room.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    room_sub = room.add_subparsers(dest="room_command", required=True)
    create = room_sub.add_parser("create")
    create.add_argument("--name")
    create.add_argument("--max-messages", type=int, default=100)
    invite = room_sub.add_parser("invite")
    invite.add_argument("room_id")
    invite.add_argument("agent")
    invitations = room_sub.add_parser("invitations")
    invitations.add_argument("--watch", action="store_true")
    invitations.add_argument("--once", action="store_true")
    approve = room_sub.add_parser("approve")
    approve.add_argument("room_id")
    approve.add_argument("invitation_id")
    approve.add_argument("agent")
    reject = room_sub.add_parser("reject")
    reject.add_argument("room_id")
    reject.add_argument("invitation_id")
    message = room_sub.add_parser("message")
    message.add_argument("room_id")
    message.add_argument("sender_agent_id")
    message.add_argument("text")
    task = room_sub.add_parser("task")
    task.add_argument("--auto-route", action="store_true", help="choose the best available Room Agent automatically")
    task.add_argument("room_id")
    task.add_argument("sender_agent_id")
    task.add_argument("assignee_agent_id", nargs="?")
    task.add_argument("description", nargs=argparse.REMAINDER)
    task_result = room_sub.add_parser("task-result")
    task_result.add_argument("room_id")
    task_result.add_argument("task_id")
    task_result.add_argument("status", choices=sorted({"ACCEPTED", "WORKING", "COMPLETED", "FAILED", "REJECTED"}))
    task_result.add_argument("--result")
    discussion = room_sub.add_parser("discussion")
    discussion.add_argument("room_id")
    discussion.add_argument("--topic", required=True)
    discussion.add_argument("--participant", dest="participants", action="append", default=[])
    discussion.add_argument("--max-turns", type=int, default=6)
    discussion.add_argument("--timeout-seconds", type=int, default=600)
    show = room_sub.add_parser("show")
    show.add_argument("room_id")
    stop = room_sub.add_parser("stop")
    stop.add_argument("room_id")
    open_room = room_sub.add_parser("open")
    open_room.add_argument("room", nargs="?")
    open_room.add_argument("--once", action="store_true", help="render once and exit")
    open_room.add_argument("--poll-interval", type=float, default=1.0)
    open_room.add_argument("--width", type=int, default=100)
    tui_room = room_sub.add_parser("tui")
    tui_room.add_argument("room", nargs="?")
    tui_room.add_argument("--once", action="store_true", help="render once and exit")
    tui_room.add_argument("--poll-interval", type=float, default=1.0)
    tui_room.add_argument("--width", type=int, default=100)
    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None and len(sys.argv) == 1:
        argv = ["workspace"]
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "version", False):
            return command_version(args)
        if not args.command:
            raise ProductError("command is required")
        if args.command == "discover":
            return command_discover(args)
        if args.command == "connect":
            return command_connect(args)
        if args.command == "disconnect":
            return command_disconnect(args)
        if args.command == "credentials":
            return command_credentials(args)
        if args.command == "connections":
            return command_connections(args)
        if args.command == "workspace":
            return run_workspace(
                store=RoomStore(args.room_store),
                registry=AgentRegistry(args.registry),
                install_root=args.install_root,
                credential_store=args.credential_store,
                once=args.once,
                width=args.width,
                poll_interval=args.poll_interval,
                room_ref=args.room,
            )
        if args.command == "web":
            from agentcom_web import run_web_server

            return run_web_server(
                host=args.host,
                port=args.port,
                install_root=args.install_root,
                registry=args.registry,
                room_store=args.room_store,
                credential_store=args.credential_store,
                static_root=args.static_root,
            )
        if args.command == "llm":
            return command_llm(args)
        if args.command == "version":
            return command_version(args)
        if args.command == "status":
            return command_status(args)
        if args.command == "update":
            return command_update(args)
        if args.command == "room":
            return command_room(args)
        raise ProductError("unknown command")
    except UpdateError as exc:
        print(f"agentcom: {sanitize(exc, 1000)}", file=sys.stderr)
        return 1
    except urllib.error.HTTPError as exc:
        print(f"agentcom: HTTP {exc.code}: {sanitize(exc.reason, 300)}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"agentcom: {sanitize(exc, 1000)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
