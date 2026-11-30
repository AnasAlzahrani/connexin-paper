# Connexin A2A Integration Guide

## 1. Endpoints

Connexin exposes one public discovery endpoint and one authenticated A2A endpoint through `gateway`.

Agent Card:

```text
GET http://localhost:18080/.well-known/agent-card.json
```

A2A endpoint:

```text
POST http://localhost:18080/a2a
```

For deployment, replace `localhost:18080` with the public Connexin gateway host and use HTTPS.

## 2. Authentication

`/a2a` requires:

```text
Authorization: Bearer <token>
```

The token is configured on Connexin with:

```text
CONNEXIN_GATEWAY_TOKEN
```

Do not hardcode or print real token values.

Example:

```sh
curl -s http://localhost:18080/a2a \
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

## 3. Agent Card

Endoglin/TGF-B should discover Connexin capabilities from:

```text
http://localhost:18080/.well-known/agent-card.json
```

The Agent Card declares:

- Connexin identity
- A2A endpoint URL
- Bearer authentication
- one exposed skill: `ticket_triage`
- no streaming
- no push notifications

## 4. Supported Capability

Only this skill is exposed:

```text
ticket_triage
```

No other Connexin internal capability is exposed through A2A.

## 5. Request Shape

Connexin supports a minimal A2A-style `message/send` request:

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
            "title": "Login locked after password reset",
            "description": "User reports urgent login failure and a locked account.",
            "category": "account_access"
          }
        }
      ]
    }
  }
}
```

Connexin also accepts text input in a message part, but JSON input is preferred.

## 6. Response Shape

Successful response:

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

## 7. Internal Connexin Flow

A2A requests do not bypass the sandbox architecture.

The A2A request maps to the existing ticket workflow:

```text
Endoglin/TGF-B
  -> gateway /a2a
  -> message_bus
  -> worker
  -> message_bus
  -> reviewer
  -> message_bus
  -> gateway
  -> A2A response
```

## 8. What Remains Internal

These services remain internal and are not exposed to Endoglin/TGF-B:

- `message_bus`
- `worker`
- `reviewer`

Blocked behavior:

- direct `worker -> reviewer` communication
- arbitrary Message Bus publish
- ledger dump access
- metrics dump access
- direct access to worker or reviewer
- Discord integration
- MCP integration
- streaming
- push notifications
- task cancellation
- task listing
- multi-turn A2A flows

## 9. Validation

Run:

```sh
python3 verifier/a2a_validation.py
```

The verifier checks:

- Agent Card is public
- Bearer auth is declared
- `/a2a` rejects missing or wrong token
- `/a2a` accepts a valid token
- `message/send` runs the ticket workflow
- ledger contains the expected ticket workflow events
- direct `worker -> reviewer` remains blocked
- token values are not printed

## 10. Endoglin-Side CLI Wrapper

For live testing, Endoglin can use the CLI wrapper:

```text
scripts/connexin_client.py
```

Recommended meeting command:

```sh
python3 connexin_client.py demo
```

The wrapper simplifies A2A testing by hiding the manual `curl`, URL, header, and JSON details. It checks Connexin discovery and sends a sample authenticated `message/send` request for `ticket_triage`.

This client is not a new Connexin runtime feature. It is only an Endoglin-side wrapper over Connexin's existing public gateway endpoints.

Connexin still exposes only:

```text
GET /.well-known/agent-card.json
POST /a2a
```

`message_bus`, `worker`, and `reviewer` remain internal.
