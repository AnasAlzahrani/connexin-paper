# Connexin Distribution

This directory defines the generic Connexin runtime distribution system.

The supported primary workflow is now offline signed Docker bundles transferred
through a trusted private file-transfer channel such as SCP, SFTP, rsync over
SSH, or encrypted removable media. No public registry, public enrollment
service, public domain, or internet-facing control plane is required for the
supported primary workflow.

## Runtime Services

- `external-edge`
- `gateway`
- `message-bus`
- `worker`
- `reviewer`

The generated recipient deployment keeps `gateway`, `message-bus`, `worker`,
and `reviewer` private. Only `external-edge` is published, loopback-bound by
default.

## Recipient Commands

```bash
distribution/connexin help
distribution/connexin install
distribution/connexin install --start
distribution/connexin start
distribution/connexin stop
distribution/connexin status
distribution/connexin verify
distribution/connexin update
distribution/connexin rollback
distribution/connexin version
distribution/connexin doctor
distribution/connexin trust-key --file ./connexin-release.pub
distribution/connexin trust-status
distribution/connexin uninstall
distribution/connexin inspect-bundle --bundle ./connexin-offline-release.tar.zst
```

`install --bundle FILE` or `install --bundle-dir DIRECTORY` prepares
configuration, secrets, a resolved manifest, and a local Compose file. It does
not start the deployment unless `--start` is supplied.

`install` without a bundle fails in production offline mode.

Production bundle verification requires a trusted signing key. Normal recipients
enroll it once with `trust-key`; `inspect-bundle`, `install`, and `update` then
reuse the persisted key automatically. The
`CONNEXIN_TRUSTED_SIGNING_PUBLIC_KEY` environment variable remains available as
an explicit compatibility override.

## Configuration

The CLI uses XDG-compatible paths:

- config: `${XDG_CONFIG_HOME:-$HOME/.config}/connexin`
- data: `${XDG_DATA_HOME:-$HOME/.local/share}/connexin`
- cache: `${XDG_CACHE_HOME:-$HOME/.cache}/connexin`

Required deployment values are configurable:

- `CONNEXIN_REGISTRY`
- `CONNEXIN_IMAGE_NAMESPACE`
- `CONNEXIN_RELEASE_CHANNEL`
- `CONNEXIN_RELEASE_VERSION`
- `CONNEXIN_NODE_ID`
- `CONNEXIN_PUBLIC_A2A_URL`
- `CONNEXIN_A2A_HOST_PORT`

## Local Test Mode

For offline validation only, the CLI supports an explicitly named insecure local
manifest path:

```bash
CONNEXIN_INSECURE_SKIP_PULL=1 distribution/connexin install --manifest ./manifest.json
```

This mode is not the default and must not be used as the production release
mechanism.

The enrollment service and control-plane templates are retained only as
experimental inactive scaffolding. They are excluded from offline recipient
artifacts and are not used by normal recipient CLI execution.
