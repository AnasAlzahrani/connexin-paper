# One-Page Literature Review Summary

## 1. What similar structures exist?

Similar structures exist across research, evaluation frameworks, protocols, and agent orchestration projects:

- Execution-isolated LLM agents, such as IsolateGPT, separate agent/app execution contexts to reduce cross-component influence and data leakage.
- Docker-based agent evaluation sandboxes, such as Inspect AI, use controlled container environments, resource limits, network settings, logs, and scoring.
- Message-bus or broker-mediated coordination appears in classic broker patterns and in modern orchestration-style systems where a central runtime controls routing, logging, and workflow.
- Policy-gated tool-use agents appear in access-control work such as AgentGuard and SEAgent, where runtime allow/deny decisions are based on richer context than sender and receiver alone.
- Direct agent-to-agent protocols such as Agent2Agent introduce controlled direct communication, capability discovery, authentication, task lifecycle tracking, and streaming updates.
- Tracing and observability frameworks, including OpenAI Agents SDK tracing and agent trace-evaluation papers, focus on understanding why an agent workflow succeeded or failed.

## 2. How do others test them?

Common testing methods include:

- Attack-based isolation tests that check whether agents can break isolation boundaries or abuse delegated authority.
- Docker sandbox tests that verify container setup, filesystem/network limits, resource boundaries, and repeatable task execution.
- Policy enforcement tests that verify allowed actions succeed and denied actions are blocked with audit evidence.
- Workflow/task benchmarks that measure whether agents complete multi-step tasks in controlled environments.
- Trace and root-cause evaluation that analyzes event histories, failure propagation, and decision points.
- Latency and overhead measurements that quantify the cost of isolation, mediation, and routing.

## 3. What does this mean for our architecture?

Our Step 3 sandbox is a valid verified baseline. It proves gateway-only public access, internal Message Bus mediation, Docker network separation, blocked direct agent-to-agent access, route denial, ledger evidence, metrics, and automated verification.

It should not be treated as the final architecture. Message Bus should remain the default control point for now because it gives simple policy enforcement, auditability, and repeatable tests. Direct controlled communication should be benchmarked later because A2A-style protocols and handoff-based frameworks are common in the ecosystem.

Docker network isolation is useful, but it is not complete sandbox assurance. It does not prove protection against container escape, filesystem leakage, over-privileged containers, prompt injection, tool abuse, or state corruption.

The biggest current weakness is hardcoded sender-to-receiver route validation. Real systems need policy and capability context: agent role, allowed message types, allowed tools, data labels, trust level, and task intent.

## 4. Next recommended step

Step 5 should be Agent Capability Registry, followed by policy-based route validation.

This keeps the verified Message Bus baseline while addressing the main architectural gap: routes are currently hardcoded and too coarse for real agent roles.
