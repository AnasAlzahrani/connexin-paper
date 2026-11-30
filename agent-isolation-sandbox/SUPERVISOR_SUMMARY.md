# Supervisor Summary

## Are similar structures used by others?

Yes. The closest matches are execution-isolated LLM agent systems, Docker-based agent evaluation sandboxes, broker/orchestrator-mediated multi-agent frameworks, and policy-gated tool-use architectures.

Our current design is most similar to a small broker-mediated agent system with Docker network isolation and a central policy/audit point. That pattern is reasonable, but the literature does not suggest it should be treated as final.

## How do they test them?

Others test similar systems with a mix of:

- attack-based isolation tests, as in IsolateGPT and SANDBOXESCAPEBENCH
- Docker/compose sandbox tests, as in Inspect AI
- workflow/task benchmarks, as in AgentBench
- trace and root-cause evaluation, as in AgentEval, TRAIL, and AgentTrace
- policy enforcement tests, as in AgentGuard and SEAgent
- overhead and latency measurements

Our verifier tests are aligned with this direction, but they currently cover only connectivity, network isolation, route denial, ledger evidence, and basic metrics.

## Is our current architecture reasonable?

Yes, as a verified baseline. It proves a useful minimum: only the gateway is public, agents cannot directly talk to each other, allowed communication goes through Message Bus, invalid routes are denied, and events are logged.

It is not yet a complete secure agent architecture. It does not test prompt injection, tool abuse, state corruption, container escape, policy complexity, direct controlled routes, or latency overhead.

## What should we keep?

Keep the Message Bus as the default control point for now. It gives us simple policy enforcement, audit logging, and repeatable tests.

Keep Docker network separation. It provides a concrete runtime isolation boundary and is easy to verify.

Keep the verifier suite. Runtime proof is stronger than architecture diagrams.

## What should we modify?

Move hardcoded route validation into policy config.

Add an Agent Capability Registry so agents have roles, allowed message types, allowed receivers, tool permissions, data labels, and trust levels.

Expand the ledger into richer trace records with policy-decision context and latency timestamps.

Add stronger sandbox checks beyond Docker networking.

## What should we investigate next?

Investigate whether a direct controlled-route model should coexist with the Message Bus. A2A, Swarm, AutoGen, and OpenAI Agents SDK handoffs show that direct or handoff-style communication is common.

Investigate latency and communication overhead. The bus is easier to audit, but it may become a bottleneck.

Investigate container hardening and sandbox escape tests before treating Docker isolation as a security boundary.

## Next recommended implementation step

Step 5 should be the Agent Capability Registry, followed by Step 6 policy-based route validation.

That is the cleanest next move because it keeps the current verified Message Bus design while addressing the biggest architectural weakness: hardcoded sender-to-receiver route checks.
