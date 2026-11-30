# Project State

## Project Goal

Build and verify a small agent isolation sandbox where public access enters through `gateway`, all allowed agent communication is mediated by `message_bus`, agents remain isolated on separate Docker networks, policy decisions are auditable, and metrics provide evidence for later architecture comparisons.

The current architecture is a verified baseline, not the final architecture.

## Completed Steps

## Step 3: Verifiable Sandboxing Core

Completed automated verification for:

- connectivity proof
- isolation proof
- ledger proof
- metrics proof

Baseline verifier result:

- connectivity: PASS
- isolation: PASS
- metrics_report: PASS
- overall: PASS

## Step 4: Literature / Community Review

Completed a critical literature and community review covering:

- execution-isolated LLM agents
- Docker-based agent evaluation sandboxes
- message-bus / broker-mediated coordination
- policy-gated tool-use agents
- direct agent-to-agent protocols such as A2A
- tracing and observability frameworks

Key conclusion: the current sandbox is a reasonable verified baseline, but not final.

## Step 4.5: Architecture Decision Package

Created the condensed architecture review package:

- `ONE_PAGE_REVIEW_SUMMARY.md`
- `VERIFIED_SOURCE_SHORTLIST.md`
- `ARCHITECTURE_DECISION_RECORD.md`

Decision: keep Message Bus + Docker network isolation as the verified baseline, but continue expanding based on the literature review.

## Review Gate

Created the formal review gate:

- `ARCHITECTURE_REVIEW_GATE.md`
- `REVIEW_GATE_CHECKLIST.md`
- `REVIEW_GATE_POLICY.md`

Every future implementation step must pass pre-review, implementation scope control, test gate, and post-review.

## Step 5: Agent Capability Registry

Added `policies/agent_capabilities.json` and `verifier/registry_validation.py`.

The registry defines current agents, roles, allowed receivers, allowed message types, data labels, trust levels, and network scopes.

## Step 6: Policy-Based Route Validation

Moved Message Bus publish validation from hardcoded route tuples to policy-backed validation using `policies/agent_capabilities.json`.

Denied reasons are:

- `unknown_sender`
- `unknown_receiver`
- `route_not_allowed`
- `message_type_not_allowed`

Added `verifier/policy_validation_test.py`.

## Step 7: Real Agent Roles

Replaced placeholder runtime identities with role-based services:

- `agent_alpha` became the `worker` service
- `agent_beta` became the `reviewer` service

The source directories still exist as `agent_alpha/` and `agent_beta/`, but Docker Compose service names, policy identities, gateway routing, and verifier expectations now use `worker` and `reviewer`.

## Step 8: Advanced Metrics + Latency Tracking

Added advanced metrics and timing fields.

New metrics include:

- route counts
- delivered by route
- denied by route
- message type counts
- denial reasons
- policy-decision latency summary

Manual post-implementation validation completed:

- `python3 verifier/metrics_validation_test.py`: PASS
- `python3 verifier/run_all.py`: PASS
- connectivity: PASS
- isolation: PASS
- metrics_report: PASS
- overall: PASS

## Step 9: Direct Controlled Route Benchmark Plan

Created `DIRECT_ROUTE_BENCHMARK_PLAN.md`.

Step 9 is design-only and is DONE.

Step 9 benchmark-only implementation is DONE.

Created:

- `docker-compose.direct-benchmark.yml`
- `verifier/direct_route_benchmark.py`

The direct `worker -> reviewer` route is available only when the benchmark override is active:

```text
docker compose -f docker-compose.yml -f docker-compose.direct-benchmark.yml up -d
```

The default `docker-compose.yml` network topology is unchanged. Direct communication is not the default. Message Bus remains the default communication path and policy enforcement point.

Benchmark results are written to:

```text
logs/direct_route_benchmark_results.json
```

The benchmark is separate from `verifier/run_all.py`.

Step 9 benchmark run completed:

- default mode blocked `worker -> reviewer`: PASS
- benchmark override allowed `worker -> reviewer`: PASS
- benchmark report exists at `logs/direct_route_benchmark_results.json`
- default Compose mode was restored after the benchmark
- restored default mode blocked `worker -> reviewer`: PASS
- `verifier/egress_validation.py`: PASS
- `verifier/hardening_validation.py`: PASS
- `verifier/secret_isolation_validation.py`: PASS
- `verifier/security_boundary_validation.py`: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

