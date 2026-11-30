# Offline SCP/SFTP Guide

Transfer methods may include SCP, SFTP, rsync over SSH, or encrypted removable
media.

Do not automate SSH password handling. Do not disable host-key checking. Do not
auto-accept unknown SSH host fingerprints.

Example command template:

```bash
scp connexin-offline-<version>-<channel>-<edition>-<arch>.tar.zst <user>@<host>:<path>/
```

Recommended checklist:

- verify SSH host fingerprint through a separate trusted channel
- transfer the release archive and checksum/signature files
- verify the release signature again after transfer
- record non-secret delivery receipt if desired

SCP host-key verification protects transport authenticity. It does not replace
release signing.
