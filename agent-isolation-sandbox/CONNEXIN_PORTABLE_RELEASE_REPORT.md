# Connexin Portable Release Report

## Decision

ROOTLESS-PORTABLE RELEASE PASS

## Scope

Phase P2 created a generic, target-neutral Connexin Docker Compose release that is compatible with both rootless and rootful Docker without host-specific UID assumptions.

This release does not depend on Tailscale, a fixed host, a fixed public IP, a fixed subordinate UID range, or a target-specific path. It does not deploy to or contact any external target.

The existing proven baseline stack was not modified, rebuilt, restarted, stopped, or removed.

## P1 Preservation

The P1 archive was preserved as an audit artifact:

- `portable_release/releases/connexin-portable-0.1.0-p1.tar.gz`
- `portable_release/releases/connexin-portable-0.1.0-p1.tar.gz.sha256`

P2 generated a separate versioned archive and checksum.

## Files Changed

Portable release files changed or added:

- `portable_release/PORTABLE_RELEASE_VERSION`
- `portable_release/PORTABLE_RELEASE_MANIFEST.txt`
- `portable_release/PORTABLE_RELEASE_README.md`
- `portable_release/.env.portable.example`
- `portable_release/docker-compose.portable.yml`
- `portable_release/scripts/build_release.py`
- `portable_release/scripts/init_deployment.py`
- `portable_release/scripts/portable_common.py`
- `portable_release/scripts/preflight.py`
- `portable_release/scripts/start.py`
- `portable_release/scripts/status.py`
- `portable_release/scripts/verify.py`
- `portable_release/scripts/stop.py`
- `portable_release/scripts/rollback.py`
- `portable_release/verifier/portability_verifier.py`
- `portable_release/verifier/rootless_compatibility_verifier.py`
- `CONNEXIN_PORTABLE_RELEASE_REPORT.md`

Generated artifacts:

- `portable_release/releases/connexin-portable-0.1.1-p2.tar.gz`
- `portable_release/releases/connexin-portable-0.1.1-p2.tar.gz.sha256`

## Secret Delivery Mechanism

P2 uses private file-backed Compose secrets:

- Host secret files are generated with mode `0640`.
- Host secret files are not world-readable.
- No host `chown` to UID `10001` is required.
- No subordinate UID, target username, or rootless UID mapping is hard-coded.
- Services that need secrets run as non-root UID `10001` with group `0`.
- Docker mounts the secret files at `/run/secrets/...`.
- `external_edge` continues reading secrets from `/run/secrets`.
- `gateway` now supports `CONNEXIN_GATEWAY_TOKEN_FILE` in the staged portable source and reads its token from `/run/secrets/connexin_gateway_token`.
- The gateway token is not placed directly in a service environment variable.

Secret values were not printed, embedded in the archive, emitted in reports, or exposed through resolved Compose output.

## Ledger Volume Mechanism

P2 replaces the default host bind-mounted ledger directory with a Compose named volume:

- Volume: `message_bus_ledger`
- Mount: `/app/logs`
- Runtime writer: `message_bus`, UID `10001`

A one-shot initializer service prepares the ledger volume:

- Service: `message_bus_volume_init`
- Runs before `message_bus`
- Uses `python:3.12-slim`
- Runs as root only for the initialization step
- Has no network access: `network_mode: none`
- Uses `read_only: true`
- Uses `/tmp` tmpfs
- Drops all capabilities, then adds only:
  - `DAC_OVERRIDE`
  - `FOWNER`
- Creates `message_ledger.jsonl`
- Sets group-writable ledger permissions
- Exits before normal runtime starts

Normal runtime services remain non-root. Rollback does not delete named volumes unless `--delete-volumes` is explicitly supplied.

## Runtime Services

Included services:

- `external_edge`
- `gateway`
- `message_bus`
- `worker`
- `reviewer`
- `message_bus_volume_init` one-shot initializer

The preserved workflow is:

`external_edge -> gateway -> message_bus -> worker -> reviewer -> gateway -> external_edge`

Only `external_edge` is publishable, bound to loopback by default. `gateway`, `message_bus`, `worker`, and `reviewer` remain private Docker services.

## Non-Root Proof

The isolated smoke verifier confirmed runtime service UIDs:

- `external_edge`: UID `10001`
- `gateway`: UID `10001`
- `message_bus`: UID `10001`
- `worker`: UID `10001`
- `reviewer`: UID `10001`

The one-shot volume initializer is the only root container and exits before `message_bus` starts.

## Validation Results

Baseline before P2:

- `python3 verifier/run_all.py`: PASS
- `overall`: PASS

P2 compatibility verifier:

- `python3 portable_release/verifier/rootless_compatibility_verifier.py`: PASS
- Docker mode on this host: rootful or not reported as rootless
- Private file-backed secret readable by UID `10001`: PASS
- Named ledger volume writable by UID `10001`: PASS
- Normal `docker compose down` preserves named volume data: PASS

P2 archive and smoke validation:

- Python compile validation: PASS
- Manifest validation: PASS
- Archive checksum validation: PASS
- Archive scan for private env files, logs, caches, runtime state, secret-like values, and target-specific values: PASS
- Base image metadata check: PASS
- Extracted-package Compose validation: PASS
- Extracted-package preflight: PASS
- Isolated rootful smoke test on current daemon: PASS
- Smoke workflow through external edge, gateway, message bus, worker, and reviewer: PASS
- Secret value absent from smoke logs: PASS
- External edge cannot resolve `message_bus`, `worker`, or `reviewer`: PASS

Baseline after P2:

- `python3 verifier/run_all.py`: PASS
- `overall`: PASS

## Architecture Support

Base image checked:

- `python:3.12-slim`

Static image metadata result:

- `linux/amd64`: supported
- `linux/arm64`: supported

The live smoke test was run on the current host architecture only.

## P2 Archive

Archive:

- `portable_release/releases/connexin-portable-0.1.1-p2.tar.gz`

Checksum:

- `portable_release/releases/connexin-portable-0.1.1-p2.tar.gz.sha256`

SHA-256:

`26344cf02e6430c8236bf4a81b2362a68d6624afffd7028b61f988e963246649`

## Target Rootless Validation Commands

On a target host, after extracting the P2 archive:

```bash
python3 scripts/init_deployment.py
python3 scripts/preflight.py
python3 verifier/rootless_compatibility_verifier.py
python3 scripts/start.py
python3 scripts/verify.py
python3 scripts/status.py
```

Rollback without deleting data:

```bash
python3 scripts/rollback.py
```

Explicit destructive rollback:

```bash
python3 scripts/rollback.py --delete-data --delete-volumes
```

## Remaining Limitations

- Rootless Docker may not enforce every resource-control type equally across hosts. Unsupported I/O throttling should be reported as a host limitation.
- ARM64 support is based on base-image metadata, not a live ARM64 smoke test.
- The package is source-build based and does not publish images to a registry.
- Optional host-bind ledger mode is intentionally not the default and should require an explicit safe permission procedure if added later.
- This is not a production operations package with backup, migration, certificate automation, centralized logging, or external availability management.

## Final Statement

P2 fixes the real rootless portability issue by removing host UID assumptions, avoiding world-readable secrets, using private file-backed Compose secrets readable by non-root UID `10001` through group `0`, and replacing the default ledger bind mount with a portable named-volume initializer.

Final decision: ROOTLESS-PORTABLE RELEASE PASS
