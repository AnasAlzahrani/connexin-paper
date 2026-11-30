# Final Supervisor Report

## 1. Executive Summary

This project built a verified baseline for an agent isolation sandbox.

The system uses `gateway` as the only public entrypoint, an internal `message_bus` as the default communication and policy enforcement path, and two isolated role agents: `worker` and `reviewer`.

The project now demonstrates:

- Message Bus-mediated agent communication
- policy-backed route validation
- ledger-based audit evidence
- advanced metrics
- container hardening controls
- automated verifiers
- a simple ticket triage workflow
- trace/audit validation for that workflow
- workflow metrics from ledger metadata
- a benchmark-only comparison against direct communication

The current system is a verified hardened Message Bus-based baseline. It is not a final production architecture and should not be described as fully sandboxed.

## 2. Project Goal

The goal was to create a small but verifiable agent isolation sandbox with:

- public access only through `gateway`
- internal communication mediated by `message_bus`
- isolated `worker` and `reviewer` services
- policy validation before message delivery
- auditable ledger events
- metrics for verification and architecture comparison
- container hardening checks
- a simple real workflow to prove practical task flow

## 3. Current Architecture

Current default architecture:

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

Architecture summary:

- `gateway` is the only public entrypoint.
- `message_bus` is internal and remains the default communication path.
- `worker` and `reviewer` are isolated on separate Docker networks.
- `worker` and `reviewer` do not share a default Docker network.
- Route validation is policy-backed through `policies/agent_capabilities.json`.
- Delivered, denied, and acked events are recorded in the ledger.
- Direct `worker -> reviewer` communication remains experimental only.

The benchmark-only direct route exists only when `docker-compose.direct-benchmark.yml` is explicitly used. It is not part of the default baseline.

## 4. What Was Implemented

Implemented project capabilities:

- Agent Capability Registry
- policy-based route validation
- role-based agents: `worker` and `reviewer`
- Message Bus publish/retrieve/ack flow
- JSONL message ledger
- ledger hydration on restart
- advanced metrics and latency tracking
- low-risk container hardening
- hardening, egress, secret isolation, and security boundary verifiers
- rule-based ticket triage workflow
- workflow trace/audit validation
- workflow-specific metrics report
- benchmark-only direct-route experiment
- architecture comparison report
- supervisor demo script

Hardening implemented:

- non-root service users
- `cap_drop: ALL`
- `no-new-privileges`
- memory limits
- CPU limits
- PID/process limits
- read-only container filesystems
- `/tmp` tmpfs
- explicit writable `/app/logs` mount for `message_bus` ledger persistence

## 5. Validation Summary

Latest documented validation results include:

- registry validation: PASS
- policy validation: PASS
- workflow ticket validation: PASS
- workflow trace validation: PASS
- workflow metrics validation: PASS
- hardening validation: PASS
- egress validation: PASS
- secret isolation validation: PASS
- security boundary validation: PASS
- `verifier/run_all.py`: overall PASS

The baseline verifier confirms:

- allowed Message Bus communication succeeds
- invalid routes are denied
- direct `worker -> reviewer` default network access is blocked
- ledger and metrics reporting are available

## 6. Ticket Workflow Evidence

The implemented workflow is ticket triage with reviewer approval.

Workflow path:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

Implemented workflow elements:

- `POST /run-ticket-workflow`
- `ticket_triage_request`
- `ticket_triage_draft`
- `ticket_triage_result`
- rule-based worker triage
- reviewer approval or adjustment

The workflow proves that the architecture can support a useful role-based task flow while preserving the Message Bus baseline and avoiding direct agent-to-agent communication.

## 7. Trace / Audit Evidence

Trace/audit validation proves:

- `trace_id` continuity across the workflow
- `task_id` continuity across the workflow
- expected delivered ledger events exist:
  - `gateway -> worker` with `ticket_triage_request`
  - `worker -> reviewer` with `ticket_triage_draft`
  - `reviewer -> gateway` with `ticket_triage_result`
