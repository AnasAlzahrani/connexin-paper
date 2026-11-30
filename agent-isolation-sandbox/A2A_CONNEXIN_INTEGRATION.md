# Connexin A2A Phase 2B-A Integration Preparation

## Purpose

Phase 2B-A prepares an isolated experimental A2A peer that can reach the real Connexin Gateway A2A interface without modifying the baseline architecture.

This phase stops before sending a valid authenticated `ticket_triage` request.

## Approved Flow

```text
external experimental A2A peer
-> isolated local transport
-> existing Connexin Gateway on host port 18080
-> existing Message Bus
-> real worker
-> real reviewer
-> existing Gateway response
```

## Baseline Boundary

Allowed baseline entrypoints:

```text
GET  http://host.docker.internal:18080/.well-known/agent-card.json
POST http://host.docker.internal:18080/a2a
```

Forbidden paths:

- no direct Message Bus access
- no direct worker access
- no direct reviewer access
- no baseline Docker service-name access
- no Message Bus publish/retrieve/ack from experimental containers
- no use or impersonation of the Gateway Message Bus identity

## Experimental Project

Compose project:

```text
connexin-a2a-connexin-integration
```

Compose file:

```text
docker-compose.a2a-connexin-integration.yml
```

Service:

```text
external_peer
```

The peer is attached only to:

```text
connexin_a2a_peer_net
```

No experimental ports are published on the VPS host.

## Authentication

The experimental peer receives only:

```text
CONNEXIN_GATEWAY_TOKEN
```

The private file `.env.a2a.connexin` must have mode `600`.

Token values must never be printed, logged, embedded in docs, or pasted into chat.

## Manual Commands

Fetch the Agent Card:

```sh
docker compose --env-file .env.a2a.connexin -f docker-compose.a2a-connexin-integration.yml exec -T external_peer python3 manual_client.py agent-card
```

Send one valid A2A ticket triage request:

```sh
docker compose --env-file .env.a2a.connexin -f docker-compose.a2a-connexin-integration.yml exec -T external_peer python3 manual_client.py triage --title "Login locked" --description "User cannot log in after password reset and account is locked" --category "account_access"
```

## Expected Successful Response Fields

The successful triage command should print sanitized JSON with:

- `http_status: 200`
- `status: completed`
- `trace_id`
- `task_id`
- `review_status`
- `priority`
- `recommended_action`
- `message_bus_path`

## Validation Before Manual Request

The verifier checks:

- static Compose shape
- no host-published ports
- no baseline Docker network attachment
- no Docker socket mount
- no sensitive host mounts
- Agent Card route reachable
- missing Bearer token returns `401`
- wrong Bearer token returns `401`
- external peer cannot resolve/reach `message_bus`, `worker`, or `reviewer`
- logs do not contain Authorization markers

It intentionally does not send a valid authenticated ticket request.

## Rollback

Stop only the experimental integration project:

```sh
docker compose --env-file .env.a2a.connexin -f docker-compose.a2a-connexin-integration.yml down
```
