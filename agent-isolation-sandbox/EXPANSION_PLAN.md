# Expansion Plan

## Step 4: Literature-informed architecture review

- Why this step is needed: The current Step 3 sandbox is verified, but the review shows it is only a baseline.
- Evidence: IsolateGPT, Inspect AI, A2A, AgentGuard, SEAgent, AgentEval, and SANDBOXESCAPEBENCH all point to additional isolation, policy, trace, and topology concerns.
- Implementation change: No runtime feature is required. Create an architecture decision record that decides what stays baseline and what moves into later experiments.
- How to test it: Review documents for traceable decisions, explicit accepted risks, and a prioritized implementation plan.

## Step 5: Agent Capability Registry

- Why this step is needed: Sender/receiver routes are too coarse for real agents.
- Evidence: A2A Agent Cards, OpenAI Agents SDK sandbox permissions, CrewAI agent capabilities, AgentGuard ABAC, SEAgent, and capability-enhanced MCP research all support explicit capabilities.
- Implementation change: Add a local capability registry defining agent name, role, allowed message types, allowed receivers, allowed tools, data labels, and trust level.
- How to test it: Unit-test registry loading and verifier-test that unknown agents, unknown capabilities, and disallowed message types are denied.

## Step 6: Policy-based route validation

- Why this step is needed: Hardcoded routes are brittle and not auditable as policy.
- Evidence: AgentGuard and SEAgent both emphasize policy-based runtime enforcement.
- Implementation change: Move allowed routes and message constraints into local policy config. Keep Message Bus as the enforcement point.
- How to test it: Add tests for allowed route, denied route, malformed policy, unknown role, and policy reload or restart behavior.

## Step 7: Real agent roles

- Why this step is needed: `agent_alpha` and `agent_beta` prove isolation but not realistic coordination.
- Evidence: AutoGen, CrewAI, LangGraph, Swarm, and OpenAI Agents SDK all organize systems around roles, tasks, handoffs, and specialized agents.
- Implementation change: Rename or add simple role agents such as `planner`, `worker`, and `reviewer`, without adding a complex domain use case.
- How to test it: Verify each role can only send expected message types to expected receivers through policy.

## Step 8: Advanced metrics and latency tracking

- Why this step is needed: Current metrics are counts, not operational evidence.
- Evidence: IsolateGPT reports overhead; AgentEval and trace work emphasize per-step evaluation; broker patterns require latency and bottleneck analysis.
- Implementation change: Add sent, delivered, retrieved, acked, and denied timestamps. Report average, p50, p95, max latency, route counts, and policy decision time.
- How to test it: Run repeated publish/retrieve/ack loops and verify metrics are present, monotonic, and non-null where expected.

## Step 9: Direct controlled-route benchmark

- Why this step is needed: A bus-only design may be more auditable but slower and less aligned with A2A-style interoperability.
- Evidence: A2A, Swarm, Agents SDK handoffs, and AutoGen all support direct or handoff-style agent communication.
- Implementation change: Add an explicitly policy-approved direct route experiment, isolated from the default bus path.
- How to test it: Verify direct route is denied by default, allowed only under policy, logged to the ledger, and blocked for all other routes.

## Step 10: Compare bus-based vs direct communication

- Why this step is needed: Architecture choice should be evidence-based, not assumed.
- Evidence: Broker architecture literature highlights decoupling but also bottleneck and single-point-of-failure risks. A2A emphasizes direct interoperability with auth/authz.
- Implementation change: Build a benchmark harness that sends the same simple task through bus-mediated and direct-controlled paths.
- How to test it: Compare latency, trace completeness, policy enforcement, failure modes, and operational complexity.

## Step 11: Stronger sandboxing options

- Why this step is needed: Docker networking is not complete sandbox assurance.
- Evidence: SANDBOXESCAPEBENCH and Inspect AI sandbox docs show the need for resource limits, network controls, and escape-oriented tests.
- Implementation change: Evaluate non-root containers, dropped capabilities, read-only filesystems, resource limits, seccomp/AppArmor settings, secret isolation, and stricter mounts.
- How to test it: Add verifier checks for user identity, capabilities, filesystem write boundaries, network egress, and known misconfiguration cases.

## Step 12: Final architecture update based on literature

- Why this step is needed: The final design should be based on measured evidence from bus, policy, direct-route, capability, metrics, and sandbox-hardening experiments.
- Evidence: The reviewed literature does not converge on one final architecture. It shows tradeoffs between mediation, direct interoperability, policy control, observability, and isolation strength.
- Implementation change: Produce a final architecture document and update code only after experiments show which model performs best for the target constraints.
- How to test it: Run the full verifier suite, policy tests, latency benchmarks, direct-route comparison, and sandbox-hardening checks. Require all critical security tests to pass before declaring the architecture final.
