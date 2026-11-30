# Connexin External A2A Edge

## Purpose

Phase 3B-A adds a separate standards-based external A2A edge for local protocol conformance testing. It does not replace the verified Connexin baseline and does not expose Connexin externally.

The baseline path remains unchanged:

```text
gateway -> message_bus -> worker -> reviewer -> gateway
```

The external edge path tested in this phase is:

```text
official SDK conformance peer
  -> a2a_external_edge
  -> existing Connexin Gateway /a2a on host port 18080
  -> message_bus
  -> worker
  -> message_bus
  -> reviewer
  -> message_bus
  -> Gateway response
  -> a2a_external_edge
  -> official SDK conformance peer
```

## Topology

Created as a separate Compose project:

```text
connexin-a2a-external-edge
```

Services:

- `a2a_external_edge`: official SDK FastAPI server for inbound A2A.
- `a2a_conformance_peer`: official SDK client container for local conformance tests.

Network:

- `a2a_external_edge_net`: isolated experimental bridge network.

The edge is not attached to `gateway_net`, `alpha_net`, or `beta_net`. It does not connect directly to `message_bus`, `worker`, or `reviewer`.

No host ports are published. The edge is reachable only from the conformance peer inside the experimental network.

## SDK And Protocol Versions

Pinned direct dependencies:

```text
a2a-sdk[fastapi]==1.1.1
httpx==0.28.1
uvicorn==0.38.0
```

Protocol target:

```text
A2A protocol 1.0
```

Important distinction:

- SDK package version: `1.1.1`
- Advertised protocol version: `1.0`

Resolved dependency versions recorded from the experimental container include:

```text
a2a-sdk==1.1.1
fastapi==0.139.2
httpx==0.28.1
protobuf==6.33.6
pydantic==2.13.4
starlette==1.3.1
uvicorn==0.38.0
```

## Supported Features

Implemented:

- Agent Card generated with official SDK protobuf types.
- JSON-RPC `SendMessage` handling through official SDK server routes and request handler.
- Official SDK client for local conformance testing.
- `ticket_triage` skill only.
- `application/json` input only.
- `application/json` output only.
- Bearer authentication.
- Missing credentials return `401`.
- Wrong credentials return `401`.
- Valid identity without skill permission returns `403`.
- Unsupported skill returns `400`.
- Unsupported content type returns `415`.
- Malformed JSON returns `400`.
- Unsupported A2A method returns a JSON-RPC error.

Not implemented:

- Streaming.
- Push notifications.
- Task cancellation as a supported workflow.
- Task listing as a supported external workflow.
- Multi-turn task flow.
- Tailscale.
- Cross-device communication.
- Public host exposure.
- Direct access to Message Bus, worker, or reviewer.

## Agent Card

The edge requires `A2A_EDGE_PUBLIC_URL`.

Local test value:

```text
http://a2a_external_edge:8080/a2a
```

Future external profile requirement:

- `A2A_EDGE_PROFILE=external` requires the public URL to use HTTPS.
- No external profile was enabled in Phase 3B-A.

The Agent Card advertises:

- Name: `Connexin External A2A Edge`
- Protocol binding: `JSONRPC`
- Protocol version: `1.0`
- Input mode: `application/json`
- Output mode: `application/json`
- Skill: `ticket_triage`
- Streaming: `false`
- Push notifications: `false`
- Security: Bearer auth

## Authentication Model

Credentials are stored in private local files and mounted into containers as Docker secret files:

- `secrets/a2a_edge_allowed_token`
- `secrets/a2a_edge_forbidden_token`
- `secrets/connexin_gateway_token`

All private files are mode `600`. The local Docker Compose implementation ignored `uid` and `mode` options for secrets, so the experimental secret files are owned by UID `10001` to preserve non-root container reads without making the files world-readable.

No credential values are embedded in source, Compose output, logs, reports, or commands.

## Identifier Mapping

The edge preserves and distinguishes two identifier sets:

- A2A identifiers:
  - `a2a_task_id`
  - `a2a_context_id`

- Connexin baseline identifiers:
  - `connexin_trace_id`
  - `connexin_task_id`

