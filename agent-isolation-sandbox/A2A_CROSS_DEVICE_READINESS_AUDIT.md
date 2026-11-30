# A2A Cross-Device Readiness Audit

## Purpose

This is a read-only Phase 3A audit of Connexin's current A2A-facing gateway before any real cross-device integration.

No fixes were applied. Baseline containers, experimental containers, Docker Compose files, Tailscale configuration, and verifier behavior were not modified or restarted.

## 1. Real Connexin Agent Card

Observed from:

```text
GET http://localhost:18080/.well-known/agent-card.json
```

Reported fields:

```json
{
  "name": "Connexin",
  "url": "http://localhost:18080/a2a",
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
  "security": [{"BearerAuth": []}],
  "skills": [
    {
      "id": "ticket_triage",
      "name": "Ticket Triage",
      "inputModes": ["application/json", "text/plain"],
      "outputModes": ["application/json"]
    }
  ]
}
```

Summary:

- Advertised URL: `http://localhost:18080/a2a`
- Protocol version: `1.0.0`
- Supported interfaces: public Agent Card plus authenticated `POST /a2a`
- Security scheme: HTTP Bearer auth
- Skills: `ticket_triage` only
- Capabilities: no streaming, no push notifications

## 2. Actual `/a2a` Implementation

Source inspected: `gateway/main.py`.

Actual HTTP interface:

- Path: `POST /a2a`
- Authentication: required `Authorization: Bearer <token>`
- Server token source: `CONNEXIN_GATEWAY_TOKEN`
- Missing or wrong token: HTTP `401`
- Missing server-side token: fail closed with HTTP `401`
- Expected content: JSON request body parsed by FastAPI/Pydantic
- Raw `text/plain` request bodies are not implemented as direct `/a2a` payloads

Accepted request envelope:

```json
{
  "id": "optional caller id",
  "method": "message/send",
  "skill": "ticket_triage",
  "metadata": {},
  "params": {
    "metadata": {
      "skill": "ticket_triage"
    },
    "message": {
      "parts": [
        {
          "kind": "data",
          "data": {
            "title": "...",
            "description": "...",
            "category": "..."
          }
        }
      ]
    }
  }
}
```

Supported method names:

- Supported: `message/send`
- Unsupported examples return HTTP `400` with `unsupported_a2a_method`

Supported skill:

- Supported: `ticket_triage`
- Unsupported skill returns HTTP `400` with `unsupported_a2a_skill`

Response envelope on success:

```json
{
  "id": "caller id if supplied",
  "status": "completed",
  "method": "message/send",
  "skill": "ticket_triage",
  "trace_id": "...",
  "task_id": "...",
  "result": {},
  "message_bus_path": [
    "gateway->message_bus->worker",
    "worker->message_bus->reviewer",
    "reviewer->message_bus->gateway"
  ],
  "note": "Connexin processed this A2A request through the internal Message Bus workflow."
}
```

Task states:

- Implemented success state: `completed`
- Implemented timeout detail: `status: timeout` in HTTP `504` detail
- No observed pending/running/cancelled task lifecycle
- No task listing, task lookup, cancellation, resume, or multi-turn state model

Error handling observed:

- Missing token: HTTP `401`, `reason: unauthorized`
- Wrong token: HTTP `401`, `reason: unauthorized`
- Unsupported method with valid auth: HTTP `400`, `reason: unsupported_a2a_method`
- Unsupported skill with valid auth: HTTP `400`, `reason: unsupported_a2a_skill`
- Invalid ticket payload with valid auth: HTTP `400`, `reason: invalid_ticket_payload`
- Message Bus unreachable path exists in source as HTTP `502`
- Workflow timeout path exists in source as HTTP `504`

Streaming and push support:

- Agent Card says `streaming: false`
- Agent Card says `pushNotifications: false`
- No streaming endpoint is implemented
- No push notification endpoint is implemented

## 3. Agent Card vs Implementation Mismatches

The current implementation is best described as a minimal A2A-compatible adapter for `ticket_triage`, not full A2A 1.0 compliance.

Mismatches and readiness issues:

1. Advertised URL is `http://localhost:18080/a2a`.
   - This is valid only for local testing on the Connexin host.
   - A remote peer would interpret `localhost` as itself, not Connexin.
   - Cross-device readiness requires a configurable externally reachable URL.

2. `protocolVersion` advertises `1.0.0`.
   - The implementation supports only a small `message/send` subset.
   - There is no evidence of full A2A 1.0 task lifecycle, streaming, push, cancellation, task listing, or multi-turn behavior.

3. Agent Card declares `text/plain` input mode.
   - The `/a2a` HTTP endpoint itself expects a JSON request envelope.
   - Text can be accepted only inside a JSON A2A-style message part.
   - Raw `text/plain` POST to `/a2a` is not implemented.

