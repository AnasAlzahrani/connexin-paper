# MVP Scope

## In Scope

- Three distinct agents: Coordinator Agent, Analytics Agent, Reviewer Agent.
- Control Plane for registry, presence, connection requests, approvals, tasks, and notifications.
- Transport Router with allowlisted routes and default deny.
- Connector boundaries around all three agents.
- Synthetic analytics data and artifact metadata.
- Replay protection using message ID, nonce, timestamp, and idempotency key.
- Visible task-state and pipeline progression.
- SSE notifications.
- Local SQLite WAL persistence.
- Adapter boundary for possible later A2A integration without claiming A2A v1 compliance.

## Out of Scope

- Public deployment.
- Starting containers as part of verification.
- Existing container, network, volume, port, or credential changes.
- Arbitrary shell execution.
- Docker socket access.
- Real customer, production, or clinical data.
- Direct agent-to-agent transport outside router policy.
- Claims of A2A conformance.
