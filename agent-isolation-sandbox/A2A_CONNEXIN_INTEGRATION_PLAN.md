# Connexin A2A Integration Plan: Phase 2A Read-Only Assessment

## Purpose

This document assesses how the real Connexin `worker` and `reviewer` roles could participate in the local A2A experiment without modifying or replacing the verified baseline architecture.

This is a planning document only. Phase 2A does not implement integration.

## Current Baseline Architecture

The current verified baseline remains:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

Services:

- `gateway`: only public baseline entrypoint on host port `18080`.
- `message_bus`: internal policy and ledger mediator.
- `worker`: internal role service on `alpha_net`.
- `reviewer`: internal role service on `beta_net`.

Docker networks:

- `gateway_net`: `gateway` + `message_bus`
- `alpha_net`: `worker` + `message_bus`
- `beta_net`: `reviewer` + `message_bus`

The `worker` and `reviewer` do not share a Docker network. The Message Bus is the only approved baseline communication bridge.

## Exact Current Message Flow

### Gateway Test Flow

`POST /run-test` on `gateway`:

1. `gateway` creates `trace_id` and `task_id`.
2. `gateway` publishes to `message_bus`:

```json
{
  "sender": "gateway",
  "receiver": "worker",
  "message_type": "test_message"
}
```

3. `message_bus` validates policy from `policies/agent_capabilities.json`.
4. If allowed, `message_bus` stores the message in memory and appends a delivered ledger event.
5. `gateway` returns the publish result.

### Ticket Workflow

`POST /run-ticket-workflow` on `gateway`:

1. `gateway` accepts:

```json
{
  "title": "string",
  "description": "string",
  "category": "string or null"
}
```

2. `gateway` creates `trace_id` and `task_id`.
3. `gateway` publishes:

```json
{
  "sender": "gateway",
  "receiver": "worker",
  "message_type": "ticket_triage_request",
  "payload": {
    "ticket": {
      "title": "string",
      "description": "string",
      "category": "string or null"
    }
  }
}
```

4. `worker` polls `GET /messages/worker`.
5. `worker` processes `ticket_triage_request`.
6. `worker` publishes:

```json
{
  "sender": "worker",
  "receiver": "reviewer",
  "message_type": "ticket_triage_draft",
  "payload": {
    "ticket": {},
    "triage": {
      "priority": "low | medium | high",
      "suggested_action": "string",
      "rationale": "string"
    }
  }
}
```

7. `worker` acks the original `ticket_triage_request`.
8. `reviewer` polls `GET /messages/reviewer`.
9. `reviewer` processes `ticket_triage_draft`.
10. `reviewer` publishes:

```json
{
  "sender": "reviewer",
  "receiver": "gateway",
  "message_type": "ticket_triage_result",
  "payload": {
    "ticket": {
      "title": "string or null",
      "category": "string or null"
    },
    "result": {
      "status": "approved | adjusted",
      "priority": "low | medium | high",
      "recommended_action": "string",
      "notes": "string"
    }
  }
}
```

11. `reviewer` acks the `ticket_triage_draft`.
12. `gateway` polls `GET /messages/gateway` for the matching `ticket_triage_result`.
13. `gateway` acks the result.
14. `gateway` returns:

```json
{
  "trace_id": "uuid",
  "task_id": "uuid",
  "status": "completed",
  "workflow": "ticket_triage",
  "result": {},
  "message_bus_path": [
    "gateway->message_bus->worker",
    "worker->message_bus->reviewer",
    "reviewer->message_bus->gateway"
  ]
}
```

### Gateway A2A Flow

`POST /a2a` on `gateway`:

1. Requires `Authorization: Bearer <token>`.
2. Supports only:

```json
{
  "method": "message/send",
  "skill": "ticket_triage"
}
```

3. Normalizes JSON or text input into the same `TicketPayload`.
4. Calls the same internal `execute_ticket_workflow()` function used by `/run-ticket-workflow`.
5. Returns an A2A-style completed response with `trace_id`, `task_id`, reviewed result, and Message Bus path.

## Trace ID And Task ID Handling

Current trace/task ownership:

