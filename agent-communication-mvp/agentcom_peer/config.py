from __future__ import annotations

import json
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agentcom_peer.constants import A2A_PROTOCOL_BINDING, A2A_PROTOCOL_VERSION


@dataclass
class SkillConfig:
    id: str
    name: str
    description: str
    tags: list[str] = field(default_factory=list)
    input_modes: list[str] = field(default_factory=lambda: ["text/plain"])
    output_modes: list[str] = field(default_factory=lambda: ["application/json"])


@dataclass
class CapabilityConfig:
    streaming: bool = False
    push_notifications: bool = False
    extended_agent_card: bool = False


@dataclass
class PairingPolicy:
    require_approval: bool = True
    allow_incoming: bool = True
    allow_outgoing: bool = True
    allowed_peer_ids: list[str] = field(default_factory=list)


@dataclass
class AuditConfig:
    enabled: bool = True
    redact_secrets: bool = True


@dataclass
class AgentAdapterConfig:
    provider: str
    skill_id: str
    model: str
    api_key_file: Path
    base_url: str = "https://api.openai.com/v1"
    system_instruction: str = ""
    timeout_seconds: float = 30.0
    max_output_tokens: int = 128
    max_response_chars: int = 4000

    @property
    def responses_url(self) -> str:
        return self.base_url.rstrip("/") + "/responses"


@dataclass
class PeerConfig:
    node_id: str
    agent_id: str
    peer_id: str
    display_name: str
    advertised_url: str
    supported_a2a_version: str
    binding: str
    skills: list[SkillConfig]
    capabilities: CapabilityConfig
    driver_type: str
    credential_secret_file: Path
    persistence_path: Path
    authentication_required: bool = True
    listen_host: str = "127.0.0.1"
    listen_port: int = 0
    pairing_policy: PairingPolicy = field(default_factory=PairingPolicy)
    audit: AuditConfig = field(default_factory=AuditConfig)
    hosted_agent_ids: list[str] = field(default_factory=list)
    agent_adapter: AgentAdapterConfig | None = None


IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def _require_identity(data: dict[str, Any], key: str) -> str:
    value = _require_text(data, key)
    if not IDENTITY_PATTERN.fullmatch(value):
        raise ValueError(f"{key} must use only letters, digits, '.', '_', ':', or '-' and be 1-128 characters")
    return value


def _require_text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} is required")
    return value


def _require_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(f"advertised_url must be an HTTP URL: {value}")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError(f"advertised_url port must be between 1 and 65535: {value}")
    return value


def _parse_skill(data: dict[str, Any]) -> SkillConfig:
    if not isinstance(data, dict):
        raise ValueError("each skill must be an object")
    tags = data.get("tags", [])
    input_modes = data.get("input_modes", ["text/plain"])
    output_modes = data.get("output_modes", ["application/json"])
    if not isinstance(tags, list) or not all(isinstance(item, str) and item for item in tags):
        raise ValueError("skill tags must be a list of non-empty strings")
    if not isinstance(input_modes, list) or not input_modes or not all(isinstance(item, str) and item for item in input_modes):
        raise ValueError("skill input_modes must be a non-empty list of strings")
    if not isinstance(output_modes, list) or not output_modes or not all(isinstance(item, str) and item for item in output_modes):
        raise ValueError("skill output_modes must be a non-empty list of strings")
    return SkillConfig(
        id=_require_text(data, "id"),
        name=_require_text(data, "name"),
        description=_require_text(data, "description"),
        tags=tags,
        input_modes=input_modes,
        output_modes=output_modes,
    )


