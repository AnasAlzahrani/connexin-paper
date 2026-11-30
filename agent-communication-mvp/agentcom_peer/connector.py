from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentcom_peer.config import AgentAdapterConfig, read_secret_file


class AgentConnectorError(RuntimeError):
    """A safe, operator-facing connector failure."""


class AgentConnectorAuthError(AgentConnectorError):
    pass


class AgentConnectorTimeout(AgentConnectorError):
    pass


@dataclass(frozen=True)
class AgentRequest:
    text: str
    skill_id: str
    sender_peer_id: str
    correlation_id: str
    trace_id: str


@dataclass(frozen=True)
class AgentResult:
    text: str
    provider: str
    model: str
    invocation_id: str | None = None


class AgentConnector:
    def invoke(self, request: AgentRequest) -> AgentResult:
        raise NotImplementedError


class OpenAICompatibleResponsesConnector(AgentConnector):
    def __init__(self, config: AgentAdapterConfig, *, opener: Any = urllib.request.urlopen) -> None:
        if config.provider != "openai-compatible":
            raise AgentConnectorError(f"unsupported agent connector provider: {config.provider}")
        self.config = config
        self.opener = opener

    def invoke(self, request: AgentRequest) -> AgentResult:
        try:
            api_key = read_secret_file(Path(self.config.api_key_file))
        except (OSError, ValueError) as exc:
            raise AgentConnectorAuthError("LLM provider credential is unavailable or unsafe") from exc
        payload: dict[str, Any] = {
            "model": self.config.model,
            "input": self._input_messages(request.text),
            "max_output_tokens": self.config.max_output_tokens,
            "store": False,
        }
        encoded = json.dumps(payload).encode("utf-8")
        http_request = urllib.request.Request(
            self.config.responses_url,
            data=encoded,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        try:
            with self.opener(http_request, timeout=self.config.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except TimeoutError as exc:
            raise AgentConnectorTimeout("LLM provider request timed out") from exc
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403}:
                raise AgentConnectorAuthError("LLM provider authentication failed") from exc
            raise AgentConnectorError(f"LLM provider request failed with HTTP {exc.code}") from exc
        except OSError as exc:
            raise AgentConnectorError(f"LLM provider request failed: {exc.__class__.__name__}") from exc
        except json.JSONDecodeError as exc:
            raise AgentConnectorError("LLM provider returned malformed JSON") from exc
        text = self._extract_text(data)
        if not text:
            raise AgentConnectorError("LLM provider returned an empty response")
        if len(text) > self.config.max_response_chars:
            text = text[: self.config.max_response_chars]
        return AgentResult(
            text=text,
            provider=self.config.provider,
            model=self.config.model,
            invocation_id=str(data.get("id")) if data.get("id") else None,
        )

    def _input_messages(self, text: str) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        if self.config.system_instruction:
            messages.append(
                {
                    "role": "system",
                    "content": [{"type": "input_text", "text": self.config.system_instruction}],
                }
            )
        messages.append({"role": "user", "content": [{"type": "input_text", "text": text}]})
        return messages

    def _extract_text(self, data: dict[str, Any]) -> str:
        output_text = data.get("output_text")
        if isinstance(output_text, str):
            return output_text.strip()
        output = data.get("output")
        if not isinstance(output, list):
            raise AgentConnectorError("LLM provider response did not contain output text")
        chunks: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict) and part.get("type") in {"output_text", "text"} and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
        return " ".join(chunk.strip() for chunk in chunks if chunk.strip()).strip()


def build_connector(config: AgentAdapterConfig | None) -> AgentConnector | None:
    if config is None:
        return None
    if config.provider == "openai-compatible":
        return OpenAICompatibleResponsesConnector(config)
    raise AgentConnectorError(f"unsupported agent connector provider: {config.provider}")
