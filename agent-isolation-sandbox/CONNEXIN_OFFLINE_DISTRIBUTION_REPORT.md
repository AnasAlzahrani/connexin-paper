# Connexin Offline Signed Distribution Report

## Purpose

This report documents the conversion of Connexin distribution to an
offline-first signed Docker bundle system. The supported primary workflow no
longer requires Harbor, GHCR, Docker Hub, any OCI registry, a public enrollment
service, a domain, or an internet-facing control plane.

## Files Created Or Modified

- `distribution/connexin`
- `distribution/connexin-admin`
- `distribution/maintainer/build_signed_bundles.py`
- `distribution/bootstrap/build_bootstrap.py`
- `distribution/bootstrap/install.sh`
- `distribution/verifier/distribution_validation.py`
- `distribution/README.md`
- `distribution/SECURITY.md`
- `distribution/OFFLINE_DISTRIBUTION_ARCHITECTURE.md`
- `distribution/OFFLINE_RELEASE_PROCESS.md`
- `distribution/OFFLINE_RECIPIENT_GUIDE.md`
- `distribution/OFFLINE_UPDATE_ROLLBACK.md`
- `distribution/OFFLINE_SCP_SFTP_GUIDE.md`
- `distribution/OFFLINE_SIGNING_KEY_GUIDE.md`
- `distribution/OFFLINE_SECURITY_LIMITATIONS.md`
- `CONNEXIN_OFFLINE_DISTRIBUTION_REPORT.md`

Existing baseline runtime files, baseline Compose, policies, baseline verifiers,
P1/P2 portable archives, secrets, logs, and volumes were preserved.

## Full Bundle Layout

Example:

```text
connexin-offline-0.3.1-offline-test-beta-runtime-linux-amd64.tar.zst
  manifest.json
  manifest.json.sha256
  manifest.json.minisig
  external-edge-<version>-<arch>.tar.zst
  gateway-<version>-<arch>.tar.zst
  message-bus-<version>-<arch>.tar.zst
  worker-<version>-<arch>.tar.zst
  reviewer-<version>-<arch>.tar.zst
  recipient-compose.template.yml
  connexin-cli-<version>.pyz
  connexin-cli-<version>.pyz.sha256
  connexin-release-signing.pub
  connexin-release-signing.pub.fingerprint
  SBOM.txt
  RECIPIENT_README.md
  release-metadata.json
```

The bundle contains five separate runtime image artifacts. It does not contain
Dockerfiles, runtime Python source, requirements files, Git metadata, `.env`
files, existing secrets, signing private keys, logs, Docker volumes, ledger data,
caches, recipient credentials, maintainer credentials, or target-specific host
values.

## Delta Bundle Layout

A delta bundle uses the same signed manifest structure but has:

- `bundle_kind: delta`
- `base_version`
- `version` as the target version
- changed service artifacts only
- complete `target_images` map for all five services

The recipient CLI rejects a delta when the installed base version does not
match.

## Maintainer Build And Sign Flow

Production flow:

```bash
python3 distribution/bootstrap/build_bootstrap.py --version <version> --sign --minisign-secret-key /private/signing.key
python3 distribution/maintainer/build_signed_bundles.py \
  --version <version> \
  --channel beta \
  --edition runtime \
  --architecture linux-amd64 \
  --sign \
  --minisign-secret-key /private/signing.key \
  --public-key-file /trusted/signing.pub
```

Local dry-run used in this task:

```bash
python3 distribution/bootstrap/build_bootstrap.py --version 0.3.1-offline-test
python3 distribution/maintainer/build_signed_bundles.py --version 0.3.1-offline-test --channel beta --edition runtime --architecture linux-amd64 --dry-run --no-sign
```

Dry-run unsigned bundles are not production releases.

## Recipient Bootstrap And Install Flow

Recipient verifies the CLI artifact, installs it locally, then runs:

```bash
connexin inspect-bundle --bundle /path/to/connexin-offline-release.tar.zst
connexin install --bundle /path/to/connexin-offline-release.tar.zst
```

`connexin install` without a bundle fails with an offline-mode message.
Installation does not start containers unless `--start` is supplied.

## Update And Rollback Flow

Offline update:

```bash
connexin update --bundle /path/to/connexin-offline-update.tar.zst
```

Rollback:

```bash
connexin rollback
```

Rollback restores the previous verified manifest and Compose state, preserves
application secrets, and preserves the named ledger volume.

## SCP/SFTP Delivery Flow

Use SCP, SFTP, rsync over SSH, or encrypted removable media. Do not disable SSH
host-key checking and do not automate SSH password handling. Verify release
signature again after transfer.

## Signing Trust Model

Minisign is the primary offline signing mechanism. The production private key
must remain outside release bundles. The trusted public-key fingerprint must be
delivered through a separate trusted channel.

Checksums downloaded from the same compromised location are not an independent
trust root. SCP host-key verification does not replace release signing.

Minisign is not installed in this environment, so no production-signed release
was claimed.

## Rootless And Rootful Evidence

Disposable compatibility verifier result on the current Docker daemon:

- Docker mode: rootful or not reported as rootless
- UID `10001` secret read: PASS
- named ledger volume write/persistence: PASS

Rootless live validation was not claimed because this daemon is not reported as
Rootless.

## Validation Evidence

- baseline before: `python3 verifier/run_all.py` overall PASS
- `python3 -m compileall distribution`: PASS
- `python3 distribution/verifier/distribution_validation.py`: PASS
- `CONNEXIN_A2A_HOST_PORT=19999 python3 distribution/bootstrap/artifacts/connexin-cli-0.3.1-offline-test.pyz doctor`: PASS
- `CONNEXIN_INSECURE_LOCAL_TEST_SIGNATURE=1 distribution/connexin inspect-bundle --bundle distribution/releases/connexin-offline-0.3.1-offline-test-beta-runtime-linux-amd64.tar.zst`: PASS
- offline install without bundle rejected: PASS
- offline update without bundle rejected: PASS
- full signed-bundle directory install in mocked Docker mode: PASS
- outer bundle inspect/install in mocked Docker mode: PASS
- altered manifest rejected: PASS
- altered service bundle rejected: PASS
- bootstrap artifact builds and runs: PASS
- target-specific value scan: PASS
- rootless/rootful disposable compatibility verifier: PASS on current daemon
- baseline after: `python3 verifier/run_all.py` overall PASS

Generated local dry-run artifacts:

- `distribution/releases/connexin-offline-0.3.1-offline-test-beta-runtime-linux-amd64.tar.zst`
- `distribution/releases/connexin-offline-0.3.1-offline-test-beta-runtime-linux-amd64.tar.zst.sha256`
- `distribution/bootstrap/artifacts/connexin-cli-0.3.1-offline-test.pyz`
- `distribution/bootstrap/artifacts/connexin-cli-0.3.1-offline-test.pyz.sha256`

Preserved prior portable archive checksums:

- P1: `2961220b3e5d7df69dd2cf93f338660e0ad03eba5e1ff9dc9ce0eb9d164be86c`
- P2: `26344cf02e6430c8236bf4a81b2362a68d6624afffd7028b61f988e963246649`

## Security Limitations

- offline delivery cannot be remotely revoked
- releases can be copied by recipients
- Docker images can be inspected or extracted
- production signing requires operator-managed Minisign or Cosign keys
- production release signing was not performed because Minisign is not installed
- Rootless live validation must be run on an actual Rootless target
- enrollment/control-plane scaffolding remains experimental and inactive

## Final Decision

CONNEXIN OFFLINE SIGNED DISTRIBUTION LOCAL FOUNDATION PASS