Step 9 post-implementation review is DONE.

Conclusion:

- the benchmark satisfied its measurement goal
- direct routing remains benchmark-only and experimental
- default `docker-compose.yml` remained unchanged
- `verifier/run_all.py` remained unchanged
- default mode was restored successfully
- Message Bus remains the verified default baseline
- direct routing should not become the default based on this benchmark alone

Created `ARCHITECTURE_COMPARISON_REPORT.md`.

The report compares the verified Message Bus baseline against the benchmark-only direct route experiment. It concludes that the direct route was faster in the small benchmark, but should remain experimental because Message Bus provides policy enforcement, ledger events, metrics, routing control, and clearer isolation.

`ARCHITECTURE_COMPARISON_REPORT.md` is DONE.

Architecture comparison results:

- samples: `10`
- direct route average latency: `29.92 ms`
- bus-mediated average latency: `50.118 ms`

Decision:

- direct route remains experimental and benchmark-only
- Message Bus remains the verified default baseline
- direct route should not become default based on this small benchmark

Future work:

- run more samples
- run load testing
- add richer trace/audit comparison
- compare failure modes

## Step 10: Architecture Comparison Plan

Created `ARCHITECTURE_COMPARISON_PLAN.md`.

Step 10 is design-only and is DONE.

No runtime behavior has changed. Message Bus remains the verified default baseline.

## Step 11: Stronger Sandboxing / Hardening Plan

Created `SANDBOX_HARDENING_PLAN.md`.

Step 11 is design-only and is DONE.

Step 11 Implementation Phase 1 is DONE.

Phase 1 implemented low-risk container hardening:

- services run as non-root users
- `cap_drop: ALL` is enabled for all services
- `no-new-privileges` is enabled
- existing log ownership was fixed with `chown -R 10001:10001 logs` so the non-root `message_bus` can write `logs/message_ledger.jsonl`

Step 11 Implementation Phase 2 is DONE.

Phase 2 implemented conservative resource and process limits:

- `gateway`: `mem_limit: 256m`, `cpus: 0.50`, `pids_limit: 128`
- `message_bus`: `mem_limit: 512m`, `cpus: 1.00`, `pids_limit: 256`
- `worker`: `mem_limit: 256m`, `cpus: 0.50`, `pids_limit: 128`
- `reviewer`: `mem_limit: 256m`, `cpus: 0.50`, `pids_limit: 128`

Phase 1 hardening remains active.

Phase 2 validation passed:

- registry validation: PASS
- policy validation: PASS
- metrics validation: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

Step 11 Implementation Phase 3 is DONE.

Phase 3 implemented read-only filesystem hardening:

- all services use `read_only: true`
- all services have `/tmp` mounted as tmpfs
- `message_bus` keeps the existing explicit writable `/app/logs` bind mount for `logs/message_ledger.jsonl`
- no new persistent host mounts were added

Phase 1 and Phase 2 hardening remain active.

Phase 3 validation passed:

- registry validation: PASS
- policy validation: PASS
- metrics validation: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

This is not full sandboxing. Docker networks, service names, ports, runtime behavior, Message Bus behavior, and policy semantics remain unchanged.

Remaining sandboxing gaps include:

- seccomp/AppArmor
- egress control
- escape testing
- secret isolation tests

Step 11 Phase 4A: seccomp/AppArmor planning and verification design is DONE.

Created `SECURITY_PROFILE_PLAN.md`.

Phase 4A is design-only. No seccomp or AppArmor implementation has been added, and no Docker Compose, runtime, network, or profile changes were made.

Step 11 Phase 4B: egress control planning is DONE.

Created `EGRESS_CONTROL_PLAN.md`.

Phase 4B is design-only. No egress restrictions, firewall rules, Docker network changes, external proxy, direct communication, new services, or runtime changes were made.

Step 11 Phase 4C: hardening verifier tests is DONE.

Created `verifier/hardening_validation.py`.

Phase 4C is verifier-only. It does not change Docker Compose, Docker networks, runtime code, seccomp/AppArmor, egress restrictions, direct communication, services, or agents.

Hardening validation passed:

