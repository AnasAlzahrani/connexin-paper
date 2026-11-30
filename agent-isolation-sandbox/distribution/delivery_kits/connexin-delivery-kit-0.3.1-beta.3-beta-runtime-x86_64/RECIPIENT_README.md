# Connexin Offline Delivery Kit 0.3.1-beta.3

This kit contains the signed Connexin recipient CLI, signed runtime bundle,
checksums, public signing key, and local installer.

Before extraction, verify the outer delivery archive SHA-256 and Minisign
signature if this kit was production-signed. The trusted public-key fingerprint
must be confirmed through an independent trusted channel:

```text
01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349
```

Install only the CLI, enroll trust, and inspect the included runtime bundle:

```bash
./install-connexin --expected-key-sha256 01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349
```

Optionally install the included runtime bundle and leave it stopped:

```bash
./install-connexin --expected-key-sha256 01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349 --install-release
```

Start only when explicitly intended:

```bash
./install-connexin --expected-key-sha256 01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349 --install-release --start
```

The default installer path does not load Docker images, create containers,
modify networks, or start Connexin. The runtime bundle included here is:

```text
connexin-offline-0.3.1-beta.3-beta-runtime-x86_64.tar.zst
```
