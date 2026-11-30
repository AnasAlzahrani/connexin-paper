# Architecture Decision Record: Step 4.5

## Context

We have a working Step 3 sandbox with:

- gateway as the only public entrypoint
- internal message_bus
- separate Docker networks for gateway, agent_alpha, and agent_beta paths
- no direct agent-to-agent communication
- route validation
- ledger
- metrics
- automated tests with overall PASS

The literature review found related structures in execution-isolated LLM agents, Docker-based evaluation sandboxes, broker-mediated coordination, policy-gated tool-use agents, direct agent-to-agent protocols, and tracing/evaluation frameworks.

## Decision

Keep the current Message Bus + Docker network isolation architecture as the verified baseline.

Do not call it final.

Use the literature review to guide the next expansion.

## Rationale

The current architecture gives measurable isolation and auditability. It has a public gateway boundary, an internal communication control point, explicit route denial, a ledger, metrics, and verifier tests that prove the current runtime behavior.

Similar structures exist in research and frameworks. Docker sandboxing, execution isolation, broker mediation, policy-gated tool use, and tracing all appear in current agent work.

The literature also shows missing pieces: capability registry, richer policies, better traces, latency benchmarks, stronger sandboxing, and direct-route comparison. These gaps mean the current system should remain a baseline rather than a final architecture.

## What we keep

- Gateway as public entrypoint
- Message Bus as default communication path
- Docker network isolation
- Route denial
- Ledger
- Metrics
- Verifier tests

## What we change next

- Add Agent Capability Registry
- Move route validation from hardcoded code to policy config
- Add role/capability metadata
- Add advanced latency metrics

## Step 5 Note

Step 5 added an Agent Capability Registry as metadata only. It does not change runtime route enforcement, Docker networking, Message Bus behavior, or the verified Step 3 baseline.

## Step 6 Note

Step 6 moved route validation from a hardcoded route matrix to policy-backed validation using the Agent Capability Registry. The current architecture remains a verified baseline, not the final architecture.

## Step 7 Note

Step 7 replaced placeholder agent identities with role-based services: `agent_alpha` became `worker`, and `agent_beta` became `reviewer`. The architecture remains a verified baseline, not the final architecture.

## Step 8 Note

Step 8 expanded metrics to include route/message breakdowns and policy-decision latency tracking. The architecture remains a verified baseline, not the final architecture. Direct-route benchmarking remains future Step 9 work.

## Step 9 Note

Step 9 created a design plan for a future controlled direct-route benchmark. It does not implement direct communication. Message Bus remains the default communication path and the architecture remains a verified baseline, not the final architecture.

## Step 9 Benchmark Implementation Note

Step 9 benchmark implementation added a separate Compose override in `docker-compose.direct-benchmark.yml` and a standalone verifier in `verifier/direct_route_benchmark.py`. The direct `worker -> reviewer` path is available only when the benchmark override is active. The default `docker-compose.yml` topology, Message Bus behavior, policy semantics, hardening controls, and `verifier/run_all.py` baseline remain unchanged. Benchmark results are written to `logs/direct_route_benchmark_results.json` when the benchmark is run.

## Architecture Comparison Report Note

`ARCHITECTURE_COMPARISON_REPORT.md` compares the verified Message Bus baseline against the benchmark-only direct route experiment. The direct route was faster in the small benchmark, but the report keeps Message Bus as the verified default baseline because it provides policy enforcement, ledger events, metrics, routing control, and clearer isolation. Direct routing remains benchmark-only and experimental.

## Step 13A Note

Step 13A added `WORKFLOW_DESIGN_TICKET_TRIAGE.md`, a documentation-only design for a simple ticket triage workflow with reviewer approval. It does not implement the workflow, change Docker Compose, change Docker networks, add agents, add services, add external APIs, change Message Bus behavior, or make direct communication part of the default architecture.

## Step 13B Note

Step 13B implemented the ticket triage workflow as a simple rule-based workflow over the existing Message Bus baseline. `gateway` accepts ticket input and publishes `ticket_triage_request`, `worker` creates a `ticket_triage_draft`, and `reviewer` publishes `ticket_triage_result` back to `gateway`. The workflow does not add direct communication, Docker network changes, new agents, new services, external APIs, LLM calls, Message Bus architecture changes, or hardening changes.

## Step 10 Note

Step 10 created a design plan for comparing future architectures against the current Message Bus baseline. It does not implement runtime changes. Message Bus remains the verified default baseline and the architecture remains not final.

## Step 11 Note

Step 11 created a design plan for stronger sandboxing and container hardening beyond Docker network isolation. It does not implement hardening, change Docker Compose, change Dockerfiles, or alter runtime behavior. Message Bus remains the verified default baseline and the architecture remains not final.

