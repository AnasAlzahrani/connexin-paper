# Offline Release Process

Maintainers build a release with:

```bash
python3 distribution/maintainer/build_signed_bundles.py \
  --version <version> \
  --channel beta \
  --edition runtime \
  --architecture linux-amd64 \
  --sign \
  --minisign-secret-key /private/path/to/minisign.key \
  --public-key-file /trusted/path/to/minisign.pub
```

Local dry-run rehearsal may use:

```bash
python3 distribution/maintainer/build_signed_bundles.py \
  --version 0.3.0-test \
  --channel beta \
  --edition runtime \
  --dry-run \
  --no-sign
```

Dry-run unsigned releases are test-only and are not production releases.

The builder exports one image bundle per service. It never packages source build
contexts for recipients.
