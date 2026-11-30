# Connexin Local Two-Device A2A Simulation

## Purpose

This experiment simulates two independent local devices inside the Connexin VPS:

```text
worker device -> local transport router -> reviewer device
```

It is a local infrastructure simulation only. It does not use Tailscale, external devices, external services, or production agent workflow logic.

## Baseline Protection

The verified Connexin baseline remains unchanged:

- `docker-compose.yml` is not modified.
- baseline runtime files are not modified.
- baseline policies and verifiers are not modified.
- the existing Tailscale experiment files are not removed or replaced.
- the Message Bus baseline remains available separately.

The local simulation uses a separate Compose project:

```text
connexin-a2a-local-simulation
```

and a separate Compose file:

```text
docker-compose.a2a-local-simulation.yml
```

## Network Topology

```text
worker_device
  IP: 10.241.1.10
  network: worker_local_net / 10.241.1.0/24
  A2A port: 19081

transport_router
  worker-side IP: 10.241.1.254
  reviewer-side IP: 10.241.2.254
  network: worker_local_net + reviewer_local_net
  router port: 18080

reviewer_device
  IP: 10.241.2.10
  network: reviewer_local_net / 10.241.2.0/24
  A2A port: 19082
```

Worker and reviewer do not share a Docker network. The transport router is the only container attached to both networks.

No ports are published on the VPS host.

## Transport Router

The router is a stateless HTTP forwarder.

It does not:

- act as a Message Bus
- queue tasks
- modify A2A payloads
- expose host ports
- mount the Docker socket
- log token values

It does:

- enforce a small route allowlist
- forward `Authorization` headers
- forward requests to the correct agent endpoint
- add a response header with safe transport latency metadata

Allowed routes:

```text
worker -> reviewer:19082
reviewer -> worker:19081
```

Denied routes:

```text
worker -> worker
reviewer -> reviewer
unknown sender
unknown destination
direct worker -> reviewer Docker path
direct reviewer -> worker Docker path
```

## A2A Paths

Worker to reviewer:

```text
worker_device
-> http://10.241.1.254:18080/route/reviewer/a2a
-> transport_router
-> http://10.241.2.10:19082/a2a
-> reviewer_device
```

Reviewer to worker:

```text
reviewer_device
-> http://10.241.2.254:18080/route/worker/a2a
-> transport_router
-> http://10.241.1.10:19081/a2a
-> worker_device
```

The probe applications do not call Docker peer service names.

## Agent Endpoints

Each probe agent exposes:

```text
GET /health
GET /.well-known/agent-card.json
POST /a2a
```

The probe apps are infrastructure connectivity probes, not final worker/reviewer business logic.

## Authentication

`POST /a2a` requires:

```text
Authorization: Bearer <token>
```

Tokens are generated locally in `.env.a2a.local`. Do not print token values.

## Environment Files

Template:

```text
.env.a2a.local.example
```

Private runtime file:

```text
.env.a2a.local
```

The private runtime file must have mode `600`.

## Start Command

```sh
docker compose \
  --env-file .env.a2a.local \
  -f docker-compose.a2a-local-simulation.yml \
  up -d --build
```

## Validation

Static validation:

```sh
python3 verifier/a2a_local_simulation_validation.py --static-only
```

Live validation:

```sh
python3 verifier/a2a_local_simulation_validation.py
```

The verifier checks:

- different private IPs
- different subnets
- no shared worker/reviewer Docker network
- router is the only bridge container
- no host-published ports
- direct worker/reviewer connectivity blocked
- Agent Cards reachable through router
- missing/wrong token returns `401`
- bidirectional valid `message/send` succeeds
- `trace_id` and `task_id` are preserved
- latency is recorded
- no token values are printed

## Rollback

Stop only the local simulation stack:

```sh
docker compose \
  --env-file .env.a2a.local \
  -f docker-compose.a2a-local-simulation.yml \
  down
```

Do not delete files or volumes unless separately approved.
