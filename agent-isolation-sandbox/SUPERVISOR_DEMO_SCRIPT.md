# Supervisor Demo Script

## 1. Demo Goal

This demo shows the current verified agent sandbox baseline:

- sandbox architecture
- container hardening status
- ticket triage workflow
- trace/audit validation
- workflow metrics
- direct-route benchmark conclusion

The demo should make clear that the Message Bus remains the verified default architecture and that direct communication remains experimental only.

## 2. One-Minute Summary

The system has one public entrypoint: `gateway`.

`message_bus` is internal and remains the default communication path and policy enforcement point.

`worker` and `reviewer` are isolated on separate Docker networks and do not share a default network.

The ticket workflow runs through Message Bus only:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

Hardening and verifier checks pass. The direct route benchmark showed direct communication can be faster in a small benchmark, but it remains experimental and is not the default.

## 3. Demo Order

1. Show architecture summary.
2. Show current containers.
3. Run baseline verifier.
4. Run hardening and security verifiers.
5. Run ticket workflow verifier.
6. Run trace/audit verifier.
7. Run workflow metrics report.
8. Show architecture comparison report.

## 4. Commands to Run

Show current containers:

```sh
docker compose ps
```

Run baseline verifier:

```sh
python3 verifier/run_all.py
```

Run hardening and security verifiers:

```sh
python3 verifier/hardening_validation.py
python3 verifier/security_boundary_validation.py
python3 verifier/secret_isolation_validation.py
python3 verifier/egress_validation.py
```

Run ticket workflow verifier:

```sh
python3 verifier/workflow_ticket_validation.py
```

Run trace/audit verifier:

```sh
python3 verifier/workflow_trace_validation.py
```

Run workflow metrics report:

```sh
python3 metrics/workflow_ticket_report.py
python3 verifier/workflow_metrics_validation.py
```

Show architecture comparison report:

```sh
cat ARCHITECTURE_COMPARISON_REPORT.md
```

Do not rerun the direct-route benchmark unless the supervisor explicitly asks.

## 5. Files to Show

Primary supervisor files:

- `FINAL_ARCHITECTURE_SUMMARY.md`
- `TICKET_WORKFLOW_EVIDENCE_REPORT.md`
- `WORKFLOW_TRACE_AUDIT_REPORT.md`
- `WORKFLOW_METRICS_REPORT.md`
- `ARCHITECTURE_COMPARISON_REPORT.md`
- `PROJECT_STATE.md`

## 6. What to Say

What was built:

- We built a small verified agent isolation sandbox with `gateway`, `message_bus`, `worker`, and `reviewer`.
- All default workflow communication goes through `message_bus`.
- The system has policy-backed routing, ledger events, metrics, verifiers, and a simple ticket triage workflow.

Why Message Bus remains default:

- Message Bus gives one enforcement and audit point.
- It records delivered and denied messages.
- It keeps routing policy, metrics, and traceability centralized.
- It preserves a clear default isolation story.

What hardening was added:

- Services run as non-root.
- Linux capabilities are dropped with `cap_drop: ALL`.
- `no-new-privileges` is enabled.
- Memory, CPU, and PID limits are configured.
- Root filesystems are read-only.
- `/tmp` is tmpfs.
- `message_bus` has the explicit writable `/app/logs` mount for ledger persistence.

What the ticket workflow proves:

- The architecture can run a useful role-based workflow without adding direct communication.
- `gateway` submits a ticket request.
- `worker` performs simple rule-based triage.
- `reviewer` approves or adjusts the result.
- `gateway` returns the reviewed response.

What trace/audit validation proves:

- A workflow can be traced by `trace_id` and `task_id`.
- The expected ledger events exist for request, draft, and result.
- No denied event is part of the successful workflow trace.
- Direct `worker -> reviewer` network access remains blocked.

What the metrics prove:

- Workflow traces can be counted from the ledger.
- Complete and incomplete workflow traces can be reported.
- Delivered and acked workflow messages can be counted.
- Route counts and latency summaries are available from ledger metadata.
- Direct-route usage inside workflow traces is `0`.

What the direct-route benchmark showed:

- In a small benchmark, direct `worker -> reviewer` communication had lower average latency than bus-mediated publish.
- Direct average: `29.92 ms`.
- Bus average: `50.118 ms`.
- Samples: `10`.
- This is useful evidence, but not enough to make direct communication the default.

Why direct route remains experimental:

- Direct routes reduce the simplicity of centralized policy and audit.
- Message Bus provides route control, ledger events, metrics, and clearer isolation.
- Direct communication should remain benchmark-only unless separately approved and redesigned with stronger controls.

## 7. What Not to Claim

Do not claim:

- the system is fully sandboxed
- direct route is the default
- this is a production ticketing system
- payload-level audit is available
- payload-level workflow metrics are available

Do not expose:

- secrets
- raw environment variable values
- unnecessary raw ledger dumps

## 8. Expected Final Statement

The current system is a verified baseline for agent isolation and Message Bus-mediated coordination. It demonstrates policy-backed routing, audit ledger evidence, workflow execution, trace validation, workflow metrics, and container hardening checks. Message Bus remains the default architecture. Direct communication remains experimental, and the system should not be described as fully sandboxed until remaining hardening gaps such as egress enforcement, custom seccomp/AppArmor, and deeper escape testing are addressed.
