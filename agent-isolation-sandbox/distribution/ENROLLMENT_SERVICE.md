# Enrollment Service

The enrollment service is the authorization control plane for online recipient
installation and updates.

## Public Endpoints

- `GET /health`
- `POST /redeem`
- `GET /device/status`
- `GET /releases/manifest`
- `POST /devices/refresh`

## Local Admin Endpoints

- `POST /admin/invitations`
- `GET /admin/invitations`
- `GET /admin/devices`
- `POST /admin/devices/{device_id}/revoke`
- `GET /admin/audit`

## Production Requirements

- HTTPS required
- PostgreSQL required
- invitation redemption uses POST only
- invitation codes are high entropy and single-use by default
- only invitation hashes are stored
- Argon2id is used when the dependency is available
- device credentials are opaque bearer credentials
- credential hashes are stored server-side
- admin endpoints should be loopback or Unix-socket only by default

Revocation prevents future manifest access, artifact authorization, and
credential refresh. It cannot remotely delete already downloaded containers or
erase recipient-controlled copies.