## Step 11 Phase 1 Note

Step 11 Implementation Phase 1 added low-risk container hardening: non-root service users, dropped Linux capabilities, and `no-new-privileges`. Docker networks, service names, ports, Message Bus behavior, and policy semantics remain unchanged. This is not full sandboxing.

## Step 11 Phase 2 Note

Step 11 Implementation Phase 2 added conservative resource and process limits: memory limits, CPU limits, and PID limits for all services. Docker networks, service names, ports, Message Bus behavior, policy semantics, direct communication state, and Phase 1 hardening remain unchanged. This is still not full sandboxing.

## Step 11 Phase 3 Note

Step 11 Implementation Phase 3 added read-only root filesystems and explicit writable paths. All services use `read_only: true` with `/tmp` mounted as tmpfs. `message_bus` keeps the existing explicit writable `/app/logs` bind mount for `logs/message_ledger.jsonl`. Docker networks, service names, ports, Message Bus behavior, policy semantics, direct communication state, and Phase 1/2 hardening remain unchanged. This is still not full sandboxing.

## Step 11 Phase 4A Note

Step 11 Phase 4A created a design plan for seccomp/AppArmor planning and verification in `SECURITY_PROFILE_PLAN.md`. It does not implement seccomp, AppArmor, egress control, Docker Compose changes, runtime changes, network changes, or profile files. Phase 1/2/3 hardening remains unchanged and the architecture remains not final.

## Step 11 Phase 4B Note

Step 11 Phase 4B created a design plan for egress control in `EGRESS_CONTROL_PLAN.md`. It does not implement firewall rules, Docker network changes, egress restrictions, an external proxy, direct communication, new services, or runtime changes. Message Bus remains the default communication path and the architecture remains not final.

## Step 11 Phase 4D Note

Step 11 Phase 4D added an egress verifier/report in `verifier/egress_validation.py`. It checks required internal allowed and denied network paths, and reports external egress behavior as INFO only. It does not implement egress restrictions, firewall rules, Docker network changes, direct communication, new services, or runtime behavior changes.

## Step 11 Phase 4E Note

Step 11 Phase 4E added a secret isolation verifier in `verifier/secret_isolation_validation.py`. It checks for Compose secrets, suspicious bind mounts, common secret files, and secret-like environment variable names without printing values or file contents. It does not add a secret manager, external service, Docker Compose change, network change, runtime behavior change, or policy semantic change.

## Step 11 Phase 4F Note

Step 11 Phase 4F added a non-destructive security boundary verifier in `verifier/security_boundary_validation.py`. It checks service existence, privileged mode absence, Docker socket absence, sensitive host mount absence, hardening controls, non-root runtime users, root filesystem write denial, `/tmp` writes, and the approved `message_bus` logs path. It reports seccomp/AppArmor, runtime, namespace, and external egress status as INFO. It does not run container escape exploits, kernel exploits, privilege-escalation attempts, Docker socket abuse, host filesystem writes, egress enforcement, direct communication, new services, or runtime behavior changes.

## Step 18B Note

Step 18B adds Bearer-token authentication to sensitive public `gateway` endpoints before A2A integration. `POST /run-test` and `POST /run-ticket-workflow` require `Authorization: Bearer <token>` using `CONNEXIN_GATEWAY_TOKEN`; `GET /health` remains public. This does not add A2A, internal Message Bus auth, direct communication, Docker network changes, new agents, new services, or route policy semantic changes.

## A2A Gateway Integration Note

Connexin now exposes a minimal A2A-compatible gateway path for `ticket_triage`: public Agent Card discovery at `/.well-known/agent-card.json` and authenticated `POST /a2a` using the existing `CONNEXIN_GATEWAY_TOKEN` Bearer-token pattern. The A2A endpoint supports only `message/send` for `ticket_triage` and maps requests to the existing Message Bus-mediated ticket workflow. It does not expose `message_bus`, `worker`, or `reviewer`, does not add direct communication, and does not change Docker networks, service names, ports, Message Bus behavior, or policy semantics.

## Step 12 Note

Step 12 consolidated the final architecture summary, roadmap, and baseline verification evidence into documentation. It does not change runtime behavior, Docker Compose, Dockerfiles, policies, verifier tests, or metrics code. Message Bus remains the verified default baseline and the architecture remains not final.

## What we investigate later

- Direct controlled routes
- Bus vs direct latency comparison
- Stronger sandboxing beyond Docker networks
- Attack-based isolation tests

## Final statement

The current architecture is a verified baseline, not the final architecture.
