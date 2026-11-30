# Full Sandboxing Core MVP

This project is an initial scaffold for a small, isolated multi-service sandboxing core.

## Step 1 Goal

Step 1 creates a Docker Compose setup with separate FastAPI services and minimal health endpoints.

## Step 2

Message Bus Core is now implemented with:

- `/publish`
- `/messages/{agent_name}`
- `/ack`
- `/ledger`
- `/metrics`
- route validation
- JSONL ledger

## Step 3

Automated verification is now available for:

- connectivity proof
- isolation proof
- ledger proof
- metrics proof

Run:

```sh
docker compose up -d --build
python3 verifier/run_all.py
```

Expected result:

```text
overall PASS
```

## Step 5

Agent Capability Registry metadata has been added in `policies/agent_capabilities.json`.

This is metadata only. It prepares the project for Step 6 policy-based route validation and does not change runtime behavior yet.

Validate it with:

```sh
python3 verifier/registry_validation.py
```

## Step 6

Route validation is now policy-backed. The source of truth is `policies/agent_capabilities.json`.

Validate policy-backed routing with:

```sh
python3 verifier/policy_validation_test.py
```

## Step 7

Placeholder agent identities were replaced with role-based service names:

- `agent_alpha` is now the `worker` service
- `agent_beta` is now the `reviewer` service

The role flow is:

```text
gateway -> worker -> reviewer -> gateway
```

## Step 8

Advanced metrics and latency tracking have been added. Metrics now include route and message type breakdowns, denial reason counts, and policy-decision latency summaries.

Validate advanced metrics with:

```sh
python3 verifier/metrics_validation_test.py
```

## Step 9

The direct controlled-route benchmark is documented as a design plan only in `DIRECT_ROUTE_BENCHMARK_PLAN.md`.

The benchmark-only implementation uses `docker-compose.direct-benchmark.yml` and `verifier/direct_route_benchmark.py`.

Run it only as an explicit experiment:

```sh
python3 verifier/direct_route_benchmark.py --expect-blocked
docker compose -f docker-compose.yml -f docker-compose.direct-benchmark.yml up -d
python3 verifier/direct_route_benchmark.py --expect-allowed --write-report logs/direct_route_benchmark_results.json
docker compose -f docker-compose.yml -f docker-compose.direct-benchmark.yml down
docker compose up -d --build
```

The default Message Bus path remains unchanged. Do not integrate this benchmark into `verifier/run_all.py`.

The benchmark comparison is summarized in `ARCHITECTURE_COMPARISON_REPORT.md`.

## Step 10

Architecture comparison is documented as a design plan only in `ARCHITECTURE_COMPARISON_PLAN.md`.

No runtime behavior has been changed. Message Bus remains the verified default baseline.

## Step 11

Sandbox hardening is documented as a design plan only in `SANDBOX_HARDENING_PLAN.md`.

Phase 1 low-risk container hardening has been implemented:

- services run as non-root users
- unnecessary Linux capabilities are dropped
- `no-new-privileges` is enabled

Phase 2 resource hardening has been implemented:

- memory limits
- CPU limits
- PID/process limits

Phase 3 filesystem hardening has been implemented:

- read-only root filesystems
- `/tmp` tmpfs for each service
- explicit writable `/app/logs` bind mount retained for `message_bus`

Phase 4A security profile planning is documented in `SECURITY_PROFILE_PLAN.md`.

No seccomp or AppArmor profiles have been implemented yet.

Phase 4B egress control planning is documented in `EGRESS_CONTROL_PLAN.md`.

No egress restrictions, firewall rules, network changes, external proxy, or direct communication have been implemented.

Phase 4D egress validation is implemented in `verifier/egress_validation.py`.

It verifies required internal allowed and denied paths, and reports external egress behavior as INFO only. No egress restrictions have been implemented.

Phase 4E secret isolation validation is implemented in `verifier/secret_isolation_validation.py`.

It checks for Compose secrets, suspicious bind mounts, common secret files, and secret-like environment variable names without printing secret values or file contents.

Phase 4F security boundary validation is implemented in `verifier/security_boundary_validation.py`.

It performs non-destructive checks for privilege, mount, filesystem, device, and runtime boundary indicators. It does not run escape exploits or privilege-escalation attempts.

This is not full sandboxing yet. Docker networks, runtime behavior, and Message Bus architecture remain unchanged.

## Step 12

Final architecture and roadmap consolidation is documented in:

