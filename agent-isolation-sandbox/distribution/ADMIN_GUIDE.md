# Connexin Admin Guide

The admin CLI is:

```bash
distribution/connexin-admin
```

Commands:

- `connexin-admin invite`
- `connexin-admin invitations`
- `connexin-admin devices`
- `connexin-admin revoke`
- `connexin-admin audit`
- `connexin-admin health`
- `connexin-admin releases`

Admin credentials are read from a private file, not from command arguments.
Invitation secrets are displayed exactly once or written to a private output file
with mode `0600`.

Example:

```bash
connexin-admin --credential-file ./admin_token invite --edition runtime --channel beta --expires-seconds 86400
```

Do not put invitation codes in URLs, shell history, process arguments, logs, or
reports.
