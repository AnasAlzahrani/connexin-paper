from __future__ import annotations

import base64
import json
import urllib.error
from dataclasses import dataclass, field
from typing import Any

from agentcom_client import fetch_agent_card, send_a2a_message


class ExternalAgentError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExternalAgentProfile:
    agent_id: str
    display_name: str
    description: str
    endpoint: str
    protocol: str
    protocol_version: str
    protocol_binding: str
    skill_ids: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    model_provider: str = ""
    model_name: str = ""
    runtime_state: str = ""
    card: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class ExternalTaskResult:
    state: str
    text: str
    artifacts: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_task: dict[str, Any] = field(default_factory=dict, repr=False)


class ExternalAgentAdapter:
    protocol = "external"

    def discover(self, endpoint: str) -> ExternalAgentProfile:
        raise NotImplementedError

    def invoke(
        self,
        profile: ExternalAgentProfile,
        *,
        credential: str,
        sender_peer_id: str,
        skill_id: str,
        text: str,
        timeout: float = 30.0,
    ) -> ExternalTaskResult:
        raise NotImplementedError


class A2AAgentAdapter(ExternalAgentAdapter):
    protocol = "A2A"
    supported_binding = "HTTP+JSON"
    supported_version = "1.0"

    def _clean_text(self, value: Any) -> str:
        return str(value or "").encode("utf-8", "ignore").decode("utf-8").strip()

    def discover(self, endpoint: str) -> ExternalAgentProfile:
        card = fetch_agent_card(endpoint, timeout=8.0)
        if not isinstance(card, dict):
            raise ExternalAgentError("Agent Card must be a JSON object")
        interfaces = card.get("supportedInterfaces")
        if not isinstance(interfaces, list) or not interfaces:
            raise ExternalAgentError("Agent Card does not advertise a supported interface")
        interface = next((item for item in interfaces if isinstance(item, dict)), None)
        if interface is None:
            raise ExternalAgentError("Agent Card has no usable interface")
        binding = str(interface.get("protocolBinding") or "")
        version = str(interface.get("protocolVersion") or "")
        if binding != self.supported_binding or version != self.supported_version:
            raise ExternalAgentError(f"unsupported external A2A interface: {version}/{binding}")
        advertised_endpoint = str(interface.get("url") or endpoint).rstrip("/")
        extensions = card.get("capabilities", {}).get("extensions", [])
        identity = ""
        model_provider = ""
        model_name = ""
        runtime_state = ""
        if isinstance(extensions, list):
            for extension in extensions:
                if not isinstance(extension, dict) or not isinstance(extension.get("params"), dict):
                    continue
                params = extension["params"]
                uri = str(extension.get("uri") or "")
                if uri.endswith("identity") or "agentId" in params or "agent_id" in params:
                    identity = str(params.get("agentId") or params.get("agent_id") or identity)
                if "runtime" in uri or "modelName" in params or "model_name" in params:
                    model_provider = str(params.get("modelProvider") or params.get("model_provider") or model_provider)
                    model_name = str(params.get("modelName") or params.get("model_name") or model_name)
                    runtime_state = str(params.get("runtimeState") or params.get("runtime_state") or runtime_state)
        name = self._clean_text(card.get("name"))
        identity = identity or name
        if not identity or not name:
            raise ExternalAgentError("Agent Card does not contain a canonical Agent identity")
        skills = [item for item in card.get("skills", []) if isinstance(item, dict)]
        skill_ids = tuple(str(item.get("id") or "") for item in skills if item.get("id"))
        if not skill_ids:
            raise ExternalAgentError("Agent Card does not advertise a skill")
        capabilities: list[str] = []
        for skill in skills:
            skill_name = self._clean_text(skill.get("name"))
            skill_description = self._clean_text(skill.get("description"))
            if skill_name:
                capabilities.append(skill_name)
            if skill_description and skill_description not in capabilities:
                capabilities.append(skill_description)
        return ExternalAgentProfile(
            agent_id=identity,
            display_name=name,
            description=self._clean_text(card.get("description")),
            endpoint=advertised_endpoint,
            protocol=self.protocol,
            protocol_version=version,
            protocol_binding=binding,
            skill_ids=skill_ids,
            capabilities=tuple(capabilities),
            model_provider=model_provider,
            model_name=model_name,
            runtime_state=runtime_state,
            card=card,
        )

    def invoke(
        self,
        profile: ExternalAgentProfile,
        *,
        credential: str,
        sender_peer_id: str,
        skill_id: str,
        text: str,
        timeout: float = 30.0,
    ) -> ExternalTaskResult:
        if skill_id not in profile.skill_ids:
            raise ExternalAgentError(f"external Agent does not advertise skill: {skill_id}")
        try:
            response = send_a2a_message(
                profile.endpoint,
                credential,
                sender_peer_id=sender_peer_id,
                skill_id=skill_id,
                text=text,
                timeout=timeout,
            )
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8"))
                message = str(detail.get("error", {}).get("message") or detail.get("message") or "external A2A request failed")
            except Exception:
                message = "external A2A request failed"
            raise ExternalAgentError(f"external A2A request failed with HTTP {exc.code}: {message}") from exc
        except (OSError, ValueError) as exc:
            raise ExternalAgentError(f"external A2A request failed: {exc}") from exc
        task = response.get("task") if isinstance(response, dict) else None
        if not isinstance(task, dict):
            raise ExternalAgentError("external A2A response did not contain a Task")
        status = task.get("status") if isinstance(task.get("status"), dict) else {}
        state = str(status.get("state") or "TASK_STATE_FAILED")
        message = status.get("message") if isinstance(status.get("message"), dict) else None
        text_value = self._message_text(message) if message else ""
        if not text_value:
            history = task.get("history") if isinstance(task.get("history"), list) else []
            for item in reversed(history):
                if isinstance(item, dict) and str(item.get("role") or "") == "ROLE_AGENT":
                    text_value = self._message_text(item)
                    if text_value:
                        break
        metadata = task.get("metadata") if isinstance(task.get("metadata"), dict) else {}
        return ExternalTaskResult(
            state=state,
            text=text_value,
            artifacts=tuple(self._artifacts(task.get("artifacts"))),
            metadata=metadata,
            raw_task=task,
        )

    def _message_text(self, message: dict[str, Any] | None) -> str:
        if not isinstance(message, dict):
            return ""
        parts = message.get("parts") if isinstance(message.get("parts"), list) else []
        values = [str(part.get("text")) for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)]
        return "\n".join(value.strip() for value in values if value.strip())

    def _artifacts(self, values: Any) -> list[dict[str, Any]]:
        if not isinstance(values, list):
            return []
        artifacts: list[dict[str, Any]] = []
        for item in values:
            if not isinstance(item, dict):
                continue
            artifact_id = str(item.get("artifactId") or item.get("artifact_id") or "")
            name = str(item.get("name") or artifact_id or "artifact")
            for part in item.get("parts", []) if isinstance(item.get("parts"), list) else []:
                if not isinstance(part, dict):
                    continue
                file_data = part.get("file") if isinstance(part.get("file"), dict) else None
                if file_data and isinstance(file_data.get("bytes"), str):
                    try:
                        data = base64.b64decode(file_data["bytes"], validate=True)
                    except ValueError as exc:
                        raise ExternalAgentError(f"external artifact {name} contains invalid bytes") from exc
                    artifacts.append({
                        "artifact_id": artifact_id,
                        "name": str(file_data.get("name") or name),
                        "content_type": str(file_data.get("mimeType") or file_data.get("mime_type") or "application/octet-stream"),
                        "data": data,
                    })
                elif isinstance(part.get("text"), str):
                    artifacts.append({
                        "artifact_id": artifact_id,
                        "name": name,
                        "content_type": "text/plain",
                        "data": part["text"].encode("utf-8"),
                    })
        return artifacts


def adapter_for_protocol(protocol: str) -> ExternalAgentAdapter:
    normalized = str(protocol or "").casefold()
    if normalized in {"a2a", "http+json"}:
        return A2AAgentAdapter()
    raise ExternalAgentError(f"unsupported external Agent protocol: {protocol or '<missing>'}")


class FutureA2AAdapter(A2AAgentAdapter):
    compliance_claim = True

    def describe(self) -> dict[str, Any]:
        return {
            "name": "Generic external A2A Agent adapter",
            "a2a_v1_compliant": True,
            "protocol_version": self.supported_version,
            "protocol_binding": self.supported_binding,
        }
