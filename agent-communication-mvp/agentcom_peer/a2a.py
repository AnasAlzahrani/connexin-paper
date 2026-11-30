from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from agentcom_peer.config import PeerConfig
from agentcom_peer.constants import PAIRING_EXTENSION_URI, RUNTIME_METADATA_EXTENSION_URI


AGENT_CARD_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": [
        "name",
        "description",
        "supportedInterfaces",
        "version",
        "capabilities",
        "securitySchemes",
        "securityRequirements",
        "defaultInputModes",
        "defaultOutputModes",
        "skills",
    ],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "supportedInterfaces": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["url", "protocolBinding", "protocolVersion"],
                "additionalProperties": False,
                "properties": {
                    "url": {"type": "string", "format": "uri"},
                    "protocolBinding": {"type": "string"},
                    "protocolVersion": {"type": "string"},
                },
            },
        },
        "provider": {
            "type": "object",
            "required": ["organization", "url"],
            "additionalProperties": False,
            "properties": {"organization": {"type": "string"}, "url": {"type": "string"}},
        },
        "version": {"type": "string"},
        "documentationUrl": {"type": "string"},
        "capabilities": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "streaming": {"type": "boolean"},
                "pushNotifications": {"type": "boolean"},
                "extendedAgentCard": {"type": "boolean"},
                "extensions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["uri", "description", "required"],
                        "additionalProperties": True,
                        "properties": {
                            "uri": {"type": "string"},
                            "description": {"type": "string"},
                            "required": {"type": "boolean"},
                            "params": {"type": "object"},
                        },
                    },
                },
            },
        },
        "securitySchemes": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "required": ["httpAuthSecurityScheme"],
                "additionalProperties": False,
                "properties": {
                    "httpAuthSecurityScheme": {
                        "type": "object",
                        "required": ["scheme", "bearerFormat", "description"],
                        "additionalProperties": False,
                        "properties": {
                            "scheme": {"type": "string"},
                            "bearerFormat": {"type": "string"},
                            "description": {"type": "string"},
                        },
                    },
                },
            },
        },
        "securityRequirements": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["schemes"],
                "additionalProperties": False,
                "properties": {
                    "schemes": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "object",
                            "required": ["list"],
                            "additionalProperties": False,
                            "properties": {"list": {"type": "array", "items": {"type": "string"}}},
                        },
                    }
                },
            },
        },
        "defaultInputModes": {"type": "array", "items": {"type": "string"}},
        "defaultOutputModes": {"type": "array", "items": {"type": "string"}},
        "skills": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["id", "name", "description", "tags", "inputModes", "outputModes"],
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "inputModes": {"type": "array", "items": {"type": "string"}},
                    "outputModes": {"type": "array", "items": {"type": "string"}},
                    "securityRequirements": {"type": "array", "items": {"type": "object"}},
                },
            },
        },
        "signatures": {"type": "array", "items": {"type": "object"}},
    },
}


def build_agent_card(config: PeerConfig) -> dict[str, Any]:
    input_modes = sorted({mode for skill in config.skills for mode in skill.input_modes})
    output_modes = sorted({mode for skill in config.skills for mode in skill.output_modes})
    primary_description = config.skills[0].description if config.skills else f"AgentCom Peer runtime for agent {config.agent_id} on node {config.node_id}"
    extensions = [
        {
            "uri": PAIRING_EXTENSION_URI,
            "description": "AgentCom connection request and operator approval extension.",
            "required": True,
            "params": {"states": ["requested", "approved", "rejected", "disconnected"], "nodeId": config.node_id, "agentId": config.agent_id},
        }
    ]
    if config.agent_adapter is not None:
        extensions.append(
            {
                "uri": RUNTIME_METADATA_EXTENSION_URI,
                "description": "Non-secret AgentCom runtime metadata for product UI rendering.",
                "required": False,
                "params": {
                    "modelProvider": config.agent_adapter.provider,
                    "modelName": config.agent_adapter.model,
                    "runtimeState": "Ready",
                    "backendConfigured": True,
                },
            }
        )
    else:
        extensions.append(
            {
                "uri": RUNTIME_METADATA_EXTENSION_URI,
                "description": "Non-secret AgentCom runtime metadata for product UI rendering.",
                "required": False,
                "params": {"runtimeState": "Unavailable", "backendConfigured": False},
            }
        )
    return {
        "name": config.display_name,
        "description": primary_description,
        "supportedInterfaces": [
            {
                "url": str(config.advertised_url).rstrip("/"),
                "protocolBinding": config.binding,
                "protocolVersion": config.supported_a2a_version,
            }
        ],
        "provider": {"organization": "AgentCom", "url": "https://agentcom.local/docs"},
        "version": "0.1.0",
        "documentationUrl": "docs/AGENTCOM_PEER_CONTRACT.md",
        "capabilities": {
            "streaming": config.capabilities.streaming,
            "pushNotifications": config.capabilities.push_notifications,
            "extendedAgentCard": config.capabilities.extended_agent_card,
            "extensions": extensions,
        },
        "securitySchemes": {
            "agentcomBearer": {
                "httpAuthSecurityScheme": {
                    "scheme": "bearer",
                    "bearerFormat": "opaque-shared-secret",
                    "description": "Bearer credential supplied in HTTP Authorization header; secret value is read from a protected file.",
                },
            }
        }
        if config.authentication_required
        else {},
        "securityRequirements": [{"schemes": {"agentcomBearer": {"list": []}}}] if config.authentication_required else [],
        "defaultInputModes": input_modes,
        "defaultOutputModes": output_modes,
        "skills": [
            {
                "id": skill.id,
                "name": skill.name,
                "description": skill.description,
                "tags": skill.tags,
                "inputModes": skill.input_modes,
                "outputModes": skill.output_modes,
                "securityRequirements": [{"schemes": {"agentcomBearer": {"list": []}}}] if config.authentication_required else [],
            }
            for skill in config.skills
        ],
        "signatures": [],
    }


def validate_agent_card(card: dict[str, Any]) -> None:
    Draft202012Validator(AGENT_CARD_SCHEMA).validate(card)
