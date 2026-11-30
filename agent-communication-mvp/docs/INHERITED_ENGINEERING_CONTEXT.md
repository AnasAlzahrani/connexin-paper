# Inherited Engineering Context

Reusable engineering lessons for Agent Communication MVP:

- Keep the new product isolated from prior projects. Historical names, addresses, tokens, hostnames, domain-specific workflows, and implementation details must not be copied into runtime code or user-facing documentation.
- Preserve a least-privilege design. Every agent should have a narrow identity, declared responsibility, explicit tools, and a small set of allowed message types.
- Treat connector boundaries as security boundaries. Agents should receive work through their connector interface, not by sharing arbitrary internal objects or direct transport access.
- Use default-deny routing. Every sender, receiver, message type, and pipeline stage should be denied unless policy explicitly allows it.
- Keep approvals visible. Connection requests and task-review gates should have recorded request, approval, denial, and notification states.
- Verify the behavior that matters. Tests should prove successful routes, denied routes, replay rejection, invalid task-state rejection, JSON contract parsing, SSE notification formatting, and syntax compilation.
- Keep traceability lightweight but consistent. Use task IDs, message IDs, nonces, timestamps, idempotency keys, route decisions, and state transitions to connect events across the workflow.
- Design task states as a finite state machine. Reject out-of-order transitions instead of silently correcting them.
- Add an adapter boundary for future agent protocol integrations. The adapter may expose compatible shapes later, but the MVP must not claim protocol compliance before conformance testing exists.
- Avoid arbitrary shell access, broad host mounts, public exposure, real customer data, clinical data, Docker socket access, privileged containers, and hidden network paths.
- Keep failures explicit. Replay attempts, stale timestamps, unknown identities, denied routes, invalid transitions, malformed JSON, and review rejection should produce clear errors and audit notifications.
