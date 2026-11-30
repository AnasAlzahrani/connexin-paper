from __future__ import annotations


A2A_PROTOCOL_VERSION = "1.0"
A2A_PROTOCOL_BINDING = "HTTP+JSON"
A2A_VERSION_HEADER = "A2A-Version"
A2A_BINDING_HEADER = "A2A-Protocol-Binding"
PAIRING_EXTENSION_URI = "urn:agentcom:extension:pairing:v1"
RUNTIME_METADATA_EXTENSION_URI = "urn:agentcom:extension:runtime-metadata:v1"
WELL_KNOWN_AGENT_CARD = "/.well-known/agent-card.json"

PAIRING_STATES = ("requested", "approved", "rejected", "disconnected")
MESSAGE_LIFECYCLE = ("sent", "routed", "delivered", "received", "processing", "responded", "failed", "rejected")
TERMINAL_MESSAGE_STATES = ("responded", "failed", "rejected")
