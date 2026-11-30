# Threat Model

## Assets

- Agent identities and route policy.
- Task state and notification history.
- Synthetic analytics artifact metadata.
- Replay cache and idempotency records.

## Trust Boundaries

- Browser to FastAPI API.
- Coordinator, Analytics, and Reviewer connector interfaces.
- Transport Router route decisions.
- SQLite persistence boundary.
- Future protocol adapter boundary.

## Controls

- Default-deny route policy.
- Distinct identities for the three agents.
- Connector checks before agent execution.
- Replay checks on message ID, nonce, timestamp, and idempotency key.
- Finite state-machine task transitions.
- Synthetic-only data generation.
- Future Compose port bound to `127.0.0.1`.

## Explicit Non-Goals

- No arbitrary shell tools.
- No Docker socket mount.
- No privileged containers.
- No public listener requirement.
- No clinical data.
- No external APIs.
- No A2A conformance claim.

## Failures to Avoid

- Treating historical implementation details as product requirements.
- Adding broad identities such as generic workers.
- Allowing undeclared routes or direct agent hops.
- Reusing stale message IDs, nonces, or idempotency keys.
- Skipping review before returning results to the UI.