- services exist: PASS
- non-root runtime users: PASS
- `cap_drop: ALL`: PASS
- `no-new-privileges:true`: PASS
- memory, CPU, and PID limits: PASS
- `read_only: true`: PASS
- `/tmp` tmpfs: PASS
- `message_bus` writable `/app/logs`: PASS
- root filesystem write attempts fail: PASS

Report-only findings:

- seccomp detected active
- AppArmor detected as `docker-default (enforce)`
- external egress probe result: reachable

Step 11 Phase 4D: egress verifier/report is DONE.

Created `verifier/egress_validation.py`.

Phase 4D is verifier-only. It does not change Docker Compose, Docker networks, runtime code, Message Bus behavior, policy semantics, seccomp/AppArmor, firewall rules, egress restrictions, direct communication, services, or agents.

Egress validation checks:

- `gateway -> message_bus` must work
- `worker -> message_bus` must work
- `reviewer -> message_bus` must work
- `worker -> reviewer` must fail
- `reviewer -> worker` must fail
- `worker -> gateway` must fail
- `reviewer -> gateway` must fail

External egress is report-only and does not fail the verifier because enforcement is not implemented yet. The Phase 4D run reported external egress reachable for `gateway`, `message_bus`, `worker`, and `reviewer`.

Step 11 Phase 4E: secret isolation verifier is DONE.

Created `verifier/secret_isolation_validation.py`.

Phase 4E is verifier-only. It does not change Docker Compose, Docker networks, runtime code, Message Bus behavior, policy semantics, egress restrictions, direct communication, services, agents, or secret-management architecture.

Secret isolation validation checks:

- all expected services exist
- no Compose secrets are configured
- no suspicious bind mounts exist beyond the approved `message_bus` `./logs:/app/logs` mount
- `worker` and `reviewer` have no host bind mounts
- no `.env`, `.ssh`, `id_rsa`, `id_ed25519`, `*.pem`, or `*.key` files are found in checked common container locations
- environment variable names do not contain obvious secret indicators

The verifier does not print environment variable values or secret-like file contents.

Phase 4E validation passed:

- secret isolation validation: PASS
- `verifier/hardening_validation.py`: PASS
- `verifier/egress_validation.py`: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

No secret exposure was found by the enforced checks.

Remaining sandboxing gaps after Phase 4E:

- egress enforcement is not implemented
- custom seccomp/AppArmor profiles are not implemented
- container escape testing is not implemented
- image-layer secret scanning is out of scope
- no formal secret lifecycle model exists

Step 11 Phase 4F: container escape / security boundary verifier is DONE.

Created `verifier/security_boundary_validation.py`.

Phase 4F is non-destructive and verifier-only. It does not change Docker Compose, Dockerfiles, Docker networks, runtime code, Message Bus behavior, policy semantics, egress restrictions, direct communication, services, agents, or secret-management architecture.

Security boundary validation checks:

- all expected services exist
- no service is privileged
- no Docker socket is mounted
- no sensitive host mounts are configured
- no unexpected device mounts are configured
- `cap_drop: ALL` is enabled
- `no-new-privileges:true` is enabled
- `read_only: true` is enabled
- memory, CPU, and PID limits exist
- containers run as non-root
- root filesystem writes fail
- `/tmp` writes work
- `message_bus` can write to the approved `/app/logs` mount

Report-only findings include seccomp status, AppArmor status, runtime metadata, namespace entries, and external egress behavior.

Phase 4F does not run real container escape exploits, kernel exploits, privilege-escalation attempts, Docker socket abuse, or host filesystem writes.

Phase 4F validation passed:

- security boundary validation: PASS
- `verifier/hardening_validation.py`: PASS
- `verifier/egress_validation.py`: PASS
- `verifier/secret_isolation_validation.py`: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

Remaining sandboxing gaps after Phase 4F:

- egress enforcement is not implemented
- custom seccomp/AppArmor profiles are not implemented
- real escape testing is intentionally not implemented
- image-layer/dependency vulnerability scanning is not implemented
- no formal threat model document exists yet

## Step 12: Final Architecture Update / Roadmap Consolidation

Created:

- `FINAL_ARCHITECTURE_SUMMARY.md`
- `ROADMAP_CONSOLIDATED.md`
- `BASELINE_VERIFICATION_SUMMARY.md`

Step 12 is documentation-only and is DONE.

