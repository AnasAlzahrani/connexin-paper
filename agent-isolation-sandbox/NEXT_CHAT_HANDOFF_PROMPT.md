# Next Chat Handoff Prompt

Copy and paste this prompt into the next ChatGPT/Codex conversation.

```text
You are working inside /root/agent-isolation-sandbox.

Follow the project Review Gate:
- Read ARCHITECTURE_REVIEW_GATE.md
- Read REVIEW_GATE_CHECKLIST.md
- Read REVIEW_GATE_POLICY.md
- Read ARCHITECTURE_DECISION_RECORD.md
- Read ARCHITECTURE_GAP_ANALYSIS.md
- Do not make architecture changes without approval.

Current project state:
- Step 3 Verifiable Sandboxing Core is DONE.
- Step 4 Literature / Community Review is DONE.
- Step 4.5 Architecture Decision Package is DONE.
- Review Gate is DONE.
- Step 5 Agent Capability Registry is DONE.
- Step 6 Policy-Based Route Validation is DONE.
- Step 7 Real Agent Roles is DONE.
- Step 8 Advanced Metrics + Latency Tracking is DONE.
- Step 9 Direct Controlled Route Benchmark Plan is DONE.
- Step 9 benchmark-only direct route implementation is DONE.
- Step 10 Architecture Comparison Plan is DONE.
- Step 11 Stronger Sandboxing / Hardening Plan is DONE.
- Step 11 Implementation Phase 1 low-risk container hardening is DONE.
- Step 11 Implementation Phase 2 resource and process limits is DONE.
- Step 11 Implementation Phase 3 read-only filesystem and explicit writable paths is DONE.
- Step 11 Phase 4A seccomp/AppArmor planning and verification design is DONE.
- Step 11 Phase 4B egress control planning is DONE.
- Step 11 Phase 4C hardening verifier tests is DONE.
- Step 11 Phase 4D egress verifier/report is DONE.
- Step 11 Phase 4E secret isolation verifier is DONE.
- Step 11 Phase 4F security boundary verifier is DONE.
- Step 12 Final Architecture Update / Roadmap Consolidation is DONE.
- Step 13A Ticket Triage Workflow Design is DONE.
- Step 13B Ticket Triage Workflow Implementation is DONE.
- Step 13C Ticket Workflow Evidence Report is DONE.
- Step 14B Workflow Trace / Audit Validation is DONE.
- Step 15B Ticket Workflow Metrics Report is DONE.
- Step 16B Supervisor Demo Script is DONE.
- Step 17B Final Supervisor Report is DONE.

Current services:
- gateway
- message_bus
- worker
- reviewer

Current default architecture:
- gateway is the only public entrypoint.
- message_bus is internal and remains the default communication path and policy enforcement point.
- worker is isolated on alpha_net.
- reviewer is isolated on beta_net.
- worker and reviewer do not share a Docker network.

Current baseline flow:
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway

Latest known Step 8 verification:
- python3 verifier/metrics_validation_test.py: PASS
- python3 verifier/run_all.py: PASS
- connectivity: PASS
- isolation: PASS
- metrics_report: PASS
- overall: PASS

Important current note:
- Clean Step 8 baseline metrics are saved in logs/fresh_step8_baseline_metrics.json.
- DIRECT_ROUTE_BENCHMARK_PLAN.md exists.
- docker-compose.direct-benchmark.yml exists.
- verifier/direct_route_benchmark.py exists.
- logs/direct_route_benchmark_results.json exists.
- ARCHITECTURE_COMPARISON_PLAN.md exists.
- ARCHITECTURE_COMPARISON_REPORT.md exists.
- SANDBOX_HARDENING_PLAN.md exists.
- SECURITY_PROFILE_PLAN.md exists.
- EGRESS_CONTROL_PLAN.md exists.
- verifier/hardening_validation.py exists.
- verifier/egress_validation.py exists.
- verifier/secret_isolation_validation.py exists.
- verifier/security_boundary_validation.py exists.
- FINAL_ARCHITECTURE_SUMMARY.md exists.
- ROADMAP_CONSOLIDATED.md exists.
- BASELINE_VERIFICATION_SUMMARY.md exists.
- WORKFLOW_DESIGN_TICKET_TRIAGE.md exists.
- TICKET_WORKFLOW_EVIDENCE_REPORT.md exists.
- WORKFLOW_TRACE_AUDIT_REPORT.md exists.
- WORKFLOW_METRICS_REPORT.md exists.
- SUPERVISOR_DEMO_SCRIPT.md exists.
- FINAL_SUPERVISOR_REPORT.md exists.
- metrics/workflow_ticket_report.py exists.
- verifier/workflow_ticket_validation.py exists.
- verifier/workflow_trace_validation.py exists.
- verifier/workflow_metrics_validation.py exists.
- Step 9 benchmark-only implementation exists and is separate from the default baseline.
- Further Step 11 hardening phases have not started.
- Phase 1 hardening runs services as non-root users.
- Phase 1 hardening enables cap_drop ALL for all services.
- Phase 1 hardening enables no-new-privileges for all services.
- Existing log ownership was fixed with chown -R 10001:10001 logs so non-root message_bus can write logs/message_ledger.jsonl.
- Phase 2 hardening adds memory, CPU, and PID/process limits.
- gateway: mem_limit 256m, cpus 0.50, pids_limit 128.
- message_bus: mem_limit 512m, cpus 1.00, pids_limit 256.
- worker: mem_limit 256m, cpus 0.50, pids_limit 128.
- reviewer: mem_limit 256m, cpus 0.50, pids_limit 128.
- Phase 1 hardening remains active.
- Phase 2 validation passed: registry PASS, policy PASS, metrics PASS, run_all PASS, overall PASS.
- Phase 3 hardening adds read-only root filesystems for all services.
- Phase 3 hardening mounts /tmp as tmpfs for all services.
- Phase 3 hardening keeps message_bus /app/logs as the explicit writable bind mount for logs/message_ledger.jsonl.
- Phase 3 validation passed: registry PASS, policy PASS, metrics PASS, run_all PASS, overall PASS.
- Phase 1, Phase 2, and Phase 3 hardening are still not full sandboxing.
- Phase 4A is design-only and does not implement seccomp/AppArmor.
- Phase 4B is design-only and does not implement egress restrictions.
- Phase 4C hardening verifier passed.
- Phase 4C report-only findings: seccomp active, AppArmor docker-default enforce, external egress reachable.
- Phase 4D egress verifier passed required internal allowed/denied path checks.
- Phase 4D external egress checks are report-only; external egress was reachable for gateway, message_bus, worker, and reviewer because enforcement is not implemented.
- Phase 4E secret isolation verifier checks Compose secrets, suspicious bind mounts, common secret files, and secret-like environment variable names without printing values or file contents.
- Phase 4E validation passed: secret isolation PASS, hardening_validation.py PASS, egress_validation.py PASS, run_all.py overall PASS.
- No secret exposure was found by the enforced checks.
- Phase 4F security boundary verifier performs non-destructive checks for privileged mode, Docker socket exposure, sensitive host mounts, device mounts, hardening controls, non-root runtime users, root filesystem write denial, `/tmp` writes, and `message_bus` `/app/logs` writes.
- Phase 4F report-only findings include seccomp status, AppArmor status, runtime metadata, namespace entries, and external egress behavior.
- Phase 4F does not run real container escape exploits, kernel exploits, privilege-escalation attempts, Docker socket abuse, or host filesystem writes.
- Phase 4F validation passed: security boundary PASS, hardening_validation.py PASS, egress_validation.py PASS, secret_isolation_validation.py PASS, run_all.py overall PASS.
- Remaining sandboxing gaps: egress enforcement not implemented, custom seccomp/AppArmor not implemented, real escape testing intentionally not implemented, image-layer/dependency vulnerability scanning not implemented, no formal threat model document yet.
- Direct `worker -> reviewer` connectivity is available only when `docker-compose.direct-benchmark.yml` is explicitly used.
- The default `docker-compose.yml` topology remains unchanged, and `verifier/run_all.py` remains the default Message Bus baseline.
- Step 9 benchmark run completed: default blocked PASS, benchmark override allowed PASS, report written, default restored, egress PASS, hardening PASS, secret isolation PASS, security boundary PASS, run_all overall PASS.
- Step 9 post-implementation review is DONE: benchmark succeeded, direct routing remains benchmark-only/experimental, Message Bus remains the verified default baseline, and direct routing should not become default based on this benchmark alone.
- ARCHITECTURE_COMPARISON_REPORT.md compares Message Bus against the direct benchmark. It concludes direct route was faster in the small benchmark, but Message Bus remains the verified default baseline because it preserves policy enforcement, ledger events, metrics, routing control, and clearer isolation.
- ARCHITECTURE_COMPARISON_REPORT.md is DONE.
- Architecture comparison results: samples 10, direct avg 29.92 ms, bus avg 50.118 ms.
- Direct route remains experimental and benchmark-only.
- Message Bus remains the verified default baseline.
- Direct route should not become default based on this small benchmark.
- Future work: more samples, load testing, richer trace/audit comparison, failure-mode comparison.
- Step 12 was documentation-only and did not change runtime behavior.
- Step 13A is documentation-only and did not change runtime behavior.
- Step 13A selected ticket triage with reviewer approval as the first simple workflow design.
- Planned Step 13 workflow remains Message Bus mediated: gateway -> message_bus -> worker, worker -> message_bus -> reviewer, reviewer -> message_bus -> gateway.
- Step 13A did not add new agents, new services, Docker network changes, external APIs, LLM calls, direct routes, or workflow runtime code.
- Step 13B ticket triage workflow implementation is complete.
- Future ticket workflow changes should be treated as refinement or expansion and require pre-review plus explicit approval.
- Any future workflow refinement must preserve Message Bus as the default path, no direct route in the workflow, no Docker network changes, no new agents/services, no external APIs/LLM calls unless explicitly approved, and the default verifier baseline.
- Step 13B is implemented as a rule-based Message Bus workflow.
- Step 13B added `POST /run-ticket-workflow`, worker ticket triage processing, reviewer approval, policy message types, and `verifier/workflow_ticket_validation.py`.
- Step 13B uses only Message Bus path: gateway -> message_bus -> worker, worker -> message_bus -> reviewer, reviewer -> message_bus -> gateway.
- Step 13B did not add direct routes, Docker network changes, new agents/services, external APIs, LLM calls, Message Bus architecture changes, or hardening changes.
- Step 13B validation passed: compileall PASS, registry PASS, policy PASS, workflow ticket PASS, hardening PASS, egress PASS, secret isolation PASS, security boundary PASS, run_all overall PASS.
- Step 13B post-implementation review is DONE: ticket triage workflow is implemented, uses only Message Bus-mediated communication, preserves the sandbox baseline, and is ready to mark as DONE.
- Step 13C is documentation-only and did not change runtime behavior.
- Step 13C created `TICKET_WORKFLOW_EVIDENCE_REPORT.md`.
- Step 13C documents ticket workflow evidence: `POST /run-ticket-workflow`, `ticket_triage_request`, `ticket_triage_draft`, `ticket_triage_result`, rule-based worker triage, and reviewer approval/adjustment.
- Step 13C records validation evidence: workflow ticket PASS, registry PASS, policy PASS, hardening PASS, egress PASS, secret isolation PASS, security boundary PASS, and run_all overall PASS.
- Step 13C confirms the ticket workflow is implemented and verified while Message Bus remains the default architecture.
- Step 14B is verifier/report-only and did not change runtime behavior.
- Step 14B created `verifier/workflow_trace_validation.py` and `WORKFLOW_TRACE_AUDIT_REPORT.md`.
- Step 14B validates a fresh ticket workflow trace by filtering ledger events to the returned `trace_id` and `task_id`.
- Step 14B verifies delivered events for `gateway -> worker` / `ticket_triage_request`, `worker -> reviewer` / `ticket_triage_draft`, and `reviewer -> gateway` / `ticket_triage_result`.
- Step 14B verifies trace/task continuity, expected delivered event order, ack events, no denied events in the successful trace, direct `worker -> reviewer` remains blocked, and final gateway result has reviewed status, priority, and recommended action.
- Step 14B notes a limitation: ledger events store routing/audit metadata but not full payload bodies, so exact final payload comparison against ledger contents is not available without a future runtime change.
- Step 14B validation passed: compileall PASS, workflow trace PASS, workflow ticket PASS, registry PASS, policy PASS, hardening PASS, egress PASS, secret isolation PASS, security boundary PASS, run_all overall PASS.
- Step 14B post-implementation review is DONE: trace/audit validation satisfied its goal, required files exist, trace_id/task_id continuity and expected ledger events were verified, no denied event appears in the successful trace, direct `worker -> reviewer` remains blocked, run_all returned overall PASS, and Step 14B is ready to mark as DONE.
- Remaining Step 14B limitation: payload-level audit is incomplete because ledger events store routing/audit metadata, not full payload bodies.
- Step 15B is report/verifier-only and did not change runtime behavior.
- Step 15B created `metrics/workflow_ticket_report.py`, `verifier/workflow_metrics_validation.py`, and `WORKFLOW_METRICS_REPORT.md`.
- Step 15B reports ticket workflow metrics from ledger metadata: total/complete/incomplete traces, delivered and acked events by message type, route counts, denied workflow events, direct-route usage inside workflow traces, policy decision latency, ack latency, approximate workflow duration, and trace IDs included.
- Step 15B explicitly does not infer payload-level metrics such as priority distribution or approved/adjusted distribution because ledger events store routing/audit metadata, not full payload bodies.
- Step 15B validation passed: compileall PASS, workflow metrics report PASS, workflow metrics validation PASS, workflow trace PASS, workflow ticket PASS, registry PASS, policy PASS, hardening PASS, egress PASS, secret isolation PASS, security boundary PASS, run_all overall PASS.
- Step 15B current report result at implementation time: total workflow traces 4, complete workflow traces 4, incomplete workflow traces 0, direct-route usage inside workflow traces 0.
- Step 15B post-implementation review is DONE: workflow metrics reporting satisfied its goal, required files exist, report and validator passed, workflow trace and ticket validations passed, hardening/security verifiers passed, run_all returned overall PASS, payload-level metrics remain unavailable from ledger metadata, and Step 15B is ready to mark as DONE.
- Step 16B is documentation-only and did not change runtime behavior.
- Step 16B created `SUPERVISOR_DEMO_SCRIPT.md`.
- Step 16B provides a supervisor walkthrough for architecture, hardening, ticket workflow, trace/audit validation, workflow metrics, direct-route benchmark conclusion, and final project conclusion.
- Step 16B says not to rerun the direct-route benchmark unless the supervisor explicitly asks.
- Step 16B post-implementation review is DONE: the supervisor demo script exists, covers architecture, hardening, ticket workflow, trace/audit validation, workflow metrics, and direct-route benchmark conclusion, explicitly avoids claiming full sandboxing, keeps direct route experimental only, made no runtime/Docker Compose/network/policy/verifier changes, and is ready to mark as DONE.
- Step 17B is documentation-only and did not change runtime behavior.
- Step 17B created `FINAL_SUPERVISOR_REPORT.md`.
- Step 17B summarizes the full project: executive summary, goal, architecture, implementation, validation results, ticket workflow evidence, trace/audit evidence, workflow metrics, direct-route benchmark, hardening, limitations, future work, and final conclusion.
- Step 17B states the project is a verified hardened Message Bus-based agent sandbox baseline with a real workflow, but not a final production architecture.
- Step 17B made no runtime, Docker Compose, network, policy, verifier, service, agent, direct communication, or architecture-decision changes.
- Step 17B post-implementation review is DONE: the final supervisor report exists, summarizes architecture/implementation/validation/hardening/workflow/trace/metrics/benchmark/limitations/future work, avoids overclaiming full sandboxing or production readiness, keeps Message Bus as default and direct route experimental, made no runtime/Docker Compose/network/policy/verifier changes, and is ready to mark as DONE.
- Step 18B Secure Connexin Gateway Authentication is implemented.
- Step 18B protects `POST /run-test` and `POST /run-ticket-workflow` with `Authorization: Bearer <token>` using `CONNEXIN_GATEWAY_TOKEN`.
- Step 18B keeps `GET /health` public.
- Step 18B created `verifier/auth_validation.py`.
- Step 18B updated gateway-calling verifiers to use the configured token without printing token values.
- Step 18B does not add A2A, internal Message Bus auth, direct communication, Docker network changes, service changes, port changes, new agents, new services, or policy semantic changes.
- Step 18B validation passed: compileall PASS, auth PASS, registry PASS, policy PASS, workflow ticket PASS, workflow trace PASS, workflow metrics PASS, metrics PASS, hardening PASS, egress PASS, secret isolation PASS, security boundary PASS, and `verifier/run_all.py` overall PASS.
- Connexin A2A Gateway Integration is implemented for the current `ticket_triage` use case.
- A2A endpoints added on `gateway`: `GET /.well-known/agent-card.json` and authenticated `POST /a2a`.
- `/a2a` supports only `message/send` for `ticket_triage` and uses `Authorization: Bearer <token>` from `CONNEXIN_GATEWAY_TOKEN`.
- A2A requests map to the existing Message Bus workflow and do not expose `message_bus`, `worker`, or `reviewer`.
- Created `A2A_INTEGRATION_GUIDE.md` and `verifier/a2a_validation.py`.
- A2A integration does not add direct communication, Docker network changes, service changes, port changes, policy semantic changes, Discord, MCP, streaming, push notifications, task cancellation, task listing, or multi-turn flows.
- Endoglin-to-Connexin integration package is created.
- Corrected filename: `ENDOGLIN_CONNEXIN_INTEGRATION_TEST.md`; the typo `ENDOGIN_CONNEXIN_INTEGRATION_TEST.md` should not be used.
- `scripts/test_connexin_a2a_client.py` exists as a basic external-style A2A test client.
- Endoglin-side CLI wrapper exists at `scripts/connexin_client.py`.
- CLI guide exists at `ENDOGLIN_CONNEXIN_CLIENT_GUIDE.md`.
- `A2A_INTEGRATION_GUIDE.md` and `ENDOGLIN_CONNEXIN_INTEGRATION_TEST.md` now recommend `python3 connexin_client.py demo` as the preferred live meeting test path, with curl kept as fallback.
- `scripts/connexin_client.py` uses only Python standard library.
- `scripts/connexin_client.py` default base URL is `http://100.77.94.95:18080`, overrideable with `CONNEXIN_BASE_URL`.
- `scripts/connexin_client.py` requires `CONNEXIN_GATEWAY_TOKEN` for authenticated triage/demo calls and must never print token values.
- CLI commands: `check`, `triage`, and `demo`.
- `demo` checks `/health`, fetches the Agent Card, sends authenticated A2A `message/send`, runs `ticket_triage`, and prints status, trace/task IDs, reviewed result, and Message Bus path.
- Endoglin CLI validation passed locally: compileall PASS, check PASS, triage PASS, demo PASS, a2a PASS, auth PASS, and `verifier/run_all.py` overall PASS.
- Additional later work exists beyond this older Step 18 handoff:
- Connexin signed offline bundle distribution is the primary distribution path.
- Distribution tooling lives under `distribution/` and supports signed offline install/update/rollback workflows.
- Recipient CLI persistent Minisign trust enrollment exists: `connexin trust-key --file PUBLIC_KEY_FILE` and `connexin trust-status`.
- Delivery-kit tooling exists for signed CLI plus signed runtime bundle delivery.
- Version ordering was corrected to SemVer precedence, including prerelease-to-stable behavior.
- Online bootstrap tooling for the signed `0.3.2` stable delivery kit was prepared without modifying signed artifacts.
- A dual-Luna lab demonstration was implemented separately from stable Connexin.
- The Luna lab uses OpenRouter `openai/gpt-5.6-luna` with ZDR requirements and a restricted SSH reverse tunnel for the approved demo path.
- The Luna lab is isolated from stable Connexin `0.3.2` and must not be treated as a stable runtime change.
- Connexin-side lab command exists locally: `./connexin-luna-lab`.
- TGF-b-side one-command demo launcher exists remotely: `/home/omar/tgfb-luna-lab/tgfb-luna-demo`.
- Remote TGF-b thabo sandbox work is complete.
- Remote project: `/home/omar/thabo-sandbox`.
- Modified remote files only: `Dockerfile`, `docker-compose.yml`, and `thabo-entrypoint`.
- `thabo-sandbox` now has password-protected `sudo` inside the container only.
- Host sudoers were not modified, no host-level `thabo` user was created, and no host-level sudo was granted.
- `thabo` belongs to the container `sudo` group.
- `sudo -n true` as `thabo` fails, proving passwordless sudo is not enabled.
- `security_opt: no-new-privileges:true` was removed only for `thabo-sandbox` because password-protected sudo requires setuid privilege transition inside the container.
- The container remains not privileged, without Docker socket, host network, host PID, or host IPC.
- MIMIC remains read-only at `/datasets/mimiciv`, including for container root.
- OMOP remains accessible only through the existing read-only PostgreSQL connection using `mimic-psql`.
- Resource discovery is generated at container startup:
  - `/home/thabo/resources`
  - `/home/thabo/resources/mimiciv -> /datasets/mimiciv`
  - `/home/thabo/resources/README.txt`