def _parse_bool(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false")
    return value


def _parse_capabilities(data: Any) -> CapabilityConfig:
    if not isinstance(data, dict):
        raise ValueError("capabilities must be an object")
    unknown = set(data) - {"streaming", "push_notifications", "extended_agent_card"}
    if unknown:
        raise ValueError(f"unsupported capability fields: {', '.join(sorted(unknown))}")
    return CapabilityConfig(
        streaming=_parse_bool(data, "streaming", False),
        push_notifications=_parse_bool(data, "push_notifications", False),
        extended_agent_card=_parse_bool(data, "extended_agent_card", False),
    )


def _parse_pairing_policy(data: Any) -> PairingPolicy:
    if data is None:
        return PairingPolicy()
    if not isinstance(data, dict):
        raise ValueError("pairing_policy must be an object")
    unknown = set(data) - {"require_approval", "allow_incoming", "allow_outgoing", "allowed_peer_ids"}
    if unknown:
        raise ValueError(f"unsupported pairing_policy fields: {', '.join(sorted(unknown))}")
    require_approval = _parse_bool(data, "require_approval", True)
    if not require_approval:
        raise ValueError("pairing_policy.require_approval must remain true")
    allowed_peer_ids = data.get("allowed_peer_ids", [])
    if not isinstance(allowed_peer_ids, list) or not all(isinstance(item, str) for item in allowed_peer_ids):
        raise ValueError("pairing_policy.allowed_peer_ids must be a list of identities")
    for peer_id in allowed_peer_ids:
        if not IDENTITY_PATTERN.fullmatch(peer_id):
            raise ValueError(f"invalid pairing_policy.allowed_peer_ids identity: {peer_id}")
    return PairingPolicy(
        require_approval=require_approval,
        allow_incoming=_parse_bool(data, "allow_incoming", True),
        allow_outgoing=_parse_bool(data, "allow_outgoing", True),
        allowed_peer_ids=allowed_peer_ids,
    )


def _parse_audit(data: Any) -> AuditConfig:
    if data is None:
        return AuditConfig()
    if not isinstance(data, dict):
        raise ValueError("audit must be an object")
    unknown = set(data) - {"enabled", "redact_secrets"}
    if unknown:
        raise ValueError(f"unsupported audit fields: {', '.join(sorted(unknown))}")
    enabled = _parse_bool(data, "enabled", True)
    redact_secrets = _parse_bool(data, "redact_secrets", True)
    if not enabled or not redact_secrets:
        raise ValueError("audit.enabled and audit.redact_secrets must remain true")
    return AuditConfig(enabled=enabled, redact_secrets=redact_secrets)


def _parse_int_range(data: dict[str, Any], key: str, default: int, minimum: int, maximum: int) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{key} must be an integer between {minimum} and {maximum}")
    return value


def _parse_timeout(data: dict[str, Any], key: str, default: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0 or value > 120:
        raise ValueError(f"{key} must be a positive number no greater than 120")
    return float(value)


def _validate_provider_base_url(base_url: str) -> None:
    parsed = urlparse(base_url)
    if not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError(f"agent_adapter.base_url must be an HTTP URL without query or fragment: {base_url}")
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return
    raise ValueError("agent_adapter.base_url must use HTTPS except for explicit localhost test endpoints")


def _parse_agent_adapter(data: Any, *, config_path: Path, skill_ids: list[str]) -> AgentAdapterConfig | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("agent_adapter must be an object")
    unknown = set(data) - {
        "provider",
        "skill_id",
        "model",
        "api_key_file",
        "base_url",
        "system_instruction",
        "timeout_seconds",
        "max_output_tokens",
        "max_response_chars",
    }
    if unknown:
        raise ValueError(f"unsupported agent_adapter fields: {', '.join(sorted(unknown))}")
    provider = _require_text(data, "provider")
    if provider != "openai-compatible":
        raise ValueError(f"unsupported agent_adapter.provider: {provider}")
    skill_id = _require_text(data, "skill_id")
    if skill_id not in skill_ids:
        raise ValueError(f"agent_adapter.skill_id must match a configured skill: {skill_id}")
    model = _require_text(data, "model")
    secret_file = Path(_require_text(data, "api_key_file"))
    if not secret_file.is_absolute():
        secret_file = (config_path.parent / secret_file).resolve()
    base_url = data.get("base_url", "https://api.openai.com/v1")
    if not isinstance(base_url, str) or not base_url:
        raise ValueError("agent_adapter.base_url must be a non-empty string")
    _validate_provider_base_url(base_url)
    system_instruction = data.get("system_instruction", "")
    if not isinstance(system_instruction, str):
        raise ValueError("agent_adapter.system_instruction must be a string")
    return AgentAdapterConfig(
        provider=provider,
        skill_id=skill_id,
        model=model,
        api_key_file=secret_file,
        base_url=base_url,
        system_instruction=system_instruction,
        timeout_seconds=_parse_timeout(data, "timeout_seconds", 30.0),
        max_output_tokens=_parse_int_range(data, "max_output_tokens", 128, 1, 4096),
        max_response_chars=_parse_int_range(data, "max_response_chars", 4000, 1, 100000),
    )


def _listen_values(data: dict[str, Any], advertised_url: str) -> tuple[str, int]:
    parsed = urlparse(advertised_url)
    listen_host = data.get("listen_host", parsed.hostname)
    if not isinstance(listen_host, str) or not listen_host or any(char.isspace() for char in listen_host):
        raise ValueError("listen_host must be a non-empty hostname or IP address")
    default_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    listen_port = data.get("listen_port", default_port)
    if isinstance(listen_port, bool) or not isinstance(listen_port, int) or not 1 <= listen_port <= 65535:
        raise ValueError("listen_port must be an integer between 1 and 65535")
    return listen_host, listen_port


def load_config(path: str | Path) -> PeerConfig:
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    version = _require_text(data, "supported_a2a_version")
    if version != A2A_PROTOCOL_VERSION:
        raise ValueError(f"unsupported A2A protocol version {version}; expected {A2A_PROTOCOL_VERSION}")
    binding = _require_text(data, "binding")
    if binding != A2A_PROTOCOL_BINDING:
        raise ValueError(f"incompatible A2A binding {binding}; expected {A2A_PROTOCOL_BINDING}")
    skills_data = data.get("skills")
    if not isinstance(skills_data, list) or not skills_data:
        raise ValueError("skills must contain at least one skill")
    capabilities_data = data.get("capabilities", {})
    if not isinstance(capabilities_data, dict):
        raise ValueError("capabilities must be an object")
    driver_type = _require_text(data, "driver_type")
    if driver_type != "reference":
        raise ValueError(f"unsupported driver type: {driver_type}")
    secret_file = Path(_require_text(data, "credential_secret_file"))
    persistence_path = Path(_require_text(data, "persistence_path"))
    if not secret_file.is_absolute():
        secret_file = (config_path.parent / secret_file).resolve()
    if not persistence_path.is_absolute():
        persistence_path = (config_path.parent / persistence_path).resolve()
    peer_id = _require_identity(data, "peer_id") if data.get("peer_id") else _require_identity(data, "agent_id")
    node_id = _require_identity(data, "node_id") if data.get("node_id") else "local-node"
    agent_id = _require_identity(data, "agent_id") if data.get("agent_id") else peer_id
    if node_id == agent_id:
        raise ValueError("node_id and agent_id must be distinct")
    hosted_agent_ids = data.get("hosted_agent_ids", [agent_id])
    if not isinstance(hosted_agent_ids, list) or not hosted_agent_ids or not all(isinstance(item, str) for item in hosted_agent_ids):
        raise ValueError("hosted_agent_ids must be a non-empty list of agent identities")
    if len(hosted_agent_ids) != len(set(hosted_agent_ids)):
        raise ValueError("hosted_agent_ids must not contain duplicate agent identities")
    for hosted_agent_id in hosted_agent_ids:
        if not IDENTITY_PATTERN.fullmatch(hosted_agent_id):
            raise ValueError(f"invalid hosted_agent_ids identity: {hosted_agent_id}")
    if agent_id not in hosted_agent_ids:
        raise ValueError("agent_id must be included in hosted_agent_ids")
    skills = [_parse_skill(item) for item in skills_data]
    skill_ids = [skill.id for skill in skills]
    if len(skill_ids) != len(set(skill_ids)):
        raise ValueError("skills must not contain duplicate skill ids")
    advertised_url = _require_url(_require_text(data, "advertised_url"))
    listen_host, listen_port = _listen_values(data, advertised_url)
    agent_adapter = _parse_agent_adapter(data.get("agent_adapter"), config_path=config_path, skill_ids=skill_ids)
    return PeerConfig(
        node_id=node_id,
        agent_id=agent_id,
        peer_id=peer_id,
        display_name=_require_text(data, "display_name"),
        advertised_url=advertised_url,
        supported_a2a_version=version,
        binding=binding,
        skills=skills,
        capabilities=_parse_capabilities(capabilities_data),
        driver_type=driver_type,
        credential_secret_file=secret_file,
        persistence_path=persistence_path,
        authentication_required=_parse_bool(data, "authentication_required", True),
        listen_host=listen_host,
        listen_port=listen_port,
        pairing_policy=_parse_pairing_policy(data.get("pairing_policy")),
        audit=_parse_audit(data.get("audit")),
        hosted_agent_ids=hosted_agent_ids,
        agent_adapter=agent_adapter,
    )


def validate_config(path: str | Path) -> PeerConfig:
    config = load_config(path)
    read_secret_file(config.credential_secret_file)
    if config.agent_adapter is not None:
        read_secret_file(config.agent_adapter.api_key_file)
    return config


def read_secret_file(path: Path) -> str:
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError(f"credential secret file must not be readable, writable, or executable by group/other: {path}")
    secret = path.read_text(encoding="utf-8").strip()
    if not secret:
        raise ValueError(f"credential secret file is empty: {path}")
    return secret
