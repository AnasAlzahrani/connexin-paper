# Architecture Diagram

## Default Architecture

```text
                         Host
                          |
                          | http://localhost:18080
                          v
                   +--------------+
                   |   gateway    |
                   | public entry |
                   +--------------+
                          |
                          | gateway_net
                          v
                   +--------------+
                   | message_bus  |
                   | policy/audit |
                   +--------------+
                    /            \
                   /              \
          alpha_net                beta_net
                 /                  \
                v                    v
        +--------------+      +--------------+
        |    worker    |      |   reviewer   |
        | internal     |      | internal     |
        +--------------+      +--------------+
```

## Docker Networks

```text
gateway_net:
  gateway <-> message_bus

alpha_net:
  worker <-> message_bus

beta_net:
  reviewer <-> message_bus
```

`worker` and `reviewer` do not share a default Docker network.

## Message Bus Path

All default agent communication is mediated by `message_bus`:

```text
gateway  -> message_bus -> worker
worker   -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

`message_bus` is the default policy enforcement, ledger, and metrics point.

## Blocked Direct Path

Default direct service-to-service access between `worker` and `reviewer` is blocked:

```text
worker  -X->  reviewer
reviewer -X-> worker
```

This is verified by the isolation and egress validators.

## Benchmark-Only Direct Route

Direct `worker -> reviewer` connectivity exists only in benchmark mode when the Compose override is explicitly used:

```text
docker compose -f docker-compose.yml -f docker-compose.direct-benchmark.yml up -d
```

Benchmark-only topology:

```text
        +--------------+      direct_benchmark_net      +--------------+
        |    worker    | <----------------------------> |   reviewer   |
        +--------------+                                +--------------+
```

This mode is experimental, separate from the default verifier baseline, and must not be treated as the default architecture.

## Ticket Workflow Path

The implemented ticket triage workflow uses Message Bus only:

```text
Client
  |
  | POST /run-ticket-workflow
  v
gateway
  |
  | ticket_triage_request
  v
message_bus
  |
  v
worker
  |
  | ticket_triage_draft
  v
message_bus
  |
  v
reviewer
  |
  | ticket_triage_result
  v
message_bus
  |
  v
gateway
  |
  | final reviewed result
  v
Client
```

Workflow summary:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