- Created by `gateway` inside `execute_ticket_workflow()` and `/run-test`.
- Passed to `message_bus` in every `POST /publish`.
- Stored on each in-memory message object.
- Written to every delivered, denied, and ack ledger event.
- Forwarded by `worker` from the inbound message to the `ticket_triage_draft`.
- Forwarded by `reviewer` from the inbound draft to the `ticket_triage_result`.
- Used by `gateway` to select the correct final result from `GET /messages/gateway`.
- Returned to external callers by `/run-ticket-workflow` and `/a2a`.

Ack behavior:

- `POST /ack` requires matching `trace_id`, `task_id`, `agent`, and `message_id`.
- The Message Bus writes ack ledger events using canonical message metadata, not untrusted request metadata.

## Real Worker/Reviewer Schemas

There are no separate schema files. The active schemas are code-level JSON shapes.

### Worker Input

Worker consumes messages from:

```text
GET http://message_bus:8080/messages/worker
```

Required message shape:

```json
{
  "message_id": "uuid",
  "trace_id": "uuid",
  "task_id": "uuid",
  "sender": "gateway",
  "receiver": "worker",
  "message_type": "ticket_triage_request",
  "payload": {
    "ticket": {
      "title": "string",
      "description": "string",
      "category": "string or null"
    }
  },
  "sent_at": "iso timestamp",
  "acked": false
}
```

### Worker Output

Worker publishes:

```json
{
  "trace_id": "same trace_id",
  "task_id": "same task_id",
  "sender": "worker",
  "receiver": "reviewer",
  "message_type": "ticket_triage_draft",
  "payload": {
    "ticket": {},
    "triage": {
      "priority": "low | medium | high",
      "suggested_action": "string",
      "rationale": "string"
    }
  }
}
```

### Reviewer Input

Reviewer consumes messages from:

```text
GET http://message_bus:8080/messages/reviewer
```

Required message shape:

```json
{
  "message_id": "uuid",
  "trace_id": "uuid",
  "task_id": "uuid",
  "sender": "worker",
  "receiver": "reviewer",
  "message_type": "ticket_triage_draft",
  "payload": {
    "ticket": {},
    "triage": {}
  },
  "sent_at": "iso timestamp",
  "acked": false
}
```

### Reviewer Output

Reviewer publishes:

```json
{
  "trace_id": "same trace_id",
  "task_id": "same task_id",
  "sender": "reviewer",
  "receiver": "gateway",
  "message_type": "ticket_triage_result",
  "payload": {
    "ticket": {
      "title": "string or null",
      "category": "string or null"
    },
    "result": {
      "status": "approved | adjusted",
      "priority": "low | medium | high",
      "recommended_action": "string",
      "notes": "string"
    }
  }
}
```

## Correct Integration Boundary

The integration boundary must be the existing Gateway A2A interface only.

Allowed baseline entrypoints:

```text
GET  http://<gateway-host>:18080/.well-known/agent-card.json
POST http://<gateway-host>:18080/a2a
```

Forbidden integration paths:

- no direct connection to `message_bus`
- no direct `POST /publish`
- no direct `GET /messages/{agent}`
- no direct `POST /ack`
- no use of the `gateway` Message Bus identity by an edge proxy or external peer
- no direct Docker service-name communication to `gateway`, `message_bus`, `worker`, or `reviewer`
- no edge-created Message Bus workflow messages
- no edge-created or edge-consumed baseline ledger messages

The real integration flow must remain:

```text
external test peer
-> isolated local transport
-> gateway /a2a on host port 18080
-> message_bus
-> real worker
-> message_bus
-> real reviewer
-> message_bus
-> gateway
-> response
```

The Gateway remains the owner of `trace_id` and `task_id`. The current Gateway does not explicitly support caller-supplied trace/task IDs for `/a2a`, so Phase 2B must not require equality with caller-supplied IDs. Instead, acceptance must prove that the IDs returned by Gateway exactly match the IDs recorded across the Message Bus messages and ledger events for all workflow stages.

## Boundary Option Assessment

### Option 1: Direct Routing Through Local Isolated Transport To Gateway:18080

Description:

