# Connexin Portable Docker Compose Release

## Purpose

This package is a generic, target-neutral Connexin release. It is intended for deployment on compatible Docker Compose hosts without changing application source code per target.

It is not specific to any one VPS, hostname, Tailscale node, public IP, user, or device.

## Included Runtime

The portable runtime preserves the proven Connexin workflow:

```text
external A2A peer
  -> external_edge
  -> gateway
  -> message_bus
  -> worker
  -> reviewer
  -> gateway
  -> external_edge
```

Included services:

- `external_edge`: official SDK A2A boundary
- `gateway`: internal Connexin gateway
- `message_bus`: internal policy, ledger, and metrics service
- `worker`: rule-based ticket triage worker
- `reviewer`: rule-based ticket review role

The local simulation, Tailscale experiments, external peer experiments, logs, caches, private env files, secrets, runtime state, and Docker volumes are excluded.

## Configuration

Run:

```bash
python3 scripts/init_deployment.py
```

This creates deployment-local directories and secret placeholders with local generated values. Secret values are not printed.

Edit `.env.portable` for:

- `COMPOSE_PROJECT_NAME`
- `CONNEXIN_NODE_ID`
- `CONNEXIN_PUBLIC_A2A_URL`
- `CONNEXIN_A2A_HOST_PORT`
- `CONNEXIN_OUTPUT_PATH`
- resource limits
- secret file paths
- log level

Do not advertise `localhost` in `CONNEXIN_PUBLIC_A2A_URL` unless the deployment is intentionally local-only.

## Secrets

P2 uses private file-backed Compose secrets for rootless and rootful Docker compatibility.

Host secret files are generated with mode `0640`; they are not world-readable. Runtime services that need secrets run with non-root UID `10001` and group `0`, allowing them to read Docker's root-owned mounted secret files without running as root.

Secret values are not placed directly in service environment variables. The Gateway reads its token from:

```text
/run/secrets/connexin_gateway_token
```

## Preflight

Read-only host checks:

```bash
python3 scripts/preflight.py
```

Checks include Docker, Docker Compose, architecture, disk, memory, port conflicts, required files, and secret-file permissions.

Rootless/rootful compatibility checks:

```bash
python3 verifier/rootless_compatibility_verifier.py
```

This disposable verifier checks private secret readability by UID `10001`, named ledger volume write access, normal `down` persistence, and cleanup. It does not print secret values.

## Start

```bash
python3 scripts/start.py
```

Only `external_edge` publishes a host port, bound to `127.0.0.1:${CONNEXIN_A2A_HOST_PORT}` by default. `gateway`, `message_bus`, `worker`, and `reviewer` remain private Docker services.

The Message Bus ledger uses a Compose named volume by default. A one-shot `message_bus_volume_init` service prepares the ledger path, then exits before `message_bus` starts.

## Status

```bash
python3 scripts/status.py
```

## Verify

```bash
python3 scripts/verify.py
```

This verifies health, Agent Card, authentication, workflow completion, internal isolation, and secret leakage checks for the selected Compose project.

## Stop

```bash
python3 scripts/stop.py
```

## Rollback

```bash
python3 scripts/rollback.py
```

Rollback stops only the selected Compose project. It does not delete persistent data or named volumes by default.

To delete deployment data or named volumes, explicit destructive flags are required:

```bash
python3 scripts/rollback.py --delete-data --delete-volumes
```

## Architecture Support

Base images currently use `python:3.12-slim`. Static image metadata checks are performed by `verifier/portability_verifier.py`.

Do not claim ARM64 compatibility unless the verifier reports it or a target-device smoke test confirms it.
