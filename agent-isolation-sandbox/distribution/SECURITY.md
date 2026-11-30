# Connexin Distribution Security

## Authorization Model

Offline release signing controls whether a recipient should trust a transferred
Connexin runtime edition. Transport mechanisms such as SCP/SFTP protect delivery
when host keys are verified, but they do not replace release signing.

The initial edition is `runtime`. Future `admin` editions must use separate
release manifests and image sets. Cosmetic CLI flags are not a security boundary.

## Code Confidentiality

Docker images can be inspected or extracted by recipients. They are useful for
controlled runtime delivery, update, and rollback, but they do not provide strong
source confidentiality. Strong code confidentiality requires a hosted service or
API model.

## Secrets

The recipient CLI generates deployment-local secrets and writes private files
under the user configuration directory. It does not print token values, registry
passwords, Authorization headers, or full environment contents.

The generated Compose file mounts credentials as secret files. Runtime services
read secrets from `/run/secrets` and do not receive the gateway token directly as
a normal service environment variable.

## Runtime Hardening

Generated deployments preserve:

- non-root runtime users
- `cap_drop: [ALL]`
- `security_opt: [no-new-privileges:true]`
- `read_only: true`
- `/tmp` tmpfs
- CPU, memory, and PID limits
- no Docker socket mount
- no host networking
- no privileged mode
- persistent named ledger volume

The one-shot ledger volume initializer runs as root only to prepare permissions
on a named Docker volume, has no network, has no secrets, and exits before
`message_bus` starts.

## Signing

No fake production cryptographic signing is implemented. Minisign is the primary
offline signing mechanism. If Minisign/Cosign verification is configured as
required, verification must fail closed when the tool or configured public key is
unavailable.

Recipients persistently enroll the trusted Minisign public key with
`connexin trust-key --file PUBLIC_KEY_FILE`. The CLI stores it under
`${XDG_CONFIG_HOME:-$HOME/.config}/connexin/trust/minisign.pub`, rejects
symlink or world-writable key sources, refuses silent replacement with a
different key, and reports only a SHA-256 public-key fingerprint. The
`CONNEXIN_TRUSTED_SIGNING_PUBLIC_KEY` environment variable remains a documented
compatibility override.

Local unsigned dry-run bundles are test-only and require explicit insecure test
mode.

## Rootless and Rootful Docker

The generated deployment avoids host UID assumptions. It uses Docker named
volumes for persistent ledger data and private Compose secret files that are
validated for non-root container access in the portable P2 compatibility checks.
