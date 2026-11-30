# Connexin Signed Bundle Distribution Report

## Purpose

This report documents the local foundation for signed Docker bundle
distribution, enrollment, secure download, update, and rollback. It does not
deploy public infrastructure and does not contact external devices or registries.

## Files Created Or Modified

- `distribution/connexin`
- `distribution/connexin-admin`
- `distribution/maintainer/build_signed_bundles.py`
- `distribution/bootstrap/build_bootstrap.py`
- `distribution/bootstrap/install.sh`
- `distribution/bootstrap/README.md`
- `distribution/enrollment_service/Dockerfile`
- `distribution/enrollment_service/requirements.txt`
- `distribution/enrollment_service/service.py`
- `distribution/control_plane/docker-compose.control-plane.yml`
- `distribution/control_plane/nginx.connexin-download.conf`
- `distribution/control_plane/backup.sh`
- `distribution/control_plane/restore.sh`
- `distribution/verifier/distribution_validation.py`
- `distribution/SIGNED_BUNDLE_ARCHITECTURE.md`
- `distribution/BOOTSTRAP_TRUST.md`
- `distribution/ENROLLMENT_SERVICE.md`
- `distribution/ADMIN_GUIDE.md`
- `distribution/RECIPIENT_INSTALL_GUIDE.md`
- `distribution/OFFLINE_BUNDLE_GUIDE.md`
- `distribution/CONTROL_PLANE_DEPLOYMENT.md`
- `CONNEXIN_SIGNED_BUNDLE_DISTRIBUTION_REPORT.md`

No baseline runtime source, baseline Compose, policies, existing verifiers,
portable P1/P2 archives, secrets, logs, volumes, Tailscale state, or external
device configuration was modified.

## Bundle Format And Contents

Each release directory contains:

- `manifest.json`
- `manifest.json.sha256`
- `manifest.json.minisig` or equivalent standard signature
- one compressed Docker image archive per runtime service
- optional SBOM files

Required runtime bundles:

- `external-edge`
- `gateway`
- `message-bus`
- `worker`
- `reviewer`

The manifest records service name, version, edition, channel, architecture,
archive name, archive SHA-256, byte size, compression, and expected Docker image
ID/config digest.

## Maintainer Release Flow

1. Build the five runtime images from an explicit allowlist.
2. Tag each image with an immutable versioned tag.
3. Export each image separately with `docker image save`.
4. Compress with zstd when available, otherwise gzip.
5. Generate the canonical signed-bundle manifest.
6. Sign the manifest with Minisign or Cosign.
7. Publish artifacts through the control-plane download path.

No source build contexts, `.env` files, secrets, logs, volumes, caches,
credentials, runtime state, or Git metadata are packaged into recipient
artifacts.

## Administrator Flow

The administrator creates one-time invitations using `connexin-admin invite`.
The invitation secret is displayed exactly once or written to a `0600` output
file. Devices can be listed and revoked. Revocation blocks future manifest
access, artifact authorization, and credential refresh, but cannot delete
already downloaded recipient-controlled images.

## Online Recipient Flow

`connexin install` is scaffolded to prompt privately for an invitation and redeem
it with the Enrollment Service. The current local foundation fails closed instead
of contacting an unconfigured production service.

Production online installation will:

1. redeem invitation over HTTPS;
2. store opaque device credential privately;
3. fetch authorized signed manifest;
4. download only required or changed service bundles;
5. verify signature, checksum, size, service allowlist, architecture, edition,
   and channel;
6. run `docker load`;
7. generate local secrets and Compose;
8. remain stopped unless `--start` is supplied.

## Offline Flow

`connexin install --bundle-dir /trusted/release/directory` validates a trusted
signed bundle directory and prepares the deployment without the Enrollment
Service. Offline delivery cannot be remotely revoked.

## Signing And Trust

Production verification requires Minisign or Cosign with a configured trusted
public key or identity. No custom cryptography was implemented. No production
private signing key was generated or packaged.

Checksums are integrity checks, not an independent trust root when downloaded
from the same compromised server.

## Secret Storage

Recipient application secrets and device credentials are private local files.
They are never accepted as command-line arguments and must never be printed.
The deployment Compose uses secret files under `/run/secrets`.

## Update And Rollback

The existing CLI update/rollback behavior is preserved and extended toward the
bundle backend:

- updates verify new release state before switching;
- failed verification restores the previous manifest and Compose;
- rollback restores a previous verified state;
- stop preserves the ledger volume.

## Validation Evidence

Validated locally:

- baseline before: PASS / overall PASS
- distribution Python compile: PASS
- existing distribution verifier: PASS
- signed-bundle offline install path: PASS in mocked Docker mode
- altered manifest rejection: PASS
- altered bundle rejection: PASS
- install does not start by default: PASS
- destructive uninstall requires exact confirmation: PASS

## Rootless And Rootful

The generated recipient Compose preserves the P2 rootless/rootful design:
non-root services, private secret files, named ledger volume, and one-shot volume
initialization. Full rootless validation must still be run on each target daemon.

## External Infrastructure Still Required

- production HTTPS endpoint
- PostgreSQL-backed Enrollment Service
- hardened Nginx download deployment
- Minisign or Cosign signing key management
- trusted signing public-key distribution
- independent recipient install/update/rollback test

## Final Decision

CONNEXIN SIGNED BUNDLE DISTRIBUTION LOCAL FOUNDATION PASS
