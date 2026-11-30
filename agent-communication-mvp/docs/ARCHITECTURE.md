# Architecture

## Flow

```text
Browser UI
  -> FastAPI Control Plane
  -> Coordinator connector
  -> Transport Router
  -> Analytics connector
  -> Transport Router
  -> Reviewer connector
  -> Transport Router
  -> Coordinator connector
  -> SSE notification stream and task API
```

## Components

- `platform/app`: FastAPI app, Control Plane persistence, and UI/API routes.
- `router/app`: default-deny route authorization and message dispatch records.
- `connectors`: per-agent boundaries that validate inbound identity and call only the owned agent.
- `agents`: deterministic synthetic agent behavior.
- `shared`: task state machine, replay guard, and JSON parsing helpers.
- `sdk`: future protocol adapter boundary.
- `contracts`: versioned JSON examples for messages, tasks, and notifications.

SQLite is opened with WAL mode by the Control Plane. Phase 1 runs as one local process for safety, but the code keeps explicit connector and routing boundaries so later process isolation can be added without changing the product semantics.
