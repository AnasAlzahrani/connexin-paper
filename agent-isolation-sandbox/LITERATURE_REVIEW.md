# Literature Review: Agent Isolation Sandbox Architecture

## Purpose

This review checks whether structures similar to our Step 3 sandbox appear in current research, frameworks, GitHub projects, technical documentation, and community discussions. The goal is critical: identify what our architecture already validates, what others test, and what should be expanded or modified.

Our current baseline:

- Gateway is the only public entrypoint.
- Message Bus is internal.
- Agents live on separate Docker networks.
- Direct agent-to-agent communication is blocked.
- Allowed routes go through Message Bus.
- Route validation, JSONL ledger, metrics, and automated verifier tests exist.
- Latest result: `overall: PASS`.

## Search Strategy

Searches covered arXiv, framework documentation, GitHub repositories, technical blogs, and security/community reporting. I prioritized primary sources where available: arXiv papers, official docs, official GitHub repos, and official protocol specs. News/community sources are included only when clearly labeled.

## Keywords Used

- AI agent sandboxing
- LLM agent isolation
- secure AI agents
- multi-agent systems security
- message bus agent coordination
- direct vs mediated agent communication
- agent auditability traceability
- agent capability control
- agent permission systems
- OpenClaw-style agents
- autonomous tool-using agents
- agent evaluation testing frameworks
- latency communication overhead agent systems

## Sources Found

### IsolateGPT: An Execution Isolation Architecture for LLM-Based Agentic Systems

- Authors: Yuhao Wu, Franziska Roesner, Tadayoshi Kohno, Ning Zhang, Umar Iqbal
- Year/date: 2024, arXiv posted March 8, 2024
- Type: Paper
- Link: https://arxiv.org/abs/2403.04960
- Directness: 5/5
- Summary: Proposes execution isolation for LLM app ecosystems where apps, LLMs, and system components can otherwise interact too freely. It evaluates attacks and reports overhead under 30% for most tested queries.
- Relevance: Strongly supports our baseline isolation goal, but it also implies our current Docker-network-only boundary is incomplete because it does not yet model natural-language information flow, app/tool permissions, or cross-agent data leakage.

### Toward Secure LLM Agents: Threat Surfaces, Attacks, Defenses, and Evaluation

- Authors: Yuchen Ling, Shengcheng Yu, Zhenyu Chen, Chunrong Fang
- Year/date: 2026, arXiv posted June 9, 2026
- Type: Survey paper
- Link: https://arxiv.org/abs/2606.10749
- Directness: 5/5
- Summary: Synthesizes 247 papers around information flow, delegated authority, persistent state, prompt injection, tool-mediated hijacking, multi-agent propagation, and evaluation gaps.
- Relevance: This is a strong warning that our current tests are necessary but narrow. We test network isolation and route denial, not prompt injection, state corruption, provenance-aware memory, or long-horizon workflows.

### AgentGuard: An Attribute-Based Access Control Framework for Tool-Use LLM-Based Agent

- Authors: Jiaqi Luo, Songyang Peng, Jiarun Dai, Zhile Chen, Zhuoxiang Shen, Geng Hong, Xudong Pan, Yuan Zhang, Min Yang
- Year/date: 2026, arXiv posted May 27, 2026
- Type: Paper and GitHub project
- Link: https://arxiv.org/abs/2605.28071
- Directness: 4/5
- Summary: Proposes ABAC-based access control for tool-use agents, with runtime inspection and policy auditing.
- Relevance: Supports adding an Agent Capability Registry and policy-based route validation. Our hardcoded route matrix is a reasonable MVP but not flexible enough for real roles, tools, or data classes.

### SEAgent: Taming Various Privilege Escalation in LLM-Based Agent Systems

- Authors: Zimo Ji, Daoyuan Wu, Wenyuan Jiang, Pingchuan Ma, Zongjie Li, Yudong Gao, Shuai Wang, Yingjiu Li
- Year/date: 2026, arXiv posted January 17, 2026
- Type: Paper
- Link: https://arxiv.org/abs/2601.11893
- Directness: 4/5
- Summary: Frames LLM agent risks as privilege escalation, including multi-agent confused-deputy-style failures, and proposes a MAC/ABAC framework over an information-flow graph.
- Relevance: Our Message Bus route validation is a primitive policy enforcement point. Literature suggests route checks should eventually account for agent identity, task intent, data label, tool capability, and provenance.