No runtime behavior has changed. Direct communication and hardening remain not implemented without approval.

## Step 13A: Ticket Triage Workflow Design

Created `WORKFLOW_DESIGN_TICKET_TRIAGE.md`.

Step 13A is documentation-only and is DONE.

Selected use case: ticket triage with reviewer approval.

Planned workflow:

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

The design keeps Message Bus as the default path and does not add direct communication, new agents, new services, Docker network changes, external APIs, or LLM calls.

No ticket workflow implementation has been added. Implementation requires separate approval.

Step 13B ticket triage workflow implementation is complete. Future workflow changes should be treated as refinement or expansion and require pre-review plus explicit approval.

The implemented Step 13B workflow is intentionally simple and rule-based:

- `gateway` receives a ticket payload and publishes `ticket_triage_request`
- `worker` assigns `low`, `medium`, or `high` priority and suggests an action
- `reviewer` approves or adjusts the worker draft and returns `ticket_triage_result`

Future workflow refinements must preserve:

- Message Bus as the default path
- no direct route in the workflow
- no Docker network changes
- no new agents or services
- no external APIs or LLM calls
- default verifier baseline

## Step 13B: Ticket Triage Workflow Implementation

Step 13B is implemented.

Implemented files:

- `gateway/main.py`
- `agent_alpha/main.py`
- `agent_beta/main.py`
- `policies/agent_capabilities.json`
- `verifier/workflow_ticket_validation.py`

Workflow:

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

Behavior:

- `gateway` exposes `POST /run-ticket-workflow`
- `gateway` publishes `ticket_triage_request` to `worker`
- `worker` applies simple keyword rules and publishes `ticket_triage_draft` to `reviewer`
- `reviewer` approves or adjusts the draft and publishes `ticket_triage_result` to `gateway`
- `gateway` returns the final reviewed result

The workflow is rule-based and uses Message Bus only. No direct route, LLM/API call, new agent, new service, Docker network change, Message Bus architecture change, or hardening change was added.

Step 13B validation passed:

- compileall: PASS
- registry validation: PASS
- policy validation: PASS
- ticket workflow validation: PASS
- hardening validation: PASS
- egress validation: PASS
- secret isolation validation: PASS
- security boundary validation: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

Step 13B post-implementation review is DONE.

Conclusion:

- Step 13B satisfied its goal
- ticket triage workflow is implemented
- workflow uses only Message Bus-mediated communication
- no direct communication, Docker network change, new service, new agent, LLM/API call, or `verifier/run_all.py` change was added
- the architecture now supports a simple real workflow while preserving the sandbox baseline
- Step 13B is ready to mark as DONE

## Step 13C: Ticket Workflow Evidence Report

Step 13C is documentation-only and is DONE.

Created:

- `TICKET_WORKFLOW_EVIDENCE_REPORT.md`

The report documents evidence for the implemented ticket triage workflow:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

It confirms:

- `POST /run-ticket-workflow` is implemented
- `ticket_triage_request`, `ticket_triage_draft`, and `ticket_triage_result` are used
- worker triage is rule-based
- reviewer approval/adjustment is implemented
- Message Bus remains the only workflow communication path
- no direct route, Docker network change, new agent, new service, LLM/API call, or hardening change was added

Evidence recorded:

- `workflow_ticket_validation.py`: PASS
- `registry_validation.py`: PASS
- `policy_validation_test.py`: PASS
- `hardening_validation.py`: PASS
- `egress_validation.py`: PASS
- `secret_isolation_validation.py`: PASS
- `security_boundary_validation.py`: PASS
- `verifier/run_all.py`: overall PASS

Conclusion:

- the ticket workflow is implemented and verified
- the architecture supports a real role-based workflow while preserving isolation, policy, ledger, metrics, and hardening
- Message Bus remains the default architecture

## Step 14B: Workflow Trace / Audit Validation

Step 14B is verifier/report-only and is DONE.

Created:

- `verifier/workflow_trace_validation.py`
- `WORKFLOW_TRACE_AUDIT_REPORT.md`

The verifier submits a fresh ticket workflow, captures the returned `trace_id` and `task_id`, reads the Message Bus ledger, and filters only events for that workflow trace.

It verifies:

