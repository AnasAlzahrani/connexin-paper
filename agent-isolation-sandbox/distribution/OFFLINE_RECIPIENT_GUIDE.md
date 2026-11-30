# Offline Recipient Guide

Install the CLI from a transferred local artifact after verifying its checksum
and signature.

Enroll the trusted Minisign public key once before inspecting or installing
production bundles:

```bash
connexin trust-key --file ./connexin-release.pub
connexin trust-status
```

Compare the displayed SHA-256 public-key fingerprint through an independent
trusted channel. The key is stored under the recipient XDG configuration
directory and is reused automatically by `inspect-bundle`, `install`, and
`update`.

Then run:

```bash
connexin doctor
connexin inspect-bundle --bundle ./connexin-offline-<version>.tar.zst
connexin install --bundle ./connexin-offline-<version>.tar.zst
connexin start
connexin verify
```

`connexin install` without `--bundle` or `--bundle-dir` fails in offline mode.
The CLI does not contact a registry or enrollment service during supported
offline installation.

`CONNEXIN_TRUSTED_SIGNING_PUBLIC_KEY` remains available as an explicit
compatibility override for scripted environments, but normal recipients should
use `connexin trust-key --file PUBLIC_KEY_FILE`.