- Keep the local two-device simulation model.
- Add an experimental external test peer that reaches only the Gateway host entrypoint through the local isolated transport.
- The peer fetches the Agent Card and sends authenticated A2A requests to `gateway:18080` from outside the baseline Docker networks.
- The peer never reaches `message_bus`, `worker`, or `reviewer`.

Pros:

- Least invasive.
- Uses the Gateway exactly as documented.
- Does not create any new Message Bus identities.
- Does not modify baseline policy semantics.
- Keeps trace/task ownership in Gateway.
- Proves the real Connexin workflow through the same public A2A surface used by external callers.

Cons:

- It tests Connexin as one exposed A2A agent, not direct per-role A2A participation by the internal worker/reviewer.
- It depends on the host-published Gateway port remaining available.

Assessment: recommended first.

### Option 2: Minimal Stateless HTTP Edge Proxy

Description:

- Add a minimal experimental edge proxy only if the isolated local transport cannot directly route to host port `18080`.
- The proxy forwards only:
  - `GET /.well-known/agent-card.json`
  - `POST /a2a`
- The proxy forwards to the Gateway host entrypoint and does not attach to any baseline Docker network.

Required proxy constraints:

- no Message Bus access
- no baseline Docker network attachment
- no workflow message creation
- no A2A-to-Message-Bus translation
- no queue
- no persistence
- no Authorization value logging
- no payload logging
- allowlist only Agent Card and `/a2a`

Pros:

- Preserves the Gateway-only boundary.
- Can bridge an experimental isolated network to the host-published Gateway port without exposing internals.

Cons:

- Adds a component, so direct routing is simpler if it works.

Assessment: acceptable only if direct routing through the local transport is blocked.

### Option 3: Sidecars Beside Real Worker/Reviewer

Assessment: not recommended for Phase 2B.

Reason:

- Sidecars near real worker/reviewer risk confusing the verified isolation boundary.
- They may imply new paths around the Message Bus.
- The current real worker/reviewer services do not expose A2A endpoints; their supported interface is the Message Bus.

### Option 4: Separate Experimental Copies Of Real Services

Assessment: not recommended for Phase 2B.

Reason:

- Copies can drift from the real baseline.
- They do not prove the running baseline Gateway/Message Bus/worker/reviewer workflow.
- They duplicate behavior instead of testing the documented public A2A interface.

## Least Invasive Recommendation

Use direct routing through the local isolated transport to the existing Gateway A2A endpoint on host port `18080`.

If direct routing from the isolated experiment to host port `18080` is not possible, use a minimal stateless HTTP edge proxy with the strict constraints above.

Reason:

- The existing Gateway already exposes an Agent Card and authenticated `POST /a2a`.
- The Gateway already owns workflow creation, trace/task creation, ticket normalization, and response assembly.
- The Message Bus remains internal.
- The real worker/reviewer continue participating through the Message Bus exactly as designed.
- No edge component needs to impersonate `gateway`.
- No experimental container needs Message Bus access.

## Phase 2B Candidate File Changes

Allowed new files should be limited to experimental files, for example:

- `docker-compose.a2a-connexin-integration.yml`
- `a2a_connexin_edge/Dockerfile` only if an edge proxy is required
- `a2a_connexin_edge/edge_proxy.py` only if an edge proxy is required
- `verifier/a2a_connexin_integration_validation.py`
- `A2A_CONNEXIN_INTEGRATION.md`
- `.env.a2a.connexin.example`
- private `.env.a2a.connexin` with mode `600`

Possible optional documentation updates:

- `PROJECT_STATE.md`
- `NEXT_CHAT_HANDOFF_PROMPT.md`

Files that should remain unchanged in Phase 2B unless explicitly approved:

- `docker-compose.yml`
- `gateway/main.py`
- `message_bus/main.py`
- `agent_alpha/main.py`
- `agent_beta/main.py`
- `policies/agent_capabilities.json`
- existing baseline verifiers

## Rollback Strategy

Rollback should be simple:

```sh
docker compose \
  --env-file .env.a2a.connexin \
  -f docker-compose.a2a-connexin-integration.yml \
  down
```

