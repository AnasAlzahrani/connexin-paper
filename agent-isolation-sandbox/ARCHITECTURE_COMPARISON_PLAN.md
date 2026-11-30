# Architecture Comparison Plan

## 1. Purpose

Step 10 defines how to compare architectures before changing runtime behavior.

The project currently has a verified Message Bus baseline with policy-backed validation, ledger evidence, and advanced metrics. Future alternatives should be compared against that baseline with explicit criteria rather than introduced as ad hoc architecture changes.

This plan does not implement direct communication or change runtime behavior.

## 2. Baseline Architecture

Current default architecture:

```text
gateway -> message_bus -> worker/reviewer
```

Baseline properties:

- Message Bus is the default communication path.
- Route validation is policy-backed.
- Ledger events are recorded.
- Advanced metrics are available.
- Clean baseline metrics are saved in `logs/fresh_step8_baseline_metrics.json`.

## 3. Architectures to Compare

Compare future alternatives against:

- Current Message Bus baseline
- Future controlled direct route experiment
- Future Message Bus + stronger sandboxing
- Future Message Bus + richer tracing/policy

These alternatives are comparison candidates only. They are not approved runtime changes.

## 4. Metrics

Architecture comparisons should use:

- delivery success rate
- denied rate
- route counts
- delivered/denied by route
- message type counts
- denial reasons
- policy decision latency
- future bus route latency
- future direct route latency
- trace completeness
- audit completeness
- failure modes
- operational complexity
- security/isolation impact

## 5. Comparison Rules

Rules:

- Do not compare using mixed historical logs.
- Use clean baseline metrics.
- Direct route must be separate from the default verifier.
- Direct route must be disabled by default.
- Any direct route implementation requires explicit approval.

## 6. Decision Criteria

Keep the current architecture if it remains simpler, safer, and sufficiently performant.

Modify the current architecture only if evidence shows a measurable benefit without weakening auditability, policy enforcement, or isolation.

Reject a future architecture if it:

- weakens isolation
- bypasses auditability
- creates unlogged side channels
- makes direct communication default without approval
- fails the baseline verifier
- adds operational complexity without clear benefit

## 7. Current Decision

Step 10 does not implement anything.

Message Bus remains the verified default baseline.

The architecture is still not final.