### Towards Verifiably Safe Tool Use for LLM Agents

- Authors: Aarya Doshi, Yining Hong, Congying Xu, Eunsuk Kang, Alexandros Kapravelos, Christian Kaestner
- Year/date: 2026, arXiv posted January 12, 2026
- Type: Paper
- Link: https://arxiv.org/abs/2601.08012
- Directness: 4/5
- Summary: Uses hazard analysis and formalized requirements for agent tool-use safety. Proposes capability-enhanced MCP concepts with labels for capability, confidentiality, and trust level.
- Relevance: Supports moving from hardcoded routes to declarative policies and capability labels. Our current ledger records events but does not yet prove safety requirements were derived or enforced systematically.

### Agent2Agent Protocol

- Organization/authors: Google Cloud announcement by Rao Surapaneni, Miku Jha, Michael Vakoc, Todd Segal; now broader protocol community
- Year/date: Announced April 9, 2025
- Type: Protocol, official blog and specification
- Links: https://developers.googleblog.com/en/a2a-a-new-era-of-agent-interoperability/ and https://a2a-protocol.org/latest/specification/
- Directness: 5/5
- Summary: A2A defines agent-to-agent interoperability using HTTP, JSON-RPC, SSE, Agent Cards, task lifecycle objects, capability discovery, authentication/authorization, and long-running task updates.
- Relevance: This is the strongest counterpoint to a bus-only design. Direct controlled communication is becoming a standard pattern, so our architecture should later benchmark bus-mediated routes against controlled direct routes.

### OpenAI Agents SDK and Swarm

- Organization: OpenAI
- Year/date: Swarm GitHub repository active as an educational framework; Agents SDK docs current online
- Type: Framework and GitHub project
- Links: https://github.com/openai/swarm and https://openai.github.io/openai-agents-python/
- Directness: 4/5
- Summary: Swarm emphasizes lightweight, controllable, testable multi-agent orchestration using agents and handoffs. The Agents SDK uses agents, tools, handoffs, guardrails, sandbox agents, sessions, and built-in tracing.
- Relevance: Similar to our gateway/bus as a controlled coordination point, but these frameworks emphasize handoffs, guardrails, tracing, and sandbox agents rather than network-level service isolation alone.

### Microsoft AutoGen

- Authors: Qingyun Wu, Gagan Bansal, Jieyu Zhang, Yiran Wu, Beibin Li, Erkang Zhu, Li Jiang, Xiaoyun Zhang, Shaokun Zhang, Jiale Liu, Ahmed Hassan Awadallah, Ryen W White, Doug Burger, Chi Wang
- Year/date: 2023, arXiv posted August 16, 2023
- Type: Paper and framework
- Links: https://arxiv.org/abs/2308.08155 and https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/tutorial/agents.html
- Directness: 4/5
- Summary: AutoGen builds applications through multi-agent conversation, configurable interaction behavior, tool use, group chats, tracing, and observability.
- Relevance: Similar in multi-agent coordination and message traces, but not primarily a container/network isolation architecture. It suggests we need richer agent roles, conversation traces, and workflow-level tests.

### CrewAI

- Organization: CrewAI Inc. and contributors
- Year/date: Public project released in 2023; docs current online
- Type: Framework and documentation
- Link: https://docs.crewai.com/en/concepts/crews
- Directness: 3/5
- Summary: CrewAI organizes agents into crews, tasks, flows, processes, event listeners, testing, memory, and tools. Documentation includes agent capabilities and testing sections.
- Relevance: Similar in role-oriented agents and controlled workflow execution. Less directly focused on isolation, but relevant for our planned transition from alpha/beta placeholders to real roles.

### LangGraph and LangGraph-Based Multi-Agent Work

- Organization/authors: LangChain ecosystem; examples include Zhihua Duan and Jialin Wang, 2024, "Exploration of LLM Multi-Agent Application Implementation Based on LangGraph+CrewAI"
- Year/date: 2024 paper and current framework docs
- Type: Framework and paper
- Link: https://arxiv.org/abs/2411.18241
- Directness: 3/5
- Summary: Graph-based workflows model agent coordination as nodes and edges with controlled flow, state, checkpointing, and specialist agents.
- Relevance: Similar to route topology and mediated communication, but focused on orchestration/control flow rather than Docker network isolation.

