# Workflow Metrics Report

## Purpose

This report summarizes Step 15B ticket workflow metrics.

The goal is to make workflow-specific metrics available from the existing Message Bus ledger without changing runtime behavior, Docker Compose, Docker networks, Message Bus behavior, policy semantics, services, agents, direct communication, or `verifier/run_all.py`.

## Metrics Computed

`metrics/workflow_ticket_report.py` computes metrics from `logs/message_ledger.jsonl` for these ticket workflow message types:

- `ticket_triage_request`
- `ticket_triage_draft`
- `ticket_triage_result`

The report groups workflow traces by `trace_id` and `task_id` and reports:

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

## Results From Current Ledger

At Step 15B implementation time, the current ledger includes ticket workflow traces created by the workflow and trace validators.

Run:

```sh
python3 metrics/workflow_ticket_report.py
```

Validate:

```sh
python3 verifier/workflow_metrics_validation.py
```

Expected validation result:

- workflow metrics report runs successfully
- at least one complete workflow trace exists
- `ticket_triage_request`, `ticket_triage_draft`, and `ticket_triage_result` are present
- direct-route usage inside workflow traces is `0`
- payload-level metrics are explicitly marked unavailable

## Limitations

The ledger stores routing and audit metadata, not full message payload bodies.

Because of that, the workflow metrics report does not infer:

- priority distribution
- approved vs adjusted distribution
- recommended action categories
- worker rationale categories
- ticket category distribution
- exact payload comparison between worker draft and reviewer result

Those metrics require a separately approved runtime change to record structured payload audit metadata, payload snapshots, or payload hashes.

## Decision

Workflow metrics reporting is available from ledger metadata.

Payload-level workflow metrics remain unavailable until a future approved audit-data change.