4. Agent Card declares Bearer auth correctly.
   - Actual `/a2a` enforces Bearer auth and fails closed if server token is missing.
   - This claim matches implementation.

5. Agent Card declares no streaming and no push.
   - Actual implementation also has no streaming or push.
   - This claim matches implementation.

6. Response format is A2A-style but minimal.
   - It returns `status: completed`, `trace_id`, `task_id`, and workflow result.
   - It does not return a full general-purpose A2A task object.

## 4. Can the Advertised URL Be Changed by Environment Variable?

Current answer: no.

Evidence:

- `gateway/main.py` hardcodes:

```text
"url": "http://localhost:18080/a2a"
```

- `docker-compose.yml` wires `.env` into `gateway`, but no public A2A URL variable is used.
- `.env.example` currently exposes only:

```text
CONNEXIN_GATEWAY_TOKEN=<set-a-strong-local-token>
```

Smallest safe correction later:

- Add a non-secret environment variable such as `CONNEXIN_A2A_PUBLIC_URL`.
- Keep a safe local default for development.
- Use that value only in the Agent Card `url`.
- Do not change Message Bus routing or internal workflow behavior.

## 5. Read-Only Network Checks

Connexin host Tailscale IPv4:

```text
100.77.94.95
```

Tailscale status:

- `tailscale status` returned the local Connexin node and other tailnet peers.
- No login, reauthentication, key creation, ACL change, or peer connectivity test was performed.
- This audit did not contact any external device.

Host port `18080`:

- `docker compose ps` shows:

```text
gateway  Up  0.0.0.0:18080->8080/tcp, [::]:18080->8080/tcp
```

- `ss -ltnp` shows port `18080` bound by `docker-proxy` on:

```text
0.0.0.0:18080
[::]:18080
```

Readiness implication:

- The gateway is reachable on all host interfaces, not only the Tailscale interface.
- For cross-device use, this should be deliberately restricted or fronted by an approved secure network boundary before relying on it for sensitive traffic.

## 6. Information Required From the Doctor

Before real cross-device integration, Connexin needs these non-secret facts from the doctor or the Endoglin owner:

- Actual Endoglin device identity
- Endoglin Tailscale IP or MagicDNS name
- Endoglin Agent Card URL
- Endoglin A2A port
- Endoglin protocol version and HTTP binding
- Endoglin authentication scheme
- Which skills Endoglin exposes or expects Connexin to expose
- Tailnet ACL approval for the exact Connexin-to-Endoglin and Endoglin-to-Connexin paths
- Whether terminal-side approval is supported, and whether it is local operator approval or protocol-level authorization
- Expected request and response schemas for the first harmless integration task
- Token exchange procedure that does not expose secrets in chat, logs, or source

## 7. Smallest Safe Connexin Corrections Required Later

Do not apply these until separately approved.

Recommended minimum corrections:

1. Make Agent Card URL configurable.
   - Add `CONNEXIN_A2A_PUBLIC_URL`.
   - Avoid advertising `localhost` for cross-device use.

2. Clarify compliance language.
   - Document Connexin as a minimal A2A-compatible adapter for `message/send` and `ticket_triage`.
   - Do not claim full A2A 1.0 compliance.

3. Fix input mode claims.
   - Either remove raw `text/plain` from Agent Card input modes or implement and validate raw text handling explicitly.

4. Restrict network exposure.
   - Current host binding is all interfaces.
   - Prefer binding or firewalling to the approved Tailscale path before sensitive external use.

5. Add a cross-device readiness verifier.
   - Verify Agent Card URL is not localhost when cross-device mode is enabled.
   - Verify `/a2a` rejects missing/wrong tokens.
   - Verify no baseline internals are exposed.
   - Verify port exposure matches approved bind/ACL rules.

6. Preserve baseline architecture.
   - Gateway remains the only public entrypoint.
   - Message Bus remains internal.
   - Worker and reviewer remain internal.
   - Direct worker-to-reviewer communication remains blocked.

## 8. Baseline Verification

Command run:

```sh
python3 verifier/run_all.py
```

Result:

```json
{
  "connectivity": "PASS",
  "isolation": "PASS",
  "metrics_report": "PASS",
  "overall": "PASS"
}
```

## 9. Final Readiness Decision

Current decision:

```text
NOT READY FOR CROSS-DEVICE A2A WITHOUT CORRECTIONS
```

Reason:

- The existing Connexin gateway is healthy and the baseline verifier is PASS.
- The `/a2a` endpoint is authenticated and supports the current `ticket_triage` workflow.
- However, the Agent Card advertises `localhost`, the gateway port is bound on all host interfaces, and the implementation is only a minimal A2A-compatible subset while advertising protocol version `1.0.0`.

Connexin is ready for local controlled testing, but cross-device use should wait for the small approved corrections above.