- delivered `gateway -> worker` / `ticket_triage_request`
- delivered `worker -> reviewer` / `ticket_triage_draft`
- delivered `reviewer -> gateway` / `ticket_triage_result`
- trace_id continuity
- task_id continuity
- expected delivered event order
- ack events for workflow messages
- no denied event in the successful workflow trace
- direct `worker -> reviewer` network route remains blocked
- final gateway result includes reviewed status, priority, and recommended action

Limitation:

- ledger events currently store routing/audit metadata, not full message payload bodies, so exact final payload comparison against ledger contents is not available without a future runtime change.

Step 14B did not modify runtime code, Docker Compose, Docker networks, Message Bus behavior, policy semantics, services, agents, direct communication, or `verifier/run_all.py`.

Step 14B validation passed:

- compileall: PASS
- workflow trace validation: PASS
- workflow ticket validation: PASS
- registry validation: PASS
- policy validation: PASS
- hardening validation: PASS
- egress validation: PASS
- secret isolation validation: PASS
- security boundary validation: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

Step 14B post-implementation review is DONE.

Conclusion:

- Step 14B satisfied its trace/audit validation goal
- `verifier/workflow_trace_validation.py` exists
- `WORKFLOW_TRACE_AUDIT_REPORT.md` exists
- workflow trace validation passed
- trace_id continuity and task_id continuity were verified
- `ticket_triage_request`, `ticket_triage_draft`, and `ticket_triage_result` ledger events were verified
- no denied event is part of the successful workflow trace
- direct `worker -> reviewer` network route remains blocked
- `verifier/run_all.py` returned overall PASS
- payload-level audit remains limited because ledger events store routing/audit metadata, not full payload bodies
- Step 14B is ready to mark as DONE

## Step 15B: Ticket Workflow Metrics Report

Step 15B is report/verifier-only and is DONE.

Created:

- `metrics/workflow_ticket_report.py`
- `verifier/workflow_metrics_validation.py`
- `WORKFLOW_METRICS_REPORT.md`

The workflow metrics report reads `logs/message_ledger.jsonl`, filters ticket workflow events, groups workflow traces by `trace_id` and `task_id`, and reports:

- total workflow traces
- complete workflow traces
- incomplete workflow traces
- delivered events by message type
- acked events by message type
- route counts
- denied events inside workflow traces
- direct-route usage inside workflow traces
- policy decision latency summary
- ack latency summary
- approximate workflow duration summary
- trace IDs included

Step 15B does not infer payload-level metrics. Priority distribution, approval/adjustment distribution, ticket category distribution, and exact payload comparison are unavailable because ledger events store routing/audit metadata, not full payload bodies.

Step 15B did not modify runtime code, Docker Compose, Docker networks, Message Bus behavior, policy semantics, services, agents, direct communication, or `verifier/run_all.py`.

Step 15B validation passed:

- compileall: PASS
- workflow metrics report: PASS
- workflow metrics validation: PASS
- workflow trace validation: PASS
- workflow ticket validation: PASS
- registry validation: PASS
- policy validation: PASS
- hardening validation: PASS
- egress validation: PASS
- secret isolation validation: PASS
- security boundary validation: PASS
- `verifier/run_all.py`: PASS
- overall: PASS

Current workflow metrics report result at implementation time:

- total workflow traces: `4`
- complete workflow traces: `4`
- incomplete workflow traces: `0`
- direct-route usage inside workflow traces: `0`
- delivered `ticket_triage_request`: `4`
- delivered `ticket_triage_draft`: `4`
- delivered `ticket_triage_result`: `4`

Step 15B post-implementation review is DONE.

Conclusion:

- Step 15B satisfied its workflow metrics reporting goal
- `metrics/workflow_ticket_report.py` exists
- `verifier/workflow_metrics_validation.py` exists
- `WORKFLOW_METRICS_REPORT.md` exists
- workflow metrics report ran successfully
- workflow metrics validation passed
- workflow trace and workflow ticket validations passed
- hardening, egress, secret isolation, and security boundary validations passed
- `verifier/run_all.py` returned overall PASS
- payload-level metrics remain unavailable because ledger events store routing/audit metadata, not full payload bodies
- Step 15B is ready to mark as DONE

## Step 16B: Supervisor Demo Script

Step 16B is documentation-only and is DONE.

Created:

- `SUPERVISOR_DEMO_SCRIPT.md`