- `FINAL_ARCHITECTURE_SUMMARY.md`
- `ROADMAP_CONSOLIDATED.md`
- `BASELINE_VERIFICATION_SUMMARY.md`

Step 12 is documentation-only. No runtime behavior has been changed.

## Step 13A

Ticket triage workflow design is documented in `WORKFLOW_DESIGN_TICKET_TRIAGE.md`.

Step 13A is design-only. No workflow implementation, runtime change, network change, new service, new agent, external API, or direct route has been added.

## Step 13B

Ticket triage workflow is implemented as a simple rule-based Message Bus workflow.

Run:

```sh
python3 verifier/workflow_ticket_validation.py
```

The workflow uses:

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

No direct route, LLM/API call, new agent, new service, Docker network change, or hardening change was added.

## Step 13C

Ticket workflow evidence is documented in `TICKET_WORKFLOW_EVIDENCE_REPORT.md`.

Step 13C is documentation-only. It records that the rule-based ticket workflow passed validation while preserving the Message Bus-only architecture and hardened baseline.

## Step 14B

Workflow trace/audit validation is implemented in `verifier/workflow_trace_validation.py`.

Run:

```sh
python3 verifier/workflow_trace_validation.py
```

The audit report is documented in `WORKFLOW_TRACE_AUDIT_REPORT.md`.

This is verifier/report-only. It does not change runtime code, Docker Compose, networks, Message Bus behavior, policy semantics, services, agents, or direct communication.

## Step 15B

Ticket workflow metrics reporting is implemented in `metrics/workflow_ticket_report.py`.

Run:

```sh
python3 metrics/workflow_ticket_report.py
python3 verifier/workflow_metrics_validation.py
```

The metrics report is documented in `WORKFLOW_METRICS_REPORT.md`.

This is report/verifier-only. Payload-level workflow metrics are not inferred because ledger events store routing/audit metadata, not full payload bodies.

## Step 16B

Supervisor demo script is documented in `SUPERVISOR_DEMO_SCRIPT.md`.

This is documentation-only. It provides a walkthrough for showing the architecture, hardening, ticket workflow, trace/audit validation, workflow metrics, and direct-route benchmark conclusion.

## Step 17B

Final supervisor report is documented in `FINAL_SUPERVISOR_REPORT.md`.

This is documentation-only. It summarizes the full project, architecture, implementation, validation results, limitations, and future work without making new architecture decisions.

## Step 18B

Secure Connexin Gateway Authentication is implemented for sensitive public gateway endpoints.

Protected endpoints:

- `POST /run-test`
- `POST /run-ticket-workflow`

Public endpoint:

- `GET /health`

Authentication uses:

```text
Authorization: Bearer <token>
```

The token is configured with `CONNEXIN_GATEWAY_TOKEN`. Real token values must not be committed or printed.

Run:

```sh
python3 verifier/auth_validation.py
```

This step does not add A2A, internal Message Bus auth, new services, new agents, direct communication, or Docker network changes.

## A2A Gateway Integration

Connexin exposes a minimal authenticated A2A-compatible gateway for the current `ticket_triage` use case.

Public discovery:

```sh
curl http://localhost:18080/.well-known/agent-card.json
```

Authenticated A2A endpoint:

```text
POST /a2a
Authorization: Bearer <token>
```

Run:

```sh
python3 verifier/a2a_validation.py
```

Only `message/send` for the `ticket_triage` skill is supported. A2A requests still use the internal Message Bus workflow; `message_bus`, `worker`, and `reviewer` remain internal.

See `A2A_INTEGRATION_GUIDE.md`.

## Architecture

- `gateway`: public entry service exposed on host port `18080`
- `message_bus`: internal coordination service
- `worker`: internal worker role service
- `reviewer`: internal reviewer role service
- `verifier`: placeholder for future verification tooling
- `metrics`: placeholder for future metrics output
- `logs`: placeholder directory for future log artifacts

## Isolation Idea

The gateway, message bus, and each agent are separated by Docker networks:

- `gateway_net`: `gateway` and `message_bus`
- `alpha_net`: `worker` and `message_bus`
- `beta_net`: `reviewer` and `message_bus`

The two agents do not share a network with each other. Each agent can only reach `message_bus` on its own network. Only `gateway` is exposed to the host.

## Run

```sh
docker compose up -d --build
```

## Check

```sh
curl http://localhost:18080/health
docker compose ps
```

## Not Implemented Yet

- end-to-end agent workflow
