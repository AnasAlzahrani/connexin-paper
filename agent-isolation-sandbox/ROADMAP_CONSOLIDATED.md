# Roadmap Consolidated

## 1. Completed Steps 3 to 12

- Step 3: Verifiable Sandboxing Core = DONE
- Step 4: Literature / Community Review = DONE
- Step 4.5: Architecture Decision Package = DONE
- Review Gate = DONE
- Step 5: Agent Capability Registry = DONE
- Step 6: Policy-Based Route Validation = DONE
- Step 7: Real Agent Roles = DONE
- Step 8: Advanced Metrics + Latency Tracking = DONE
- Step 9: Direct Controlled Route Benchmark Plan = DONE, design-only
- Step 10: Architecture Comparison Plan = DONE, design-only
- Step 11: Stronger Sandboxing / Hardening Plan = DONE, design-only
- Step 12: Final Architecture Update / Roadmap Consolidation = DONE, documentation-only

## 2. Future Options

Future options:

- Step 9 implementation only with explicit approval
- Step 11 hardening implementation only with explicit approval
- future expanded agent roles
- future use cases

Step 9 implementation would test an experimental controlled direct route. It must remain disabled by default, policy-approved, logged, measurable, reversible, and separate from the default verifier baseline.

Step 11 implementation would add container hardening controls. It must preserve the current service model, Message Bus baseline, verifier results, and Docker network isolation semantics unless separately approved.

Expanded roles and use cases should stay simple at first and should not bypass the review gate.

## 3. Approval-Gated Changes

The following require explicit approval:

- direct agent-to-agent communication
- Docker network changes
- Message Bus architecture changes
- route policy semantics changes
- security model changes
- new services
- new agents
- external services such as Redis, Kafka, RabbitMQ, or Kubernetes
- hardening implementation that changes runtime constraints
- declaring the architecture final

## 4. Recommended Next Order

Recommended next order:

1. Decide whether to implement Step 11 hardening first or Step 9 direct-route benchmarking first.
2. If prioritizing safety, implement Step 11 low-risk hardening controls first.
3. If prioritizing architecture comparison, implement Step 9 experimental direct-route benchmark only after explicit approval.
4. Re-run baseline verifier checks after any implementation.
5. Update the architecture decision record after each approved implementation.
6. Consider expanded roles or simple use cases only after the infrastructure comparison and hardening decisions are clearer.

Message Bus remains the verified default baseline throughout this roadmap unless a separate architecture decision changes it.
