# Review Gate Policy

## Allowed Automatic Fixes

Codex may automatically fix:

- syntax errors
- broken imports
- failing unit tests caused by implementation bugs
- documentation typos
- small test fixes that do not change architecture

## Requires Approval Before Fixing

Codex must request approval before:

- changing Docker networks
- changing Message Bus architecture
- adding direct agent-to-agent communication
- adding new services
- changing the security model
- changing route policy semantics
- adding external services like Redis, Kafka, RabbitMQ, Kubernetes
- changing the project roadmap
- declaring the architecture final

## Final Rule

Codex may fix bugs automatically, but architecture decisions require human approval.
