# Endoglin-to-Connexin Integration Test

## 1. Purpose

This package tests external Endoglin -> Connexin A2A communication through Connexin's existing authenticated gateway endpoint.

The test proves that Endoglin can discover Connexin, authenticate to Connexin, send a `ticket_triage` request, and receive a reviewed result while Connexin internally preserves the Message Bus workflow.

No runtime behavior, Docker Compose, Docker networks, services, agents, Discord integration, MCP, NATS, or mTLS are added by this package.

## 2. Agent Card URL

Use:

```text
http://<connexin-host>:18080/.well-known/agent-card.json
```

Local default:

```text
http://localhost:18080/.well-known/agent-card.json
```

## 3. A2A URL

Use:

```text
http://<connexin-host>:18080/a2a
```

Local default:

```text
http://localhost:18080/a2a
```

## 4. Required Auth

Connexin `/a2a` requires:

```text
Authorization: Bearer <token>
```

The token is provided through:

```text
CONNEXIN_GATEWAY_TOKEN
```

Do not print, hardcode, or commit real token values.

## 5. Recommended Test Method: Connexin CLI Client

The preferred live test is now the Endoglin-side Connexin CLI client:

```sh
python3 connexin_client.py demo
```

The `demo` command:

- checks `/health`
- fetches `/.well-known/agent-card.json`
- sends an authenticated A2A `message/send`
- runs `ticket_triage`
- prints status, `trace_id`, `task_id`, reviewed result, and Message Bus path

This keeps the meeting flow short and avoids manually typing the URL, auth header, and JSON request body.

The CLI wrapper is documented in:

```text
ENDOGLIN_CONNEXIN_CLIENT_GUIDE.md
```

## 6. Fallback Manual Method: Curl

```sh
curl -s "http://<connexin-host>:18080/a2a" \
  -H "Authorization: Bearer $CONNEXIN_GATEWAY_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "id": "endoglin-ticket-001",
    "method": "message/send",
    "params": {
      "metadata": {
        "skill": "ticket_triage"
      },
      "message": {
        "parts": [
          {
            "kind": "data",
            "data": {
              "title": "Login locked after password reset",
              "description": "User reports urgent login failure and a locked account.",
              "category": "account_access"
            }
          }
        ]
      }
    }
  }'
```

## 7. Example `message/send` JSON

```json
{
  "id": "endoglin-ticket-001",
  "method": "message/send",
  "params": {
    "metadata": {
      "skill": "ticket_triage"
    },
    "message": {
      "parts": [
        {
          "kind": "data",
          "data": {
            "title": "Payment issue blocks checkout",
            "description": "Customer reports urgent payment failure and checkout is down.",
            "category": "billing"
          }
        }
      ]
    }
  }
}
```

## 8. Expected Response Shape

```json
{
  "id": "endoglin-ticket-001",
  "status": "completed",
  "method": "message/send",
  "skill": "ticket_triage",
  "trace_id": "...",
  "task_id": "...",
  "result": {
    "ticket": {
      "title": "...",
      "category": "..."
    },
    "result": {
      "status": "approved",
      "priority": "high",
      "recommended_action": "...",
      "notes": "..."
    }
  },
  "message_bus_path": [
    "gateway->message_bus->worker",
    "worker->message_bus->reviewer",
    "reviewer->message_bus->gateway"
  ],
  "note": "Connexin processed this A2A request through the internal Message Bus workflow."
}
```

## 9. Security Boundaries

The integration exposes only Connexin's public gateway.

Still not exposed:

- `message_bus`
- `worker`
- `reviewer`
- container filesystem
- ledger files
- secrets
- gateway credentials
- arbitrary Message Bus publish
- direct `worker -> reviewer` communication

Connexin still processes A2A requests internally through:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

## 10. Questions for the Supervisor

- Should Endoglin be the coordinator for cross-agent calls?
- Should access use a Tailscale IP or a stable hostname?
- Where should the Connexin gateway token be exchanged securely?
- What first harmless task should be used for live testing?

## 11. Success Criteria

The Endoglin -> Connexin test succeeds when:

- Endoglin can read Connexin's Agent Card.
- Endoglin can `POST /a2a` with a valid Bearer token.
- Connexin returns a reviewed ticket triage result.
- Connexin ledger records the workflow trace.
- Direct `worker -> reviewer` communication remains blocked.

## 12. Local Test Client

Run:

```sh
python3 scripts/test_connexin_a2a_client.py
```

Optional environment variables:

```text
CONNEXIN_AGENT_CARD_URL=http://<connexin-host>:18080/.well-known/agent-card.json
CONNEXIN_A2A_URL=http://<connexin-host>:18080/a2a
CONNEXIN_GATEWAY_TOKEN is required and must be provided securely.
```

The client prints status, `trace_id`, `task_id`, and a result summary. It does not print token values.
