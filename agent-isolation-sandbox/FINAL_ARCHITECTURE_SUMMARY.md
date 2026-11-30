# Final Architecture Summary

## 1. Project Goal

The project builds and verifies a small agent isolation sandbox where public access enters through `gateway`, allowed communication is mediated by `message_bus`, role agents remain isolated on separate Docker networks, policy decisions are auditable, and metrics provide evidence for future architecture comparisons.

The current system is a verified baseline, not a final production architecture.

## 2. Current Verified Architecture

Current default architecture:

```text
gateway -> message_bus -> worker/reviewer
```

Core properties:

- `gateway` is the only public entrypoint.
- `message_bus` is internal and remains the default communication path.
- Route validation is policy-backed through `policies/agent_capabilities.json`.
- Delivered and denied events are recorded in the ledger.
- Metrics include route/message breakdowns and policy-decision latency.
- Automated verifier checks have reported `overall PASS`.

## 3. Services and Networks

Services:

- `gateway`: public entry service exposed on host port `18080`
- `message_bus`: internal message mediation, route policy, ledger, and metrics service
- `worker`: internal role agent on `alpha_net`
- `reviewer`: internal role agent on `beta_net`

Networks:

- `gateway_net`: `gateway` and `message_bus`
- `alpha_net`: `worker` and `message_bus`
- `beta_net`: `reviewer` and `message_bus`

`worker` and `reviewer` do not share a Docker network.

## 4. Baseline Flow

Intended role flow:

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

## 5. What Is Implemented

Implemented baseline capabilities:

- Docker Compose service scaffold
- FastAPI health endpoints
- Message Bus publish/retrieve/ack endpoints
- policy-backed route validation
- Agent Capability Registry
- role identities: `worker` and `reviewer`
- JSONL ledger
- ledger hydration on restart
- metrics endpoint
- advanced route/message/denial/latency metrics
- automated registry, policy, metrics, connectivity, and isolation verifiers
- review gate and approval policy

## 6. What Is Design-Only

Design-only artifacts:

- `DIRECT_ROUTE_BENCHMARK_PLAN.md`
- `ARCHITECTURE_COMPARISON_PLAN.md`
- `SANDBOX_HARDENING_PLAN.md`

These plans do not change runtime behavior.

## 7. What Is Not Implemented

Not implemented:

- direct agent-to-agent communication
- direct-route benchmark implementation
- container hardening implementation
- stronger sandbox verifier
- expanded agent roles beyond `worker` and `reviewer`
- domain-specific use cases
- external brokers or services
- Kubernetes
- production-grade queue durability, replay, authentication, or backpressure

## 8. Why Message Bus Remains the Default Baseline

Message Bus remains the default baseline because it provides a single control point for policy enforcement, route denial, audit logging, and metrics. It keeps the verifier simple and provides measurable evidence for connectivity, isolation, policy behavior, and metrics.

The literature review shows that direct or handoff-style communication is common in agent systems, but the current project should compare those alternatives against a verified baseline before changing the default architecture.

## 9. Why the Architecture Is Not Final

The architecture is not final because important gaps remain:

- Docker network isolation is not full container hardening.
- The ledger is not yet a full trace model.
- Direct controlled routes have not been benchmarked.
- Current agent roles are minimal.
- Policy is still simple and local.
- Production concerns such as authentication, durability, replay, and resource isolation remain future work.

The current architecture is therefore a verified baseline for controlled expansion, not the final design.
