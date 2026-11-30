# Offline Update And Rollback

Update with a full or delta bundle:

```bash
connexin update --bundle ./connexin-offline-update.tar.zst
```

A delta update must match the installed base version. Wrong-base deltas are
rejected. A full release may be used when the base version is not available.

Rollback is fully offline:

```bash
connexin rollback
```

Rollback restores the previous verified manifest and Compose state, preserves
recipient secrets, and preserves the named ledger volume. Images are never
pruned automatically.
