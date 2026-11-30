# Control Plane Deployment

The future control-plane package includes:

- Enrollment Service
- PostgreSQL
- hardened Nginx HTTPS/download template
- persistent database volume
- read-only artifact mount
- backup and restore script placeholders

The package is not deployed publicly in this task. It does not obtain a domain
or TLS certificate.

The Nginx template is designed for `X-Accel-Redirect` style protected downloads:
the enrollment service authorizes the request, then Nginx serves only a
server-side allowlisted artifact path from an internal location. Directory
listing is disabled and artifact storage is mounted read-only.
