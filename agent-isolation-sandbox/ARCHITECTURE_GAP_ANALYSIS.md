# Architecture Gap Analysis

## What our current architecture already does well

The Step 3 sandbox is a reasonable verified baseline. It proves that the gateway is the only public entrypoint, the Message Bus is internal, agents are separated by Docker networks, direct agent-to-agent network access is blocked, valid routed communication succeeds, invalid routed communication is denied, and ledger/metrics evidence is produced.

The design also has a clear enforcement point. Because all allowed communication passes through Message Bus, route validation, logging, and metrics are centralized and easy to test. That is valuable for a minimal security architecture.

The automated verifier is also a strength. Many prototype agent systems claim isolation but do not test it. Our tests prove the current Docker network shape and policy behavior at runtime.

## What the literature suggests that we are missing

The biggest missing layer is policy richness. AgentGuard, SEAgent, and capability-enhanced MCP work suggest that allow/deny decisions should eventually consider agent identity, role, capability, task intent, data sensitivity, trust level, tool type, and provenance. Our current system checks only `sender -> receiver`.

The second missing layer is trace depth. AgentEval, TRAIL, AgentTrace, OpenAI Agents SDK tracing, and Inspect AI all point toward richer traces than a simple event ledger. Our ledger is useful but does not yet model causal step relationships, policy-decision context, failure categories, tool calls, or state transitions.

The third missing layer is stronger sandbox assurance. IsolateGPT and SANDBOXESCAPEBENCH both suggest that isolation has to be tested against attacks, not only expected connectivity. Docker networks block service discovery between agents, but they do not prove containment against container escape, over-privileged containers, mounted filesystem leakage, secret leakage, or malicious tools.

The fourth missing layer is communication topology comparison. A2A, Swarm, OpenAI Agents SDK handoffs, AutoGen, and LangGraph all use direct or graph-mediated agent coordination patterns. Our bus-only design should not be assumed final until compared against controlled direct routes.

## What may be outdated or weak in our current design

The hardcoded route matrix is the weakest design element. It is acceptable for MVP verification, but it will not scale to real agents, changing roles, temporary task delegation, tenant boundaries, or data-dependent routing.

The alpha/beta agents are also too abstract. Literature and frameworks usually model role-specialized agents with capabilities, tasks, tools, and expected outputs. Placeholder agents are fine for proving isolation but weak for evaluating real multi-agent behavior.

The Message Bus currently has no durability guarantees beyond JSONL append, no replay model, no idempotency model, no backpressure, no queue semantics, and no authentication. That is acceptable for Step 3 but not enough for a production design.

The current metrics are basic. Delivered/denied/acked counts prove the system emits evidence, but they do not measure latency distributions, overhead versus direct communication, throughput, failure modes, or policy-decision costs.

## Whether Message Bus should remain the default

Yes, for now. The Message Bus should remain the default architecture while the system is still proving isolation, auditability, and policy enforcement. It gives a simple control point and supports a clean verifier.

But it should be treated as a baseline, not a final answer. Broker patterns can introduce latency, bottlenecks, and single points of failure. A2A-style direct routes and handoff frameworks show that direct controlled communication is becoming common. We should keep the bus baseline and later compare it against direct controlled routes under the same tests.

## Whether direct controlled communication should be tested later

Yes. Direct communication should not replace the Message Bus immediately, but it should be tested as a benchmark and design alternative.

The direct-route experiment should preserve policy enforcement. A direct route should require explicit policy approval, capability discovery, trace logging, and latency measurement. The test should compare security evidence and overhead against bus-mediated routing.

## Whether we need Agent Capability Registry

Yes. A capability registry is the next practical expansion. It would define each agent's role, allowed message types, allowed receivers, tool permissions, data classes, and trust level.

This is supported by A2A Agent Cards, OpenAI sandbox agent permissions, CrewAI agent capabilities, AgentGuard ABAC, SEAgent MAC/ABAC, and capability-enhanced MCP research.

## Whether we need policy config instead of hardcoded route validation

Yes. Hardcoded routes are a useful MVP but should move to policy config before real roles are added.

A simple local JSON or YAML policy file is enough. We do not need Kubernetes, Redis, Kafka, or external policy services. The important change is that policy becomes inspectable, versioned, testable, and separate from application code.

## Whether we need stronger sandboxing beyond Docker networks

Yes, eventually. Docker networks verify communication isolation, not complete execution containment.

Future hardening should evaluate non-root containers, dropped Linux capabilities, read-only filesystems where possible, resource limits, secret isolation, no unnecessary mounts, seccomp/AppArmor options, egress control, and container escape benchmarks. SANDBOXESCAPEBENCH is especially relevant here.

## Whether we need latency benchmarks

Yes. The Message Bus adds an extra hop. That is probably acceptable for control and auditability, but it should be measured.

The minimum benchmark should compare gateway-to-agent delivery time through the bus, ack latency, denied-route decision latency, and later direct controlled-route latency. Metrics should include average, p50, p95, and max latency.

## Whether we need real agent roles instead of alpha/beta agents

Yes. Alpha/beta proves topology but not architecture usefulness.

The next roles should remain simple and non-domain-specific. For example: `planner`, `worker`, and `reviewer`, or `requester`, `processor`, and `auditor`. These roles would let us test capability rules, message types, route policy, and workflow traces without introducing complex use cases.
