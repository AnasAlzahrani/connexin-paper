# Offline Security Limitations

Offline signed bundle distribution provides integrity, authenticity, and
repeatable deployment preparation. It does not prevent redistribution after a
recipient obtains a release.

Important limitations:

- offline delivery cannot be remotely revoked
- copied bundles can be copied again
- Docker images can be inspected or extracted
- SCP host-key verification is not a replacement for release signing
- checksum files from the same compromised location are not a trust root
- Rootless compatibility must be validated on each actual Rootless target
- production signing requires an operator-managed Minisign or Cosign key

The enrollment service and control-plane templates in this repository are
experimental/inactive for the supported offline workflow and are excluded from
recipient offline release artifacts.
