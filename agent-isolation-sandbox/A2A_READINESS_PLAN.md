# A2A Readiness Plan

## 1. Purpose

This plan describes how Connexin can later expose an Agent2Agent (A2A) interface without changing the current default architecture yet.

This is design-only. It does not implement `/a2a`, does not install dependencies, and does not change runtime code.

Current default architecture remains:

```text
external client -> gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

`gateway` remains the only public entrypoint. `message_bus`, `worker`, and `reviewer` remain internal.

## 2. A2A Spec Notes

The A2A specification defines:

- Agent discovery through an Agent Card.
- A standard way to declare capabilities, skills, endpoints, and authentication requirements.
- Message/task exchange using A2A operations such as `message/send`.
- Authentication at the HTTP transport layer, commonly using `Authorization: Bearer <token>`.

Verified sources:

- A2A protocol specification: https://github.com/a2aproject/A2A/blob/main/docs/specification.md
- Agent Card discovery path: `/.well-known/agent-card.json`
- HTTP examples use `Authorization: Bearer token`

## 3. Connexin Agent Card

Connexin should expose a public Agent Card from `gateway` at:

```text
GET /.well-known/agent-card.json
```

The Agent Card should describe Connexin as a ticket triage agent system, not as direct access to its internal services.

Proposed Agent Card fields:

```json
{
  "name": "Connexin",
  "description": "A Message Bus-mediated ticket triage agent with worker and reviewer roles.",
  "url": "https://<connexin-host>/a2a",
  "version": "0.1.0",
  "protocolVersion": "1.0.0",
  "defaultInputModes": ["application/json", "text/plain"],
  "defaultOutputModes": ["application/json"],
  "capabilities": {
    "streaming": false,
    "pushNotifications": false
  },
  "securitySchemes": {
    "BearerAuth": {
      "type": "http",
      "scheme": "bearer"
    }
  },
  "security": [
    {
      "BearerAuth": []
    }
  ],
  "skills": [
    {
      "id": "ticket_triage",
      "name": "Ticket Triage",
      "description": "Classifies a support ticket using a rule-based worker and reviewer approval flow.",
      "inputModes": ["application/json", "text/plain"],
      "outputModes": ["application/json"]
    }
  ]
}
```

Local development may use:

```text
http://localhost:18080/.well-known/agent-card.json
http://localhost:18080/a2a
```

Production should use HTTPS.

## 4. Exposed Capabilities

Connexin should expose only one initial A2A capability:

```text
ticket_triage
```

This maps to the existing verified workflow:

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

Initial capability behavior:

- Accept a simple ticket payload.
- Run the existing rule-based triage workflow.
- Return reviewed triage output.
- Preserve trace IDs, task IDs, Message Bus ledger events, and workflow metrics.

No other internal capabilities should be exposed through A2A yet.

## 5. Bearer Authentication

The future A2A endpoint must require:

```text
Authorization: Bearer <token>
```

Initial implementation should reuse the existing gateway auth pattern:

```text
CONNEXIN_GATEWAY_TOKEN
```

Rules:

- Do not hardcode tokens.
- Do not print token values.
- Missing token returns `401`.
- Wrong token returns `401`.
- Missing server-side token fails closed.
- Agent Card may be public, but `/a2a` must be protected.

Future production hardening may split the token into:

```text
CONNEXIN_GATEWAY_TOKEN
CONNEXIN_A2A_TOKEN
```

That split should require a separate approval step.

## 6. A2A Request Mapping

Future `/a2a` should accept A2A `message/send` requests and map them to the existing gateway workflow.

Proposed mapping:

```text
A2A client
  -> POST /a2a
  -> method: message/send
  -> skill: ticket_triage
  -> gateway /run-ticket-workflow internal handler
  -> message_bus
  -> worker
  -> message_bus
  -> reviewer
  -> message_bus
  -> gateway
  -> A2A task/message response
```

Example accepted input shape inside A2A message parts:

```json
{
  "title": "Login locked after password reset",
  "description": "User reports urgent login failure and a locked account.",
  "category": "account_access"
}
```

The A2A adapter should normalize text or JSON input into the current ticket payload:

```json
{
  "title": "string",
  "description": "string",
  "category": "string or null"
}
```

The A2A response should include:

- A completed task or message response.
- `trace_id`
- `task_id`
- reviewed ticket result
- explicit note that processing used the Message Bus path.

The initial A2A implementation should be synchronous only. Streaming, push notifications, task cancellation, task listing, and multi-turn flows should remain out of scope.

## 7. What Remains Blocked

A2A must not expose:

- `message_bus` directly.
- `worker` directly.
- `reviewer` directly.
- direct `worker -> reviewer` communication.
- benchmark-only direct route behavior.
- ledger dump access.
- metrics dump access.
- arbitrary message publishing.
- arbitrary route selection.
- arbitrary tool execution.
- Discord, Endoglin, TGF-B, or other integrations.

The only allowed initial A2A action should be:

```text
ticket_triage
```

through the existing Message Bus workflow.

## 8. Files That May Change Later

If A2A implementation is approved later, likely allowed files:

- `gateway/main.py`
- `verifier/a2a_validation.py`
- `README.md`
- `PROJECT_STATE.md`
- `NEXT_CHAT_HANDOFF_PROMPT.md`
- `ARCHITECTURE_DECISION_RECORD.md`

Possible only if explicitly approved:

- `.env.example` if a separate `CONNEXIN_A2A_TOKEN` is introduced.
- `docker-compose.yml` only for environment variable wiring, not networks or ports.
- `policies/agent_capabilities.json` only if new A2A-specific message types are added.

Files that should not change for the first A2A implementation:

- `message_bus/main.py`
- `agent_alpha/main.py`
- `agent_beta/main.py`
- Docker networks
- service names
- exposed ports
- hardening settings

## 9. Required Future Verifier

Future A2A implementation should add:

```text
verifier/a2a_validation.py
```

It should verify:

- Agent Card is reachable.
- Agent Card declares Connexin identity, `ticket_triage` skill, and Bearer auth.
- `/a2a` rejects missing token.
- `/a2a` rejects wrong token.
- `/a2a` accepts valid Bearer token.
- A2A `message/send` maps to the ticket workflow.
- final result contains reviewed ticket output.
- ledger contains `ticket_triage_request`, `ticket_triage_draft`, and `ticket_triage_result`.
- direct `worker -> reviewer` remains blocked.
- `verifier/run_all.py` still returns overall PASS.

## 10. Decision

Connexin is ready to design an A2A gateway adapter, but A2A should not be implemented yet without explicit approval.

The safest first implementation later is:

1. Public Agent Card at `/.well-known/agent-card.json`.
2. Protected `/a2a` endpoint on `gateway`.
3. Support only `message/send`.
4. Support only `ticket_triage`.
5. Reuse Bearer-token auth.
6. Map A2A requests to the existing Message Bus-mediated ticket workflow.

Message Bus remains the verified default baseline.
