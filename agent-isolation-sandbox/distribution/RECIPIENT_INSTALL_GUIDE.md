# Recipient Install Guide

## Online Install

```bash
connexin install
```

The CLI prompts privately for a one-time invitation code, redeems it with the
enrollment service, stores an opaque device credential privately, downloads the
authorized signed bundles, verifies them, loads them into Docker, and prepares
the deployment.

The deployment remains stopped unless:

```bash
connexin install --start
```

## Updates

```bash
connexin update
```

Updates authenticate the device, reject revoked devices, download only changed
service bundles, verify everything before switching state, and roll back
automatically if validation fails.

## Rollback

```bash
connexin rollback
```

Rollback restores the previous verified manifest and Compose state using local
images. It preserves secrets and persistent ledger data.
