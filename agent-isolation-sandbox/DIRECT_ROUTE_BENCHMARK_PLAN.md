# Direct Controlled Route Benchmark Plan

## 1. Purpose

The current Message Bus architecture gives auditability, policy enforcement, and a single control point for routed agent communication. That is the verified baseline and remains the default architecture.

The tradeoff is that the Message Bus may add latency or become a bottleneck. Direct controlled routes are also common in A2A and handoff-style agent systems, so the project needs evidence before deciding whether direct routes are useful.

This plan defines a future benchmark only. It does not implement direct communication.

## 2. Current Baseline

The current baseline architecture is:

```text
gateway -> message_bus -> worker/reviewer
```

Current properties:

- Message Bus remains the default communication path.
- Policy-backed route validation is active.
- Advanced metrics and latency tracking are active.
- Fresh Step 8 baseline metrics are saved in `logs/fresh_step8_baseline_metrics.json`.
- Current verified result: connectivity PASS, isolation PASS, metrics_report PASS, overall PASS.

## 3. Proposed Experimental Direct Route

A future experiment may test:

```text
worker -> reviewer
```

This direct route must be:

- disabled by default
- enabled only by an explicit policy flag
- used only in benchmark mode
- excluded from `gateway /run-test`
- separate from the default verifier baseline
- not a replacement for Message Bus

## 4. Required Controls

Before implementation, the direct route must have:

- explicit policy approval
- an experimental label in policy, ledger, and metrics
- logging for all direct route attempts
- latency measurement for all direct route attempts
- denied direct attempts recorded in the ledger
- simple rollback to the existing Message Bus-only behavior
- unchanged `verifier/run_all.py` result with overall PASS

## 5. Metrics to Compare

The benchmark should compare:

- bus route latency
- direct route latency
- policy decision latency
- trace completeness
- delivered and denied counts
- failure modes
- audit completeness
- operational complexity

The comparison should use `logs/fresh_step8_baseline_metrics.json` as the bus-mediated baseline.

## 6. Risks

Risks to avoid:

- bypassing Message Bus auditability
- weakening isolation
- creating unlogged side channels
- confusing the benchmark path with the default architecture
- changing Docker networks too early
- overclaiming based on small benchmark data

## 7. Acceptance Criteria for Future Implementation

A future implementation can only be accepted if:

- default Message Bus path remains unchanged
- direct route is disabled by default
- direct route is enabled only by policy
- all direct route attempts are logged
- latency is measured
- `verifier/run_all.py` still returns overall PASS
- a separate direct-route benchmark verifier passes
- architecture is still not declared final

## 8. Decision

Step 9 does not implement direct communication.

Step 9 only defines the benchmark design.

Implementation requires separate approval.
