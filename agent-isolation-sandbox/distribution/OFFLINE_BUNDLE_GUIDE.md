# Offline Bundle Guide

Offline installation uses a trusted signed release directory:

```bash
connexin install --bundle-dir /trusted/connexin-release
```

The same signature, checksum, service allowlist, size, architecture, edition,
and channel checks apply. Offline delivery cannot be remotely revoked because no
enrollment service is involved during installation.

Offline mode must not use a skip-verification production flag. Local automated
tests may use an explicitly named insecure local signature mode with disposable
fake artifacts only.
