# Offline Distribution Architecture

Connexin's primary supported distribution model is offline signed Docker
bundles transferred over a trusted private file-transfer channel such as SCP,
SFTP, rsync over SSH, or encrypted removable media.

No Harbor, GHCR, Docker Hub, OCI registry, public enrollment service, public
domain, or internet-facing control plane is required for the supported primary
workflow.

## Release Contents

Each full offline release archive contains:

- signed canonical manifest
- manifest checksum
- manifest signature
- five Docker image artifacts:
  - `external-edge`
  - `gateway`
  - `message-bus`
  - `worker`
  - `reviewer`
- recipient Compose template
- recipient CLI artifact and checksum
- public signing key
- public-key fingerprint file
- SBOM files where generated
- recipient README
- release metadata

It must not contain Dockerfiles, runtime Python source, requirements files, Git
metadata, `.env` files, secrets, logs, Docker volumes, ledger data, caches,
recipient credentials, maintainer credentials, or target-specific host values.

## Recipient Flow

```bash
connexin inspect-bundle --bundle /path/to/connexin-offline-release.tar.zst
connexin install --bundle /path/to/connexin-offline-release.tar.zst
connexin start
```

Installation stays stopped unless `--start` is supplied.
