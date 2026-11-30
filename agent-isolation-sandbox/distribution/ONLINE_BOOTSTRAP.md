# Connexin Online Bootstrap

Phase E1 adds an online first-install bootstrap for the existing signed
Connexin `0.3.2` stable delivery kit.

Recipient command shape:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://DOWNLOAD_HOST/connexin/install | bash
```

The bootstrap script:

- checks Linux `x86_64` architecture and required tools;
- downloads `release-index.json` and `release-index.json.minisig`;
- verifies the index with Minisign using the pinned Connexin public-key
  fingerprint;
- selects the latest stable `x86_64` runtime release;
- downloads the delivery archive, checksum, signature, and public key;
- verifies SHA-256 and Minisign signatures before extraction;
- extracts into a private temporary directory;
- runs the included `install-connexin` with `--install-release --start`;
- runs `connexin verify`;
- removes temporary files on success or failure.

Prepared publish directory:

```text
distribution/publish/connexin/
```

Safe-to-publish files after production index signing:

```text
install
release-index.json
release-index.json.minisig
connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz
connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz.sha256
connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz.minisig
connexin-release.pub
```

The generated local publish directory intentionally does not include
`release-index.json.minisig` until the operator runs production Minisign
signing.

Production signing checkpoint:

```bash
python3 distribution/maintainer/build_online_bootstrap.py \
  --version 0.3.2 \
  --channel stable \
  --edition runtime \
  --architecture x86_64 \
  --base-url https://DOWNLOAD_HOST/connexin \
  --output-dir distribution/publish/connexin \
  --replace \
  --sign \
  --minisign-secret-key /root/.config/connexin-signing/connexin-release.key
```

Do not publish until the index signature exists and verifies. The private
signing key is never included in the publish directory.

