# Connexin Distribution System Report

## Purpose

This report documents the local foundation for a secure, generic Connexin
distribution and update system. It replaces manual release archives as the
future delivery model while preserving the existing verified baseline and the
portable P1/P2 archive artifacts.

## Scope

Implemented:

- top-level `distribution/` directory
- unified recipient CLI: `distribution/connexin`
- private registry release manifest model
- immutable digest-pinned runtime image references
- install, start, stop, status, verify, update, rollback, version, doctor, and
  uninstall commands
- XDG-compatible recipient layout
- deployment-local generated secrets
- generated recipient Compose file with no source build contexts
- maintainer-side release manifest tooling
- private GitHub/GHCR CI workflow template
- offline distribution verifier with mocked Docker/registry behavior
- distribution security and recipient documentation

Not implemented in this phase:

- real private registry publishing
- registry login
- external recipient deployment
- public exposure
- cross-device readiness
- fake signing

## Recipient Layout

- config: `${XDG_CONFIG_HOME:-$HOME/.config}/connexin`
- data/state: `${XDG_DATA_HOME:-$HOME/.local/share}/connexin`
- cache: `${XDG_CACHE_HOME:-$HOME/.cache}/connexin`

The recipient Compose file is generated under the data directory and references
only digest-pinned images from the verified release manifest.

## Runtime Services

The distribution manifest requires exactly these runtime images:

- `external-edge`
- `gateway`
- `message-bus`
- `worker`
- `reviewer`

The generated deployment preserves the proven internal workflow:

```text
external_edge -> gateway -> message_bus -> worker -> reviewer -> gateway -> external_edge
```

## Security Controls

Generated deployments preserve:

- `external_edge` as the only publishable boundary
- private `gateway`, `message_bus`, `worker`, and `reviewer`
- separate Docker networks
- non-root runtime users
- `cap_drop: [ALL]`
- `no-new-privileges:true`
- `read_only:true`
- `/tmp` tmpfs
- CPU, memory, and PID limits
- no Docker socket
- no host networking
- no privileged mode
- persistent named ledger volume
- local generated secrets

Secrets are generated into private recipient configuration paths and mounted as
secret files. Token values are not written to Compose environment values, image
layers, manifests, logs, or reports.

## Update And Rollback

`connexin update` downloads and validates a new manifest, pulls all image refs
before switching state, saves the previous verified manifest, writes the new
Compose state, and runs verification. If verification fails, it restores the
previous active manifest and Compose file automatically.

`connexin rollback` restores the previous immutable manifest and digest-pinned
image set while preserving secrets and persistent ledger data.

Normal `stop` does not delete volumes. Destructive uninstall requires an explicit
confirmation.

## Registry And Authorization Model

Private registry authorization controls who can pull a runtime edition. It does
not grant Git repository access.

Docker images can still be inspected or extracted by recipients. Strong code
confidentiality requires a hosted service/API model.

The manifest schema supports editions:

- `runtime`
- `admin`

Feature control must use separate manifests and image sets, not cosmetic CLI
flags.

## Validation Summary

Baseline verifier before distribution work:

- `python3 verifier/run_all.py`: PASS
- connectivity: PASS
- isolation: PASS
- metrics_report: PASS
- overall: PASS

Distribution validation:

- `python3 -m compileall distribution`: PASS
- `python3 distribution/verifier/distribution_validation.py`: PASS
- `python3 distribution/maintainer/build_release.py --registry registry.example.invalid --namespace connexin --version 0.2.0-test --channel beta --edition runtime --dry-run --allow-dirty`: PASS
- target-specific value scan across distribution files: PASS
- preserved P1 checksum: `2961220b3e5d7df69dd2cf93f338660e0ad03eba5e1ff9dc9ce0eb9d164be86c`
- preserved P2 checksum: `26344cf02e6430c8236bf4a81b2362a68d6624afffd7028b61f988e963246649`
- baseline verifier after distribution work: PASS / overall PASS

The distribution verifier confirms:

- CLI input validation
- install does not start by default
- generated recipient Compose has no source build contexts
- no mutable `latest` tags
- digest-pinned image refs
- private secret file modes
- secret values absent from generated config/state
- start/stop wrapper behavior
- update behavior
- failed-update automatic rollback
- explicit rollback
- stop preserves volumes
- destructive uninstall requires exact confirmation

## Rootless And Rootful Compatibility

The distribution design inherits the P2 portable rootless/rootful fixes:

- no host UID or subordinate UID assumptions
- private file-backed secret compatibility validated for UID `10001`
- persistent ledger uses a Docker named volume by default
- a one-shot volume initializer prepares ledger permissions before
  `message_bus` starts
- normal services remain non-root

Rootless limitations such as unsupported I/O throttling must be reported by
preflight or verifier tooling rather than claimed as enforced.

Disposable compatibility validation on the current Docker daemon:

- Docker mode reported: rootful or not reported as rootless
- UID `10001` could read private file-backed Compose secrets: PASS
- UID `10001` could write the initialized named ledger volume: PASS
- normal Compose down preserved named-volume data: PASS
- disposable compatibility project cleanup: PASS

Rootless validation command for a target host:

```bash
python3 portable_release/verifier/rootless_compatibility_verifier.py
python3 distribution/verifier/distribution_validation.py
```

The second command is offline/mocked and validates the distribution control
plane. The first command performs disposable Docker checks against the target
daemon.

## Archive Preservation

The existing audit artifacts remain preserved:

- `portable_release/releases/connexin-portable-0.1.0-p1.tar.gz`
- `portable_release/releases/connexin-portable-0.1.1-p2.tar.gz`

This distribution phase did not overwrite or reuse those archives.

## Remaining External Setup Requirements

Before this can be called a live distribution system, a maintainer must:

1. Configure a private OCI registry.
2. Build and push versioned runtime images.
3. Generate a real release manifest with immutable digests.
4. Configure registry read-only recipient access.
5. Configure signing/verification if required.
6. Run an independent recipient install/update/rollback test.

## Files Created Or Modified

Created or modified for this phase:

- `distribution/connexin`
- `distribution/README.md`
- `distribution/SECURITY.md`
- `distribution/RELEASE_PROCESS.md`
- `distribution/RECIPIENT_GUIDE.md`
- `distribution/manifest.schema.json`
- `distribution/maintainer/build_release.py`
- `distribution/verifier/distribution_validation.py`
- `distribution/ci/private-ghcr-release.yml`
- `distribution/releases/connexin-release-0.2.0-test-beta-runtime.json`
- `distribution/releases/connexin-release-0.2.0-test-beta-runtime.json.sha256`
- `distribution/releases/connexin-sbom-0.2.0-test.txt`
- `CONNEXIN_DISTRIBUTION_SYSTEM_REPORT.md`

No baseline Compose file, baseline runtime source, baseline policy, baseline
verifier, existing `.env` file, secret file, log, Docker volume, or portable
P1/P2 archive was modified.

## Decision

CONNEXIN DISTRIBUTION SYSTEM LOCAL FOUNDATION PASS