- ack events exist for workflow messages
- no denied event appears inside the successful workflow trace
- direct `worker -> reviewer` network access remains blocked

Important limitation: ledger events currently store routing/audit metadata, not full payload bodies. Exact payload-level audit requires future approved changes.

## 8. Workflow Metrics Evidence

Workflow metrics are computed from `logs/message_ledger.jsonl`.

At Step 15B implementation time, the workflow metrics report showed:

- total workflow traces: `4`
- complete workflow traces: `4`
- incomplete workflow traces: `0`
- direct-route usage inside workflow traces: `0`
- delivered `ticket_triage_request`: `4`
- delivered `ticket_triage_draft`: `4`
- delivered `ticket_triage_result`: `4`

The report also computes:

- delivered events by message type
- acked events by message type
- route counts
- denied events inside workflow traces
- policy decision latency summary
- ack latency summary
- approximate workflow duration summary
- trace IDs included

Payload-level metrics are unavailable because the ledger stores metadata, not full payload bodies. The system does not infer priority distribution, approval/adjustment distribution, ticket category distribution, or exact payload comparisons.

## 9. Direct Route Benchmark

A benchmark-only direct route experiment compared:

- Message Bus path: `worker -> message_bus -> reviewer`
- direct benchmark path: `worker -> reviewer`

Benchmark results:

- samples: `10`
- direct average latency: `29.92 ms`
- bus-mediated average latency: `50.118 ms`

The direct route was faster in this small benchmark, but the result is limited. The direct route was benchmark-only, used a separate Compose override, and does not provide the same default policy, ledger, metrics, and isolation properties as the Message Bus path.

Decision:

- Direct route remains experimental.
- Direct route is not the default.
- Message Bus remains the verified default baseline.

## 10. Hardening Summary

The project added several container hardening controls:

- services run as non-root users
- Linux capabilities are dropped with `cap_drop: ALL`
- `no-new-privileges` is enabled
- memory limits are configured
- CPU limits are configured
- PID/process limits are configured
- root filesystems are read-only
- `/tmp` is mounted as tmpfs
- `message_bus` keeps explicit writable `/app/logs` for ledger persistence

Hardening/security verifiers check:

- non-root execution
- dropped capabilities
- no privileged mode
- no Docker socket mount
- no sensitive host mounts
- read-only root filesystem behavior
- `/tmp` write behavior
- `message_bus` log write behavior
- secret exposure indicators
- required internal reachability
- blocked default direct agent paths

These controls materially improve the baseline, but they do not prove full sandboxing.

## 11. Limitations

The system should not be overclaimed.

Known limitations:

- not fully sandboxed
- no egress enforcement
- no custom seccomp profile
- no custom AppArmor profile
- no real container escape testing
- no image-layer or dependency vulnerability scanning
- no production authentication model
- no production authorization model beyond local route policy
- no production durability, replay, or queue backpressure
- no payload-level audit
- no payload-level workflow metrics
- not a production ticketing system
- direct route remains experimental only

## 12. Future Work

Recommended future work:

- run more direct-route benchmark samples
- test benchmark behavior under load
- compare failure modes between bus and direct communication
- add richer trace/audit fields
- consider payload hashes or structured payload audit metadata
- decide whether egress enforcement should be implemented
- evaluate custom seccomp/AppArmor only with approval
- add a formal threat model document
- address production concerns later:
  - authentication
  - authorization
  - replay
  - durability
  - backpressure
  - dependency and image scanning

All architecture or security-model changes should remain approval-gated.

## 13. Final Conclusion

The project is now a verified hardened Message Bus-based agent sandbox baseline with a real workflow.

It demonstrates policy-backed routing, isolated role agents, ledger-based audit evidence, workflow traceability, workflow metrics, and container hardening checks.

Message Bus remains the default architecture because it provides policy enforcement, auditability, metrics, routing control, and a clear isolation model.

The architecture is not final and should not be described as production-ready or fully sandboxed. It is a strong verified baseline for controlled future expansion.
