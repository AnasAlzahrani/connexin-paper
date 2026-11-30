# Verified Source Shortlist

## IsolateGPT: An Execution Isolation Architecture for LLM-Based Agentic Systems

- Type: paper
- Why it matters to our architecture: It directly addresses execution isolation for LLM-based agentic systems.
- Supports or challenges: Supports our isolation-first baseline, but challenges Docker-network-only isolation as incomplete.
- Confidence: verified

## Inspect AI Sandboxing

- Type: docs / evaluation framework
- Why it matters to our architecture: It shows practical Docker-based sandboxing, controlled environments, network settings, logs, and evaluation workflows.
- Supports or challenges: Supports our verifier approach and suggests stronger sandbox and scoring practices.
- Confidence: verified

## Agent2Agent Protocol

- Type: protocol
- Why it matters to our architecture: It defines direct agent-to-agent interoperability with capability discovery, authentication/authorization, and task lifecycle concepts.
- Supports or challenges: Challenges a bus-only final architecture and supports later direct controlled-route benchmarking.
- Confidence: verified

## OpenAI Agents SDK / Swarm

- Type: framework / GitHub project
- Why it matters to our architecture: These projects emphasize agents, handoffs, tools, guardrails, sandbox concepts, controllability, and tracing.
- Supports or challenges: Supports controlled coordination and auditability, while suggesting richer handoff and trace models than our current bus ledger.
- Confidence: verified

## Microsoft AutoGen

- Type: framework / paper
- Why it matters to our architecture: AutoGen is a major multi-agent orchestration framework built around agent conversations, tools, and configurable interaction.
- Supports or challenges: Supports multi-agent coordination and traceable interactions, but is less focused on container/network isolation.
- Confidence: verified

## AgentBench: Evaluating LLMs as Agents

- Type: benchmark
- Why it matters to our architecture: It shows that infrastructure tests are not enough; agents also need task and workflow evaluation.
- Supports or challenges: Challenges our current verifier scope because we test communication safety, not agent task capability.
- Confidence: verified

## SANDBOXESCAPEBENCH: Quantifying Frontier LLM Capabilities for Container Sandbox Escape

- Type: paper / benchmark
- Why it matters to our architecture: It specifically evaluates container sandbox escape capability.
- Supports or challenges: Challenges any assumption that Docker network isolation alone is sufficient sandbox assurance.
- Confidence: verified

## Message Broker Pattern

- Type: architecture pattern
- Why it matters to our architecture: Our Message Bus follows the broker pattern: centralized routing, mediation, decoupling, and logging.
- Supports or challenges: Supports keeping Message Bus as a baseline, but challenges us to measure bottleneck, latency, reliability, and single-point-of-failure risk.
- Confidence: verified

## AgentGuard

- Type: paper / GitHub project
- Why it matters to our architecture: It argues for attribute-based access control for tool-use agents.
- Supports or challenges: Supports Agent Capability Registry and policy-based route validation.
- Confidence: verified

## SEAgent

- Type: paper
- Why it matters to our architecture: It frames multi-agent risks as privilege escalation and proposes MAC/ABAC-style enforcement.
- Supports or challenges: Supports moving beyond simple sender-to-receiver checks.
- Confidence: verified

## OpenClaw-style risk reporting

- Type: technical news / community discussion
- Why it matters to our architecture: It describes concerns around agents, extensions, broad permissions, and data exfiltration.
- Supports or challenges: Useful warning context only; it should not be used as a major architectural foundation.
- Confidence: needs re-check
