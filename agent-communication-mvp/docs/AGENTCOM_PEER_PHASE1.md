# AgentCom Peer Phase 1

Phase 1 adds a standalone package and CLI named `agentcom-peer`.

## Package

Source package:

```text
agentcom_peer/
```

CLI:

```text
./agentcom-peer doctor --config <path>
./agentcom-peer card --config <path>
./agentcom-peer serve --config <path>
./agentcom-peer validate --config <path>
./agentcom-peer preflight --config <path>
./agentcom-peer init --config <path> ...
./agentcom-peer start --config <path>
./agentcom-peer status --config <path>
./agentcom-peer stop --config <path>
./agentcom-peer remove --config <path> --yes
```

The package is generic peer infrastructure. It contains no peer-specific business logic and no product, environment, hostname, IP, container, or deployment-specific condition.

## Configuration

Each peer uses JSON configuration with:

- `node_id`
- `agent_id`
- `peer_id`
- `display_name`
- `advertised_url`
- `supported_a2a_version`
- `binding`
- `skills`
- `capabilities`
- `driver_type`
- `credential_secret_file`
- `persistence_path`
- `listen_host`
- `listen_port`
- `pairing_policy`
- `audit`
- `hosted_agent_ids`

Two peer installations use the same executable and source code. They differ by configuration, identity, credential secret file, database path, and driver selection.

The generic peer runtime supports arbitrary nodes and agents. The legacy Coordinator, Analytics, and Reviewer demo remains a preserved local simulator fixture only; it is not the production routing model, registry, pipeline, or participant limit.

`preflight` is read-only and checks runtime availability, configuration, endpoint syntax, local port availability, persistence-path permissions, credential-file safety, hosted-agent identity uniqueness, managed-process conflicts, and local binding assumptions. `init` creates a configuration template only; it never creates or prints a credential. `start`, `status`, `stop`, and guarded `remove` manage only the configured local Peer process and runtime database.

## Runtime Ownership

The peer runtime owns its SQLite persistence. Operator and test clients use public HTTP APIs only:

- `GET /operator/connections`
- `POST /operator/connections/{request_id}/approve`
- `POST /operator/connections/{request_id}/reject`
- `GET /operator/messages`
- `GET /operator/audit`

No TUI or client reads the peer database directly.

## Message Lifecycle

The persisted message lifecycle is:

```text
sent -> routed -> delivered -> received -> processing -> responded
```

Terminal failure states:

```text
failed
rejected
```

Each message records:

- `message_id`
- `correlation_id`
- `trace_id`
- `ack_id`
- request and response payloads with secret-like fields redacted
- status history
- audit events

## Local Conformance Test

The local black-box conformance test starts two independent loopback peer runtimes with:

- different ports
- different peer identities
- different SQLite databases
- different credential secret files
- the exact same `agentcom-peer` executable

The test verifies:

- Agent Card discovery and validation.
- Pairing request state `WAITING FOR APPROVAL`.
- Approval through public operator API.
- One A2A HTTP+JSON message via `POST /message:send` and one response.
- Acknowledgement, lifecycle ordering, correlation, trace, and persisted audit.
- Replay rejection.
- Restart persistence for approved connection and audit.
- Rejected second connection and route denial.

This test proves internal consistency only. It does not prove interoperability with independent A2A implementations.

## Independent Interoperability Gate

The Phase 1 gate was run from ephemeral Docker environments without installing dependencies into the host Python environment.

Official Python SDK:

```text
a2a-sdk==1.1.2
```

Verified:

- The official SDK fetched and parsed `/.well-known/agent-card.json`.
- The official SDK selected the advertised `HTTP+JSON` interface.
- The parsed interface reported protocol version `1.0` and the advertised loopback URL.
- `A2A-Version: 1.0` was sent by the official client environment.
- Official SDK `send_message` succeeded against `POST /message:send`.
- The official SDK parsed the returned response as a task with terminal state `TASK_STATE_COMPLETED`.
- AgentCom-routed SDK sends used transport headers for peer routing fields.
- Peer B persisted the message and retained it after restart.
- Replay through the official SDK path was rejected.
- Missing authentication was rejected.
- Invalid authentication was rejected.
- Unsupported A2A version `0.3` was rejected.
- Credentials were supplied in HTTP headers, not message payloads.

The official SDK sends a nested A2A `SendMessageRequest`; the current runtime accepts it. AgentCom-specific sender, skill, replay, and routing data are carried through transport headers or supported metadata.

Official TCK:

```text
a2a-tck commit 5996b79f9cefa6fc390980e383e358a66fb9e49e
HTTP+JSON MUST-level run
Result: process exit 0
Compatibility summary: overall_compatibility 100.0%, must_compatibility 100.0%
Observed report table: MUST passed 52, failed 23, skipped 39, total 114; no failed requirements emitted and no per-result failures in compatibility.json
```

The TCK scenario behavior is implemented only in `tests/support/tck_scenario_driver.py` and launched only by `tests/support/run_tck_peer.py`. It is not selectable in production configuration and is not the normal reference driver.

Do not claim signed-card, mTLS, production identity proofing, key rotation, or optional transport support from Phase 1.

## Example Deployment Identities

Connexin, Endoglin, and TGF-B are example deployment identities only. They must remain configuration data. TGF-B may refer to a node or an agent; use explicit `node_id` and `agent_id` fields to avoid ambiguity.

## Deployment Boundary

Phase 1 is local only. It does not deploy to any external host, open public ports, modify firewall/SSH/Tailscale/container settings, or start public tunnels.