The identifiers are not assumed to be equal. The response metadata records the mapping honestly:

```json
{
  "identifier_mapping": {
    "a2a_task_id": "...",
    "a2a_context_id": "...",
    "connexin_trace_id": "...",
    "connexin_task_id": "...",
    "identifiers_equal": false
  }
}
```

## Test Evidence

Validation command:

```sh
python3 verifier/a2a_external_edge_validation.py
```

Result:

```text
PASS
```

Evidence verified:

- Experimental Compose config is valid.
- Experimental containers have no host-published ports.
- Experimental containers are not attached to baseline Docker networks.
- Conformance peer cannot resolve baseline service names:
  - `message_bus`
  - `worker`
  - `reviewer`
- Agent Card discovery succeeds using the official SDK.
- Agent Card advertises JSON-RPC protocol `1.0`.
- Agent Card advertises `ticket_triage` only.
- Missing token returns `401`.
- Wrong token returns `401`.
- Valid identity without skill permission returns `403`.
- Unsupported content type returns `415`.
- Unsupported skill returns `400`.
- Unsupported method returns a JSON-RPC error.
- Malformed JSON returns `400`.
- Ten official SDK `SendMessage` ticket triage requests completed.
- Response records A2A task/context IDs.
- Response records Connexin trace/task IDs.
- Baseline ledger contains:
  - `gateway -> worker` / `ticket_triage_request`
  - `worker -> reviewer` / `ticket_triage_draft`
  - `reviewer -> gateway` / `ticket_triage_result`
- Experimental logs contain no token values.

Baseline verifier after edge validation:

```json
{
  "connectivity": "PASS",
  "isolation": "PASS",
  "metrics_report": "PASS",
  "overall": "PASS"
}
```

## Latency Results

The validation ran ten successful local SDK requests.

Definitions:

- `sdk_client_http_latency_ms`: time measured by the SDK client around the `SendMessage` call. This excludes Docker CLI startup time.
- `connexin_workflow_latency_ms`: time measured inside the edge around the existing Gateway `/a2a` call and its internal Message Bus workflow.
- `total_edge_to_edge_latency_ms`: time measured by the SDK client for Agent Card discovery plus `SendMessage` handling. This excludes Docker CLI startup time.

Observed latency summary:

```json
{
  "connexin_workflow_latency_ms": {
    "avg": 672.291,
    "count": 10,
    "max": 795.997,
    "min": 538.228
  },
  "sdk_client_http_latency_ms": {
    "avg": 687.828,
    "count": 10,
    "max": 810.774,
    "min": 552.981
  },
  "total_edge_to_edge_latency_ms": {
    "avg": 790.219,
    "count": 10,
    "max": 920.161,
    "min": 653.01
  }
}
```

This is local conformance evidence, not a production benchmark.

## Security And Hardening

The experimental containers use:

- non-root user UID `10001`
- `cap_drop: ALL`
- `no-new-privileges:true`
- `read_only:true`
- `/tmp` tmpfs
- memory limit
- CPU limit
- PID limit
- no privileged mode
- no host networking
- no Docker socket mount
- no sensitive host mounts
- no host-published ports
- isolated experimental Docker network

## Remaining External Blockers

Even with local PASS, real cross-device readiness still requires:

- doctor-approved Tailscale ACL
- Endoglin Agent Card URL and port
- compatible protocol version
- agreed authentication
- HTTPS or approved secure transport
- doctor-side Endoglin A2A endpoint
- explicit approval to expose or route the edge externally

No doctor device was contacted in this phase.

## Rollback

Stop and remove only the external edge experiment:

```sh
docker compose --env-file .env.a2a.external -f docker-compose.a2a-external-edge.yml down
```

This does not stop the verified Connexin baseline.

## Final Decision

```text
CONNEXIN PROTOCOL-READY FOR EXTERNAL A2A
```

Scope of this decision:

- Connexin has a separate local standards-based A2A edge using `a2a-sdk[fastapi]==1.1.1`.
- The edge passed local official-SDK conformance checks.
- The verified Message Bus baseline remained PASS.

This does not mean real cross-device integration is complete or approved. Phase 3B-B requires separate approval.