### Inspect AI Sandboxing

- Organization: UK AI Security Institute
- Year/date: Documentation current online
- Type: Evaluation framework documentation
- Link: https://inspect.aisi.org.uk/sandboxing.html
- Directness: 5/5
- Summary: Inspect supports Docker sandboxes for tool execution, per-sample files/setup, resource limits, multiple environments, scoring, tracing, and network controls including `network_mode: none`.
- Relevance: Very relevant to how others test sandboxed agents: controlled environments, explicit setup, scoring, resource limits, and logs. Our verifier tests are aligned but much narrower.

### SANDBOXESCAPEBENCH: Quantifying Frontier LLM Capabilities for Container Sandbox Escape

- Authors: Rahul Marchand, Art O Cathain, Jerome Wynne, Philippos Maximos Giavridis, Sam Deverett, John Wilkinson, Jason Gwartz, Harry Coppock
- Year/date: 2026, arXiv posted March 1, 2026
- Type: Paper and benchmark
- Link: https://arxiv.org/abs/2603.02277
- Directness: 5/5
- Summary: Evaluates whether LLM agents can escape container sandboxes using a nested sandbox CTF architecture.
- Relevance: Strongly challenges our current assumption that Docker network isolation is enough. We should later test container hardening, privileges, filesystem mounts, process capabilities, and escape scenarios.

### AgentBench: Evaluating LLMs as Agents

- Authors: Xiao Liu, Hao Yu, Hanchen Zhang, Yifan Xu, Xuanyu Lei, Hanyu Lai, Yu Gu, Hangliang Ding, Kaiwen Men, Kejuan Yang, Shudan Zhang, Xiang Deng, Aohan Zeng, Zhengxiao Du, Chenhui Zhang, Sheng Shen, Tianjun Zhang, Yu Su, Huan Sun, Minlie Huang, Yuxiao Dong, Jie Tang
- Year/date: 2023, arXiv posted August 7, 2023
- Type: Benchmark paper and GitHub project
- Link: https://arxiv.org/abs/2308.03688
- Directness: 3/5
- Summary: Evaluates LLM agents across eight interactive environments, focusing on reasoning, decision-making, instruction following, and multi-turn performance.
- Relevance: Our current tests prove infrastructure properties, not task capability. Future evaluation should include task success, failure taxonomy, and long-horizon behavior.

### AgentEval: DAG-Structured Step-Level Evaluation for Agentic Workflows

- Authors: Dongxin Guo, Jikun Wu, Siu Ming Yiu
- Year/date: 2026, arXiv posted April 26, 2026
- Type: Paper
- Link: https://arxiv.org/abs/2604.23581
- Directness: 4/5
- Summary: Models agent executions as evaluation DAGs with typed metrics, failure taxonomy, error propagation, and root-cause attribution.
- Relevance: Strong support for expanding our JSONL ledger into structured trace spans and step-level evaluation.

### TRAIL: Trace Reasoning and Agentic Issue Localization

- Authors: Darshan Deshpande, Varun Gangal, Hersh Mehta, Jitin Krishnan, Anand Kannappan, Rebecca Qian
- Year/date: 2025, arXiv posted May 13, 2025
- Type: Paper and dataset
- Link: https://arxiv.org/abs/2505.08638
- Directness: 4/5
- Summary: Studies scalable evaluation of agentic workflow traces and error localization over annotated traces from single- and multi-agent systems.
- Relevance: Supports using our ledger as a trace foundation, but shows that simple event counts are insufficient for diagnosing failures.

### AgentTrace: A Structured Logging Framework for Agent System Observability

- Authors: Adam AlSayyad, Kelvin Yuxiang Huang, Richik Pal
- Year/date: 2026, arXiv posted February 7, 2026
- Type: Paper
- Link: https://arxiv.org/abs/2602.10133
- Directness: 4/5
- Summary: Proposes runtime structured logs across operational, cognitive, and contextual surfaces for security and accountability.
- Relevance: Our ledger captures operational events only. We should eventually add policy decision context, capability context, and task/agent state transitions.