The demo script provides a supervisor walkthrough covering:

- current architecture
- hardening status
- ticket workflow
- trace/audit validation
- workflow metrics
- direct-route benchmark conclusion
- final project conclusion

It includes commands to run:

- `docker compose ps`
- `python3 verifier/run_all.py`
- `python3 verifier/hardening_validation.py`
- `python3 verifier/security_boundary_validation.py`
- `python3 verifier/secret_isolation_validation.py`
- `python3 verifier/egress_validation.py`
- `python3 verifier/workflow_ticket_validation.py`
- `python3 verifier/workflow_trace_validation.py`
- `python3 metrics/workflow_ticket_report.py`
- `python3 verifier/workflow_metrics_validation.py`
- `cat ARCHITECTURE_COMPARISON_REPORT.md`

The script explicitly says not to rerun the direct-route benchmark unless the supervisor asks.

Step 16B did not modify runtime code, Docker Compose, Docker networks, policies, verifiers, Message Bus behavior, services, agents, or direct communication.

Step 16B post-implementation review is DONE.

Conclusion:

- Step 16B satisfied its documentation-only demo goal
- `SUPERVISOR_DEMO_SCRIPT.md` exists
- the demo covers architecture, hardening, ticket workflow, trace/audit validation, workflow metrics, and direct-route benchmark conclusion
- the demo explicitly avoids claiming the system is fully sandboxed
- the demo keeps direct route experimental only
- no runtime, Docker Compose, network, policy, or verifier changes were made
- Step 16B is ready to mark as DONE

## Step 17B: Final Supervisor Report

Step 17B is documentation-only and is DONE.

Created:

- `FINAL_SUPERVISOR_REPORT.md`

The final report summarizes:

- executive summary
- project goal
- current architecture
- implemented capabilities
- validation summary
- ticket workflow evidence
- trace/audit evidence
- workflow metrics evidence
- direct-route benchmark result
- hardening summary
- limitations
- future work
- final conclusion

The report states that the project is a verified hardened Message Bus-based agent sandbox baseline with a real workflow, but not a final production architecture.

Step 17B did not modify runtime code, Docker Compose, Docker networks, policies, verifiers, Message Bus behavior, services, agents, or direct communication. It did not make new architecture decisions.

Step 17B post-implementation review is DONE.

Conclusion:

- Step 17B satisfied its final supervisor report goal
- `FINAL_SUPERVISOR_REPORT.md` exists
- the report summarizes architecture, implementation, validation, hardening, workflow, trace/audit, metrics, benchmark, limitations, and future work
- the report avoids overclaiming full sandboxing or production readiness
- the report keeps Message Bus as default and direct route experimental
- no runtime, Docker Compose, network, policy, or verifier changes were made
- Step 17B is ready to mark as DONE

## Step 18B: Secure Connexin Gateway Authentication

Implemented Bearer-token authentication for sensitive public `gateway` endpoints before A2A integration.

Protected endpoints:

- `POST /run-test`
- `POST /run-ticket-workflow`

Public endpoint:

- `GET /health`

Authentication uses `Authorization: Bearer <token>` with the token configured through `CONNEXIN_GATEWAY_TOKEN`.

Created:

- `verifier/auth_validation.py`

Updated gateway-calling verifiers to send the Bearer token without printing token values.

Step 18B does not add A2A, internal Message Bus auth, direct communication, Docker network changes, service changes, port changes, new agents, new services, or policy semantic changes.

Step 18B validation passed:

- compileall: PASS
- auth validation: PASS
- registry validation: PASS
- policy validation: PASS
- workflow ticket validation: PASS
- workflow trace validation: PASS
- workflow metrics validation: PASS
- metrics validation: PASS
- hardening validation: PASS
- egress validation: PASS
- secret isolation validation: PASS
- security boundary validation: PASS
- `verifier/run_all.py`: overall PASS

## A2A Gateway Integration

Implemented a minimal authenticated A2A-compatible gateway path for Connexin.

Created:

- `A2A_INTEGRATION_GUIDE.md`
- `verifier/a2a_validation.py`

Added gateway endpoints:

- `GET /.well-known/agent-card.json`
- `POST /a2a`

Supported A2A capability:

- `ticket_triage`

Supported A2A method:

- `message/send`