- The generated README now contains the exact working SQL examples with preserved single quotes:

```text
mimic-psql -Atqc \
  "SELECT current_user, current_setting('transaction_read_only');"

mimic-psql -Atqc \
  "SELECT table_schema, count(*) FROM information_schema.tables WHERE table_schema IN ('hosp','icu','omop') GROUP BY table_schema ORDER BY table_schema;"
```

- Latest remote README fix verification:
  - `thabo-sandbox` healthy: PASS
  - restart count `0`
  - SSH host-key fingerprint preserved: PASS
  - generated README exact examples: PASS
  - first README query: PASS, `thabo_ro|on`
  - second README query: PASS, `hosp|19`, `icu|9`, `omop|60`
  - no secret values were printed
- Direct communication must not be implemented unless explicitly approved.
- Further hardening must not be implemented unless explicitly approved.
- Future hardening phases remain approval-gated.

Next task:
Perform ticket workflow refinement, egress enforcement planning, additional secret isolation review, formal threat model documentation, further Step 11 hardening, or direct-route benchmark analysis only after pre-review and explicit approval.

Do NOT make direct communication the default.
Do NOT modify runtime code unless explicitly requested.
Do NOT modify Docker Compose.
Do NOT change Docker networks.
Do NOT add new agents.
Do NOT add new services.
Do NOT add external services.
Do NOT add a use case.
Do NOT expand the ticket triage workflow unless explicitly approved.
Do NOT change Message Bus architecture.
Do NOT make direct communication the default.
Do NOT implement further hardening unless explicitly approved.
Do NOT implement egress restrictions unless explicitly approved.

