# Connexin Recipient Guide

This guide describes what a recipient receives from the runtime distribution.

## What You Receive

- the `connexin` CLI
- a private registry release manifest
- access to digest-pinned runtime images if authorized by the registry
- local generated configuration and secrets
- a generated Docker Compose deployment

## What You Do Not Receive

- Git repository access
- development workspace state
- `.env` files from the maintainer
- runtime logs or volumes from another deployment
- Tailscale state
- Docker socket access
- source confidentiality guarantees from Docker images

## Basic Flow

```bash
connexin install
connexin start
connexin verify
connexin status
```

To prepare and start in one step:

```bash
connexin install --start
```

Rollback preserves configuration, secrets, and ledger data:

```bash
connexin rollback
```

Normal stop preserves volumes:

```bash
connexin stop
```

Uninstall does not delete data unless explicitly requested and confirmed.

## Required External Setup

The registry operator must provide read-only registry access and a verified
release manifest. Registry credentials must be managed outside Connexin files.

The public A2A URL and host port must be configured for the target deployment.
Local deployment success does not prove cross-device readiness.
