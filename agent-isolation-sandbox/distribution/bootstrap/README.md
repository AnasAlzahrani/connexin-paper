# Connexin CLI Bootstrap

The bootstrap package installs only the small recipient CLI. It does not install
or start Connexin runtime services.

Do not use `curl | sh`. Download the CLI artifact, checksum, and signature as
separate files, then run:

```bash
sh install.sh --artifact connexin-cli-<version>.pyz --sha256 connexin-cli-<version>.pyz.sha256
```

When signature enforcement is configured, verify the artifact with Minisign or
Cosign before installation. The trusted public-key fingerprint must be delivered
through a separate trusted channel.

The default installation target is:

```text
${XDG_BIN_HOME:-$HOME/.local/bin}/connexin
```

Removing the CLI does not delete deployment data:

```bash
sh install.sh --remove-cli
```
