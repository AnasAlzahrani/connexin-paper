# A2A Local Simulation Post-Implementation Review

## A. Cause of Initial Baseline FAIL

Result: PASS - the initial baseline `overall: FAIL` was caused by the Codex command sandbox/network permission boundary, not by an actual Connexin baseline failure.

Evidence:

- The early non-escalated `python3 verifier/run_all.py` output included:
  - `FAIL: <urlopen error [Errno 1] Operation not permitted>`
  - `FAIL: worker could not reach message_bus`
  - `overall: FAIL`
- A targeted non-escalated localhost socket check reproduced the same `PermissionError: [Errno 1] Operation not permitted`.
- Re-running the same baseline verifier with normal local Docker/network access returned:
  - `connectivity: PASS`
  - `isolation: PASS`
  - `metrics_report: PASS`
  - `overall: PASS`
- The baseline was run again after the local simulation and still returned `overall: PASS`.

Decision: the initial failure was a Codex sandbox/network permission issue. It was not a transient container failure and not an actual baseline architecture failure.

## B. Exact Trace/Task Equality Results

Result: PASS.

`verifier/a2a_local_simulation_validation.py` was updated so it now sends known trace/task IDs and verifies exact equality on the returned response.

Verified:

- worker -> reviewer:
  - returned `trace_id` exactly equals sent `trace_id`
  - returned `task_id` exactly equals sent `task_id`
  - exact-ID message/send status is `delivered`
  - transport latency is recorded
- reviewer -> worker:
  - returned `trace_id` exactly equals sent `trace_id`
  - returned `task_id` exactly equals sent `task_id`
  - exact-ID message/send status is `delivered`
  - transport latency is recorded

The old weaker check that IDs were merely present is no longer the only proof.

## C. Secret Leakage Review

Result: PASS.

Checks performed:

- `.env.a2a.local` exists with mode `600`.
- Runtime logs for `worker_device`, `reviewer_device`, and `transport_router` were scanned without printing log contents.
- No `Authorization` header markers were found in runtime logs.
- No local Bearer token values were found in runtime logs.
- Validation output prints route, status, and latency metadata only; it does not print environment values.
- The router does not persist request payloads.
- No token values are included in this report.

Notes:

- The verifier intentionally uses environment variables inside containers to construct authenticated requests, but it does not print those values.
- The router forwards `Authorization` in memory and does not log or store it.

## D. Router Statelessness And Routing Review

Result: PASS.

Router behavior reviewed in `a2a_local/transport_router.py`:

- Stateless HTTP forwarder.
- No task queue.
- No ledger.
- No persistence layer.
- No file writes.
- No request payload storage.
- Does not modify the JSON request body before forwarding.
- Preserves the `Authorization` header when forwarding.
- Preserves `trace_id` and `task_id` by forwarding the original body unchanged.
- Records only safe transport latency in the `X-Transport-Latency-Ms` response header.
- Enforces a fixed allowlist:
  - worker -> reviewer
  - reviewer -> worker
- Denies:
  - worker -> worker
  - reviewer -> reviewer
  - unknown sender
  - unknown destination
  - receiver/destination mismatch

Docker service-name bypass review:

- Worker and reviewer are on separate Docker networks.
- Worker cannot resolve or reach `reviewer_device`.
- Reviewer cannot resolve or reach `worker_device`.
- The probe peer URLs point to the router IP on the local subnet, not peer Docker service names.
- The router forwards only to fixed private IPs configured in the router environment:
  - worker: `10.241.1.10:19081`
  - reviewer: `10.241.2.10:19082`

## E. Ten-Run Stability Summary

Result: PASS.

This is a local stability check only. It is not a production benchmark.

Runs:

- successful runs: 10
- failed runs: 0

Worker -> reviewer latency:

- min: 2.393 ms
- avg: 2.717 ms
- max: 3.162 ms

Reviewer -> worker latency:

- min: 2.477 ms
- avg: 10.221 ms
- max: 76.328 ms

The reviewer -> worker max had one higher local outlier, but the run still completed successfully and preserved trace/task continuity.

## F. Baseline Result

Result: PASS.

Baseline verifier after the local simulation:

- connectivity: PASS
- isolation: PASS
- metrics_report: PASS
- overall: PASS

Future Tailscale experiment static validation:

- `verifier/a2a_tailscale_phase1_validation.py`: PASS

The existing Message Bus baseline remains available and unchanged.

## G. Remaining Limitations

- This is only a local two-device simulation.
- It does not use Tailscale.
- It does not prove real tailnet behavior.
- It does not integrate production worker/reviewer logic.
- It does not add a third agent.
- It does not replace the Message Bus baseline.
- The local router is intentionally stateless and not a production transport service.
- The latency numbers are local stability data only, not production benchmark data.
- No external devices or services were included.

## H. Final Decision

LOCAL A2A SIMULATION POST-REVIEW PASS