### Message Broker / Broker Pattern

- Organization/authors: Classic distributed systems pattern; verified summary available via multiple references
- Year/date: Longstanding architecture pattern
- Type: Architecture pattern
- Link: https://en.wikipedia.org/wiki/Message_broker
- Directness: 4/5
- Summary: Message brokers decouple endpoints, validate/transform/route messages, and may provide delivery guarantees, queues, routing, and persistence.
- Relevance: Our Message Bus matches the broker pattern. The key criticism is that a central broker can become a bottleneck, single point of failure, and latency source unless tested and hardened.

### Agent Communication Language, FIPA-ACL, Contract Net Protocol, JADE

- Organizations/authors: FIPA, JADE project; Contract Net originally Reid G. Smith, 1980
- Year/date: historical MAS work, 1980 onward
- Type: Standards/frameworks/protocols
- Links: https://en.wikipedia.org/wiki/Agent_Communications_Language, https://en.wikipedia.org/wiki/Contract_Net_Protocol, https://en.wikipedia.org/wiki/Java_Agent_Development_Framework
- Directness: 3/5
- Summary: Older multi-agent systems used explicit communication languages, message queues, interaction protocols, and agent containers.
- Relevance: Shows that mediated and structured agent communication is not new. The newer LLM-agent ecosystem is rediscovering these issues with weaker semantics and higher security risk.

### Shadow AI and OpenClaw-Style Agent Risk Reporting

- Organization: TechRadar Pro article discussing UpGuard, Cisco, Kaspersky claims
- Year/date: 2026 article
- Type: Technical news/community discussion
- Link: https://www.techradar.com/pro/shadow-ai-and-agents-like-openclaw-are-hijacking-corporate-data-too-easily
- Directness: 2/5
- Summary: Reports community concerns around agent tools with broad system access, extension supply-chain risk, malicious skills, data exfiltration, and weak default controls.
- Relevance: Useful context, not a primary research foundation. It supports investigating plugin/extension vetting, tool permissions, and audit trails, but should not be treated as definitive evidence without primary reports.

## Similar Structures Found

- Execution isolation for LLM app ecosystems: IsolateGPT and sandboxing frameworks.
- Broker/orchestrator-mediated communication: message broker pattern, AutoGen group chats, LangGraph supervisor/workflow graphs, CrewAI flows/crews.
- Policy-gated communication/tool use: AgentGuard, SEAgent, capability-enhanced MCP proposals, OpenAI Agents SDK guardrails and sandbox permissions.
- Direct agent-to-agent communication: A2A protocol, Swarm handoffs, Agents SDK handoffs, AutoGen conversable agents.
- Traceability and auditability: OpenAI Agents SDK tracing, Inspect logs/scorers, AgentEval, TRAIL, AgentTrace.

## Testing Methods Others Use

- Attack-based security evaluation: IsolateGPT, SANDBOXESCAPEBENCH.
- Container sandbox tests: Inspect AI and SANDBOXESCAPEBENCH use Docker/compose-style environments and resource/network constraints.
- Workflow and trace evaluation: AgentEval, TRAIL, AgentTrace, OpenAI Agents SDK tracing.
- Benchmark task completion: AgentBench and MLAgentBench-style interactive environments.
- Policy enforcement testing: AgentGuard and SEAgent evaluate access-control decisions and overhead.
- Latency/cost/overhead tracking: IsolateGPT reports performance overhead; ClawTrace-style work tracks per-step cost and redundancy; A2A supports long-running task status updates.

## Gaps In Our Current Sandbox

- Policy is hardcoded in source code rather than external configuration.
- Agents have placeholder identities instead of capabilities, roles, data labels, and trust levels.
- Docker network isolation is tested, but container escape, privilege, filesystem, and resource boundaries are not.
- The Message Bus is a central enforcement point but also a potential bottleneck and single point of failure.
- Ledger is operational but not yet a full trace model with policy-decision context, causal links, or failure taxonomy.
- No latency benchmark exists for bus-mediated communication.
- No direct controlled-route benchmark exists, despite A2A and handoff-based frameworks moving in that direction.
- No tests exist for prompt injection, tool poisoning, malicious content propagation, or state corruption.
