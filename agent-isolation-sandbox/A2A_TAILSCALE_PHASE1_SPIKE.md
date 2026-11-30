# Connexin A2A-over-Tailscale Phase 1 Spike

## Purpose

This is a local infrastructure connectivity spike only.

Goal:

```text
connexin-worker-a2a -> connexin-reviewer-a2a
```

The spike is designed to prove that two isolated local containers can receive independent Tailscale identities and communicate through A2A over Tailscale.

This is not the final Connexin agent workflow.

## Baseline Protection

The verified baseline remains untouched:

- `docker-compose.yml` is not modified.
- `gateway/main.py` is not modified.
- `message_bus/main.py` is not modified.
- `agent_alpha/main.py` is not modified.
- `agent_beta/main.py` is not modified.
- existing policies are not modified.
- existing verifiers are not modified.
- current baseline containers and networks are not changed by this file package.

The experiment uses:

```text
docker-compose.a2a-tailscale.yml
```

with Compose project name:

```text
connexin-a2a-experiment
```

## Architecture

Services:

```text
worker_tailscale
worker_a2a
reviewer_tailscale
reviewer_a2a
```

Network layout:

```text
worker_a2a -> network namespace of worker_tailscale -> worker_a2a_net

reviewer_a2a -> network namespace of reviewer_tailscale -> reviewer_a2a_net
```

The worker and reviewer probe applications do not share a normal Docker application network.

The only intended cross-agent path is:

```text
worker_a2a
-> localhost userspace HTTP proxy
-> worker_tailscale
-> Tailnet
-> reviewer Tailscale node port 19082
-> inbound userspace forwarder
-> reviewer_a2a localhost:19082
```

`network_mode: service:<tailscale-sidecar>` gives the probe application access to the sidecar's localhost proxy and inbound namespace. It does not, by itself, route ordinary application traffic through Tailscale.

## Identities

Recommended Tailscale node identities:

```text
connexin-worker-a2a
connexin-reviewer-a2a
```

Recommended tags:

```text
tag:connexin-a2a-worker
tag:connexin-a2a-reviewer
```

## Ports

Probe application ports:

```text
worker: 19081
reviewer: 19082
```

No host ports are published by the experiment Compose file.

## Userspace Networking Mechanism

The Tailscale sidecars are configured with:

```text
TS_USERSPACE=true
TS_OUTBOUND_HTTP_PROXY_LISTEN=127.0.0.1:1055
TS_DEST_IP=127.0.0.1
```

This avoids:

- privileged mode
- `NET_ADMIN`
- `/dev/net/tun`
- kernel networking changes

### Outbound Path

The probe application must call its peer through its own sidecar's userspace HTTP proxy:

```text
probe application
-> http://127.0.0.1:1055
-> local tailscaled userspace proxy
-> peer MagicDNS/Tailscale URL
```

The probe app is configured with:

```text
A2A_OUTBOUND_HTTP_PROXY=http://127.0.0.1:1055
```

Peer URLs must use the target Tailscale identity or Tailscale IP, for example:

```text
http://connexin-reviewer-a2a:19082/a2a
http://connexin-worker-a2a:19081/a2a
```

They must not use Docker service names such as `reviewer_a2a`, `reviewer_tailscale`, `worker_a2a`, or `worker_tailscale`.

Do not configure `NO_PROXY` for the target agent hostname, because that would bypass the userspace proxy.

### Inbound Path

The sidecars are configured with:

```text
TS_DEST_IP=127.0.0.1
```

In this sidecar pattern, the probe app shares the Tailscale sidecar network namespace and listens on its local application port. `TS_DEST_IP=127.0.0.1` is intended to forward incoming tailnet traffic to localhost while preserving the requested destination port:

```text
reviewer Tailscale node:19082
-> TS_DEST_IP forward target 127.0.0.1
-> reviewer probe app listening on 0.0.0.0:19082
```

No probe ports are published on the VPS host or public interface.

Userspace networking supports outbound proxy-style operation through the configured HTTP proxy. Inbound access is explicitly configured with `TS_DEST_IP=127.0.0.1`.

Important blocker to validate during live approval:

If `TS_DEST_IP=127.0.0.1` does not preserve the requested destination port or cannot forward inbound tailnet traffic to the probe app in this container sidecar pattern, the experiment must stop and report the blocker. Do not silently switch to kernel networking, `NET_ADMIN`, `/dev/net/tun`, or privileged mode.

## Required Environment Variables

Use `.env.a2a.example` as a template.

Required variables:

```text
TS_AUTHKEY_WORKER_A2A
TS_AUTHKEY_REVIEWER_A2A
A2A_WORKER_TOKEN
A2A_REVIEWER_TOKEN
A2A_WORKER_URL
A2A_REVIEWER_URL
```

Internal Compose-only variables:

```text
A2A_OUTBOUND_HTTP_PROXY
```

This is set by `docker-compose.a2a-tailscale.yml` to the sidecar-local HTTP proxy.

Do not commit real values.

Do not print auth keys or Bearer tokens.

Do not create `.env.a2a` until the live experiment is explicitly approved.

## Probe App Endpoints

Each probe application exposes:

```text
GET /health
GET /.well-known/agent-card.json
POST /a2a
GET /probe/peer
```

`POST /a2a`:

- requires `Authorization: Bearer <token>`
- preserves `trace_id`
- preserves `task_id`
- records a delivery receipt
- returns a per-request duration
- rejects unauthorized senders/routes

`GET /probe/peer`:

- is a local infrastructure trigger
- sends a `message/send` probe to the configured peer URL
- records peer request latency

## Later Start Command

Do not run this until explicitly approved.

```sh
docker compose \
  --env-file .env.a2a \
  -f docker-compose.a2a-tailscale.yml \
  up -d --build
```

## Later Validation Procedure

After live approval and Tailscale auth-key setup:

1. Start the experiment stack.
2. Confirm two distinct Tailscale nodes exist:
   - `connexin-worker-a2a`
   - `connexin-reviewer-a2a`
3. Confirm distinct Tailscale IPs.
4. Confirm distinct MagicDNS names.
5. Confirm no shared Docker application network.
6. Confirm worker can call reviewer through reviewer MagicDNS/Tailscale URL.
7. Confirm Docker service-name bypass is unavailable.
8. Confirm missing/wrong A2A token returns `401`.
9. Confirm valid probe request succeeds.
10. Confirm `trace_id` and `task_id` are preserved.
11. Confirm latency is recorded.
12. Confirm baseline stack remains running and unchanged.

## Static Validation Command

This command validates only the generated files and Compose shape.

```sh
python3 verifier/a2a_tailscale_phase1_validation.py
```

It does not start containers or create Tailscale nodes.

## Rollback

If the live experiment is later started, remove it with:

```sh
docker compose \
  --env-file .env.a2a \
  -f docker-compose.a2a-tailscale.yml \
  down
```

Optional volume cleanup, only after explicit approval:

```sh
docker volume rm connexin-a2a-experiment_worker_tailscale_state
docker volume rm connexin-a2a-experiment_reviewer_tailscale_state
```

Also revoke or delete the experimental Tailscale nodes and auth keys from the tailnet admin console.

## Current Status

Phase 1 creates experimental files only.

No live Tailscale nodes are created.

No containers are started.

No baseline files are modified.