If asked to run the direct-route benchmark, use the benchmark override only, restore default Compose afterward, and confirm `verifier/egress_validation.py` and `verifier/run_all.py` pass after restore.

If asked to implement further Step 11 hardening, stop first and confirm whether sandbox hardening changes are explicitly approved, because they may affect the security model and Docker runtime constraints.

Use FINAL_SUPERVISOR_REPORT.md, FINAL_ARCHITECTURE_SUMMARY.md, ROADMAP_CONSOLIDATED.md, BASELINE_VERIFICATION_SUMMARY.md, DIRECT_ROUTE_BENCHMARK_PLAN.md, ARCHITECTURE_COMPARISON_PLAN.md, ARCHITECTURE_COMPARISON_REPORT.md, WORKFLOW_DESIGN_TICKET_TRIAGE.md, TICKET_WORKFLOW_EVIDENCE_REPORT.md, WORKFLOW_TRACE_AUDIT_REPORT.md, WORKFLOW_METRICS_REPORT.md, SUPERVISOR_DEMO_SCRIPT.md, SANDBOX_HARDENING_PLAN.md, SECURITY_PROFILE_PLAN.md, EGRESS_CONTROL_PLAN.md, metrics/workflow_ticket_report.py, verifier/workflow_ticket_validation.py, verifier/workflow_trace_validation.py, verifier/workflow_metrics_validation.py, verifier/hardening_validation.py, verifier/egress_validation.py, verifier/secret_isolation_validation.py, verifier/security_boundary_validation.py, and logs/fresh_step8_baseline_metrics.json as context for future architecture work.
```