The A2A endpoint requires `Authorization: Bearer <token>` using `CONNEXIN_GATEWAY_TOKEN`.

A2A requests map to the existing Message Bus workflow:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

The integration does not expose `message_bus`, `worker`, or `reviewer`, does not add direct communication, does not change Docker networks, does not change policy semantics, and does not add services or agents.

## Endoglin-to-Connexin Integration Package

Created the external integration test package for Endoglin calling Connexin through the authenticated A2A endpoint.

Created:

- `ENDOGLIN_CONNEXIN_INTEGRATION_TEST.md`
- `scripts/test_connexin_a2a_client.py`

The earlier filename typo `ENDOGIN_CONNEXIN_INTEGRATION_TEST.md` was corrected to `ENDOGLIN_CONNEXIN_INTEGRATION_TEST.md`.

The integration package documents:

- Connexin Agent Card URL
- Connexin `/a2a` URL
- required Bearer authentication
- example `message/send` JSON for `ticket_triage`
- expected response shape
- security boundaries
- supervisor questions
- success criteria

## Endoglin-Side Connexin CLI Client

Created the Endoglin-side CLI wrapper:

- `scripts/connexin_client.py`
- `ENDOGLIN_CONNEXIN_CLIENT_GUIDE.md`

The CLI uses only the Python standard library and is intended to be copied to Endoglin.

Default base URL:

```text
http://100.77.94.95:18080
```

Environment configuration:

- `CONNEXIN_BASE_URL` optionally overrides the default base URL
- `CONNEXIN_GATEWAY_TOKEN` is required for authenticated triage calls

CLI commands:

- `python3 scripts/connexin_client.py check`
- `python3 scripts/connexin_client.py triage --title "..." --description "..." --category "..."`
- `python3 scripts/connexin_client.py demo`

The recommended live meeting command is now:

```sh
python3 connexin_client.py demo
```

The `demo` command:

- checks `/health`
- fetches `/.well-known/agent-card.json`
- sends authenticated A2A `message/send`
- runs `ticket_triage`
- prints status, `trace_id`, `task_id`, reviewed result, and Message Bus path

Documentation was updated so `A2A_INTEGRATION_GUIDE.md` and `ENDOGLIN_CONNEXIN_INTEGRATION_TEST.md` point to the CLI demo as the preferred test path, with curl kept as a fallback.

Validation completed:

- `python3 -m compileall scripts`: PASS
- `scripts/connexin_client.py check` against local Connexin: PASS
- `scripts/connexin_client.py triage` against local Connexin: PASS
- `scripts/connexin_client.py demo` against local Connexin: PASS
- `verifier/a2a_validation.py`: PASS
- `verifier/auth_validation.py`: PASS
- `verifier/run_all.py`: overall PASS

No token values were printed or added to documentation.

## Later Completed Work: Offline Distribution, Luna Lab, and TGF-b Thabo Sandbox

After the Step 18/A2A handoff state, additional approved work was completed:

- Connexin signed offline bundle distribution was implemented as the primary distribution path.
- Offline install/update/rollback tooling was created under `distribution/`.
- Persistent Minisign public-key enrollment was added to the recipient CLI with `connexin trust-key --file PUBLIC_KEY_FILE` and `connexin trust-status`.
- Delivery-kit tooling was added for a signed CLI plus signed runtime bundle workflow.
- Release-version ordering was corrected to use SemVer precedence, including prerelease handling.
- Online bootstrap tooling for the existing signed `0.3.2` stable delivery kit was prepared without modifying signed artifacts.
- A dual-Luna lab demonstration was implemented and verified separately from the stable Connexin runtime.
- The Luna lab uses OpenRouter `openai/gpt-5.6-luna` with ZDR requirements and an SSH reverse tunnel for the approved cross-device demo path.
- The Luna lab is isolated from stable Connexin `0.3.2` and does not modify the stable runtime.
- A TGF-b one-command Luna demo launcher was added at `/home/omar/tgfb-luna-lab/tgfb-luna-demo` on the remote server.
- The Connexin-side lab command `./connexin-luna-lab` remains available locally.

Remote TGF-b thabo sandbox work was also completed:

