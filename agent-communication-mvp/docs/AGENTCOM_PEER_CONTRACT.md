# AgentCom Peer Contract

This document defines the reusable AgentCom Peer onboarding contract for Phase 1.

## Compatibility Claim

AgentCom Peer targets A2A v1 Agent Card discovery semantics and the HTTP+JSON binding. Phase 1 does not claim production-grade A2A deployment readiness and does not describe v0.3 or a custom protocol as v1 compliant. The implemented claim is limited to:

- Standard Agent Card discovery at `GET /.well-known/agent-card.json`.
- Explicit `supportedInterfaces` entries with `protocolVersion: "1.0"` and `protocolBinding: "HTTP+JSON"`.
- Explicit skills, capabilities, security schemes, and security requirements.
- Runtime negotiation that rejects unsupported protocol versions and incompatible bindings with readable errors.
- A declared AgentCom extension for pairing approval.

Independent gate result:

- `a2a-sdk==1.1.2` parsed the generated Agent Card and selected the advertised `HTTP+JSON` interface with protocol version `1.0`.
- `a2a-sdk==1.1.2` completed `send_message` interoperability against `POST /message:send`, parsed the returned `SendMessageResponse`, and observed a terminal `TASK_STATE_COMPLETED` task.
- AgentCom routed SDK sends carry AgentCom peer routing fields in transport headers, not as nonstandard top-level A2A payload fields.
- The official `a2a-tck` HTTP+JSON MUST suite was run at commit `5996b79f9cefa6fc390980e383e358a66fb9e49e` against an ephemeral test-only SUT driver.
- The TCK process exited `0` with `overall_compatibility: 100.0%` and `must_compatibility: 100.0%`.

Therefore Phase 1 is a spec-shaped AgentCom peer foundation with official SDK message interoperability and passing applicable HTTP+JSON MUST TCK execution through a test-only scenario driver. This is not a claim that production identity proofing, signed cards, mTLS, or all optional transports are implemented.

## Generic Data Model

AgentCom is a general multi-node, multi-agent communication platform. The preserved Coordinator, Analytics, and Reviewer simulator is a local fixture only and does not define the peer architecture.

The generic model separates:

- Node / Environment: a machine, VPS, sandbox, or isolated environment running AgentCom Peer. One node may host one or many agents.
- Agent: a discoverable participant belonging to a node, with its own identity, Agent Card, capabilities, skills, tools, and endpoint.
- Connection: an approved relationship between two agent identities.
- Task / Message: routed according to destination identity, declared capability, policy, and approval.

Connexin, Endoglin, and TGF-B are example deployment identities only. They must remain configuration data. TGF-B may refer to a node or an agent, so configuration uses explicit `node_id` and `agent_id` fields to avoid ambiguity.

## Core A2A Behavior

Every peer exposes an Agent Card at:

```text
/.well-known/agent-card.json
```

The Agent Card includes:

- `supportedInterfaces`
- `version`
- `capabilities`
- `securitySchemes`
- `securityRequirements`
- `defaultInputModes`
- `defaultOutputModes`
- `skills`
- `signatures`

The runtime requires these request headers on protected protocol operations:

```text
A2A-Version: 1.0
A2A-Protocol-Binding: HTTP+JSON
Authorization: Bearer <secret read from protected file>
```

Credentials are never accepted inside A2A message payloads.

The current `POST /message:send` endpoint accepts official A2A `SendMessageRequest` JSON and returns an official `SendMessageResponse` containing a `Task`.

## AgentCom Pairing Extension

Pairing is an AgentCom extension, not core A2A behavior:

```text
urn:agentcom:extension:pairing:v1
```

Pairing requests must include:

```text
A2A-Extensions: urn:agentcom:extension:pairing:v1
```

The pairing state machine is:

```text
requested -> approved | rejected
```

Messages are routed only after the receiving peer has an approved incoming connection for the sending peer. Rejected or missing connections are default-denied.

## Native A2A Mode

Native mode means the peer advertises skills and receives A2A-style HTTP+JSON messages directly through the peer runtime. The Phase 1 reference driver is an in-process test driver and is not business logic.

## Future Adapter/Driver Mode

Drivers implement the typed `Driver` interface and sit behind the peer runtime. Future drivers may adapt messages into independent agent runtimes, tools, queues, or model calls. Two installations must differ only by configuration, identity, credentials, and driver selection.

## Real Agent Connector

AgentCom can route a configured skill through a generic Agent Connector. The connector is below the A2A/authentication/replay boundary: A2A requests are authenticated and approved by the Peer first, then normalized request text and non-secret context are passed to the configured backend.

The first supported backend is `openai-compatible`, implemented against an OpenAI-compatible Responses API shape:

- `POST <base_url>/responses`
- bearer API key read from a protected local file
- request body includes `model`, `input`, `max_output_tokens`, and `store: false`
- response text is read from `output_text` or compatible nested output content

Connector configuration is non-secret and explicit in `peer.json`:

```json
"agent_adapter": {
  "provider": "openai-compatible",
  "skill_id": "skill.real_agent",
  "model": "gpt-5-mini",
  "base_url": "https://api.openai.com/v1",
  "api_key_file": "/path/to/mode-0600/llm-api.key",
  "system_instruction": "Answer briefly.",
  "timeout_seconds": 30,
  "max_output_tokens": 128,
  "max_response_chars": 4000
}
```

The API key value must not appear in Agent Cards, A2A messages, manifests, stdout, stderr, audit records, or command-line arguments. The adapter emits only non-secret lifecycle audit events: `A2A_REQUEST_ACCEPTED`, `AGENT_ADAPTER_SELECTED`, `LLM_INVOCATION_STARTED`, `LLM_INVOCATION_COMPLETED`, and `A2A_RESPONSE_COMPLETED`.

## Implemented Security

Implemented in Phase 1:

- Bearer credentials in HTTP headers.
- Secret values read from protected files.
- Secret files rejected if group/other readable, writable, or executable.
- No credentials in message payloads.
- Persistent replay and idempotency protection using `message_id`, `nonce`, `idempotency_key`, and timestamp skew checks.
- Default-deny routing before driver execution.
- Redacted audit persistence.
- No shell execution, Docker socket access, privileged mode, host namespace use, public tunnels, or public ports.

## Deferred Security

Deferred and not claimed in Phase 1:

- Signed Agent Cards.
- Mutual TLS.
- Rotating credentials.
- Fine-grained authorization scopes.
- Non-repudiation signatures for messages.
- Production-grade remote identity proofing.

The Agent Card includes an empty `signatures` list to reserve the field without falsely claiming signed cards are implemented.

## Error Contract

Readable errors are returned for:

- `unreachable_peer`
- `unsupported_protocol_version`
- `incompatible_binding`
- `missing_or_invalid_authentication`
- `unapproved_connection`
- `replayed_message`
- `unsupported_skill`