The rollback must not stop or rebuild the baseline stack.

No baseline files should need to be reverted if Phase 2B follows the Gateway-only boundary.

## Acceptance Tests For Phase 2B

Baseline preservation:

- `python3 verifier/run_all.py` returns `overall PASS` before integration startup.
- `python3 verifier/run_all.py` returns `overall PASS` after integration validation.

Integration validation:

- the experimental integration starts in a separate Compose project.
- no baseline service files are modified.
- no baseline Docker networks are modified.
- no experimental component attaches to `gateway_net`, `alpha_net`, or `beta_net`.
- no experimental component reaches `message_bus`, `worker`, or `reviewer` directly.
- no experimental component publishes to or consumes from the Message Bus.
- no experimental component uses the `gateway` Message Bus identity.
- Agent Card is reachable only through the experimental local transport to:
  - `GET /.well-known/agent-card.json`
- A2A calls are sent only through the experimental local transport to:
  - `POST /a2a`
- missing/wrong Bearer tokens return `401`.
- valid A2A request returns `status: completed`.
- Gateway response includes `trace_id` and `task_id`.
- Gateway response IDs exactly equal the IDs in the matching Message Bus ledger events.
- Gateway response IDs exactly equal the IDs used by:
  - `gateway -> worker: ticket_triage_request`
  - `worker -> reviewer: ticket_triage_draft`
  - `reviewer -> gateway: ticket_triage_result`
- ledger contains exactly the expected baseline identities:
  - `gateway -> worker: ticket_triage_request`
  - `worker -> reviewer: ticket_triage_draft`
  - `reviewer -> gateway: ticket_triage_result`
- no ambiguous alternate identity is allowed for baseline ledger events.
- direct worker -> reviewer Docker connectivity remains blocked.
- direct reviewer -> worker Docker connectivity remains blocked.
- direct experimental peer -> `message_bus` is blocked.
- direct experimental peer -> `worker` is blocked.
- direct experimental peer -> `reviewer` is blocked.
- Message Bus metrics continue to count delivered and denied messages.
- no token values appear in logs, reports, or docs.

Security validation:

- experimental containers run non-root.
- no privileged mode.
- `cap_drop: ALL`.
- `no-new-privileges:true`.
- read-only filesystem.
- `/tmp` tmpfs.
- CPU, memory, and PID limits.
- no Docker socket mount.
- no sensitive host mounts.

## Exact Experimental Network Requirement For Phase 2B

The Phase 2B experiment should use a separate Compose project and separate experimental networks. A safe pattern is:

```text
external_peer_net
  - external_test_peer
  - optional edge_proxy

host gateway boundary
  - http://host.docker.internal:18080
  - or an explicitly documented host-gateway mapping
```

If an edge proxy is required:

```text
external_test_peer
-> external_peer_net
-> edge_proxy
-> host-published gateway:18080
-> gateway /a2a
```

The edge proxy must not join:

- `gateway_net`
- `alpha_net`
- `beta_net`

The verifier must prove there is no direct path from the experimental peer or edge proxy to:

- `message_bus`
- `worker`
- `reviewer`

The only permitted baseline access path is the documented Gateway host interface on port `18080`.

## Important Design Constraint For Phase 2B

The current policy registry only allows:

```text
gateway -> worker
worker -> reviewer
reviewer -> gateway
```

Because Phase 2B should not modify baseline policies, the experiment must not introduce new Message Bus identities. The Gateway must remain the only component that starts the workflow inside the Message Bus. The ledger expectations must use the current identities exactly:

```text
gateway -> worker
worker -> reviewer
reviewer -> gateway
```

## Baseline Verification Result

Phase 2A requires:

```sh
python3 verifier/run_all.py
```

Result recorded after this assessment:

```text
connectivity: PASS
isolation: PASS
metrics_report: PASS
overall: PASS
```

## Decision

Phase 2A recommends direct routing through the local isolated transport to the existing Gateway A2A endpoint on host port `18080`.

If direct routing is not possible, Phase 2A allows a minimal stateless HTTP edge proxy, but only under the strict constraints in this plan.

Do not implement Phase 2B until explicitly approved.
