# AgentCom Multi-Agent Live Operations V1

AgentCom's Web UI primary surface is the Live Operations workspace. It projects current Agent workload from canonical Room Tasks and execution timestamps; it does not generate model-thinking text or ticking persisted events.

## External Agents

External Agents are discovered from an Agent Card and stored as non-secret registry metadata. `sdk.a2a_adapter.ExternalAgentAdapter` is the protocol-neutral boundary and `A2AAgentAdapter` implements the AgentCom A2A v1 HTTP+JSON binding:

- validates the advertised interface, identity, and skills;
- imports all advertised skill names/descriptions without inventing capabilities;
- maps AgentCom Task delegation to `POST /message:send`;
- translates the returned A2A Task state, response text, artifacts, and metadata;
- preserves failures as safe Task errors and emits local execution events.

The product does not branch on external Agent names. Protocol selection is based on the Agent's discovered protocol metadata.

## Isolated Analytics Agent

When a historical external Analytics deployment is unavailable, the repository includes a safe, real fallback service:

```sh
python3 -m agents.analytics_a2a \
  --host 127.0.0.1 \
  --port 18445 \
  --secret '<mode-0600-secret>' \
  --artifact-store /path/to/private/artifacts
```

It advertises a normal A2A Agent Card and performs actual CSV parsing, descriptive statistics, chart rendering, and Markdown/JSON/CSV artifact creation through `agentcom_tools.execute_csv_analysis`. It rejects requests without a fenced CSV input rather than returning canned output.

## Live State

The SSE stream sends one full `snapshot` event on connect and incremental `update` events thereafter. The browser merges updates into local state and calculates active elapsed time from `started_at`; no per-second timer events are persisted.

The operations surface includes:

- Agent lanes with protocol, capabilities, current Task, state, and elapsed time;
- execution events and tool/artifact activity filters;
- current workflow child/dependency summaries;
- Action Center entries for input, blocked, failed, offline, and routing attention;
- Agent profile detail with current/recent Tasks and produced artifacts.

Room persistence uses unique atomic temp paths and serialized per-`RoomStore` mutations so concurrent Agent updates cannot lose timestamps, events, or artifacts.