- Remote project: `/home/omar/thabo-sandbox`
- Modified only:
  - `/home/omar/thabo-sandbox/Dockerfile`
  - `/home/omar/thabo-sandbox/docker-compose.yml`
  - `/home/omar/thabo-sandbox/thabo-entrypoint`
- Added password-protected `sudo` inside the `thabo-sandbox` container only.
- `thabo` is in the container `sudo` group.
- `sudo -n true` fails for `thabo`, proving a password is required.
- Host sudoers were not modified.
- No host-level `thabo` user was created.
- Docker socket, privileged mode, host network, host PID, and host IPC were not enabled.
- MIMIC remains read-only at `/datasets/mimiciv`.
- MIMIC remains read-only even for container root.
- OMOP remains available through the existing read-only PostgreSQL connection using `mimic-psql`.
- Resource discovery is created on container startup:
  - `/home/thabo/resources`
  - `/home/thabo/resources/mimiciv -> /datasets/mimiciv`
  - `/home/thabo/resources/README.txt`
- The generated README now preserves the exact working SQL examples with single quotes:

```text
mimic-psql -Atqc \
  "SELECT current_user, current_setting('transaction_read_only');"

mimic-psql -Atqc \
  "SELECT table_schema, count(*) FROM information_schema.tables WHERE table_schema IN ('hosp','icu','omop') GROUP BY table_schema ORDER BY table_schema;"
```

Latest remote verification for the README fix:

- `thabo-sandbox` healthy: PASS
- restart count: `0`
- SSH host-key fingerprint preserved: PASS
- generated README exact examples: PASS
- first README query: PASS, `thabo_ro|on`
- second README query: PASS, `hosp|19`, `icu|9`, `omop|60`
- no secret values were printed

## Current Architecture

Services:

- `gateway`: only public entrypoint, exposed on host port `18080`
- `message_bus`: internal policy enforcement, message delivery, ledger, and metrics service
- `worker`: internal role agent on `alpha_net`
- `reviewer`: internal role agent on `beta_net`

Networks:

- `gateway_net`: `gateway` + `message_bus`
- `alpha_net`: `worker` + `message_bus`
- `beta_net`: `reviewer` + `message_bus`

`worker` and `reviewer` do not share a Docker network.

## Current Baseline Flow

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

The active verified test path is:

```text
gateway -> message_bus -> worker
```

Direct `worker -> reviewer` network communication remains blocked.

## Current Verified Results

Latest known verified results after Step 8 manual validation:

- registry validation: PASS
- policy validation: PASS
- metrics validation: PASS
- connectivity: PASS
- isolation: PASS
- metrics_report: PASS
- overall: PASS

## Clean Step 8 Baseline Metrics File

Clean Step 8 baseline metrics are saved in:

```text
logs/fresh_step8_baseline_metrics.json
```

Use this as the bus-mediated baseline for future direct-route benchmark design or implementation.

## Review Gate Rules

Every future step must:

- read the review gate files before implementation
- identify the architecture gap being addressed
- define allowed files before editing
- preserve connectivity PASS, isolation PASS, metrics_report PASS, and overall PASS
- avoid unrelated features
- avoid architecture changes without approval
- run relevant compile and verifier checks
- complete post-implementation review

Codex may fix implementation bugs automatically, but architecture decisions require human approval.

## Next Step

Next possible step: ticket workflow refinement, egress enforcement planning, additional secret isolation review, formal threat model documentation, or further Step 11 hardening only after pre-review and explicit approval.

Other possible steps: further Step 11 hardening phases only after explicit approval, Step 9 implementation only after explicit approval, or a future approved documentation/design step.

Step 9 benchmark-only implementation is complete, but direct routing remains experimental and is not the default.
Further Step 11 hardening implementation beyond the completed Phase 1, Phase 2, Phase 3, and verifier/reporting phases has not started.
Future hardening phases remain approval-gated.

Any future direct route must remain:

- disabled by default
- explicitly policy-approved
- logged
- measurable
- reversible
- separate from the default Message Bus baseline

Do not implement direct communication unless explicitly approved.

## Must Not Change Without Approval

Do not change without explicit approval:

- Docker networks
- Message Bus architecture
- default Message Bus communication path
- direct agent-to-agent communication
- route policy semantics
- security model
- service list
- external dependencies or services such as Redis, Kafka, RabbitMQ, or Kubernetes
- project roadmap
- declaration that the architecture is final
