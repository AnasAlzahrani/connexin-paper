# Bootstrap Trust

The recipient CLI is distributed as a small standalone artifact.

The bootstrap installer must not be used through `curl | sh`. The operator
downloads the CLI artifact, checksum, and signature as separate files, verifies
them, and installs the CLI to:

```text
${XDG_BIN_HOME:-$HOME/.local/bin}/connexin
```

Checksums detect accidental corruption. A checksum downloaded from the same
compromised server is not an independent trust root. Production trust requires a
trusted signing public key or identity delivered through a separate trusted
channel.

The production signing private key is never packaged and is never generated
automatically by Connexin tooling.
