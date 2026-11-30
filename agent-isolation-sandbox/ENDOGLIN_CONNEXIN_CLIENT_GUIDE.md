# Endoglin Connexin Client Guide

## 1. Purpose

`scripts/connexin_client.py` is a small Endoglin-side CLI wrapper for Connexin's existing authenticated A2A endpoint.

It lets Endoglin call Connexin without writing long `curl` commands.

This is not a new Connexin runtime feature. It does not modify Connexin services, Docker Compose, Docker networks, Message Bus behavior, or policies.

## 2. Improvement Over Curl

Compared to manual `curl`, the client:

- discovers Connexin health and Agent Card with `check`
- sends a `ticket_triage` A2A request with `triage`
- reads configuration from environment variables
- avoids printing token values
- prints a concise result summary
- returns non-zero exit codes on failure

## 3. Copy to Endoglin

Copy this file to Endoglin:

```text
scripts/connexin_client.py
```

Example:

```sh
scp scripts/connexin_client.py endoglin:/path/to/connexin_client.py
```

No third-party Python dependencies are required.

## 4. Configure Connexin URL

Default:

```text
CONNEXIN_BASE_URL=http://100.77.94.95:18080
```

Override when needed:

```sh
export CONNEXIN_BASE_URL=http://<connexin-host>:18080
```

## 5. Set Token Safely

Use a shell prompt that does not echo the token:

```sh
read -s CONNEXIN_GATEWAY_TOKEN
export CONNEXIN_GATEWAY_TOKEN
```

Do not paste real tokens into commands, docs, screenshots, or logs.

## 6. Check Connexin

```sh
python3 connexin_client.py check
```

Expected successful output:

```text
base_url: http://100.77.94.95:18080
health: PASS
agent_card: PASS
agent_name: Connexin
skills: ticket_triage
```

## 7. Run Ticket Triage

```sh
python3 connexin_client.py triage \
  --title "Login locked" \
  --description "User cannot log in after password reset" \
  --category "account_access"
```

Expected successful output:

```text
status: completed
trace_id: ...
task_id: ...
review_status: approved
priority: high
recommended_action: ...
message_bus_path:
  - gateway->message_bus->worker
  - worker->message_bus->reviewer
  - reviewer->message_bus->gateway
```

## 8. Meeting Demo Command

For a live meeting, run one command that checks Connexin discovery and sends a sample ticket:

```sh
python3 connexin_client.py demo
```

Expected output includes:

```text
health: PASS
agent_card: PASS
agent_name: Connexin
skills: ticket_triage
status: completed
trace_id: ...
task_id: ...
review_status: approved
priority: high
recommended_action: ...
message_bus_path:
  - gateway->message_bus->worker
  - worker->message_bus->reviewer
  - reviewer->message_bus->gateway
```

## 9. Full JSON Output

```sh
python3 connexin_client.py triage \
  --title "Login locked" \
  --description "User cannot log in after password reset" \
  --category "account_access" \
  --json
```

The JSON output still does not include or print the token.

## 10. Troubleshooting

`CONNEXIN_GATEWAY_TOKEN is required for triage`

- Set and export the token before running `triage`.

`authentication failed: missing or invalid token.`

- Confirm the token was exchanged securely and matches Connexin's `CONNEXIN_GATEWAY_TOKEN`.

`timeout: check Tailscale/firewall/port.`

- Confirm the Tailscale route, firewall rules, and port `18080`.

`connection refused: check Connexin gateway/container.`

- Confirm the Connexin gateway container is running and reachable.

`health: FAIL` or `agent_card: FAIL`

- Confirm `CONNEXIN_BASE_URL` points to the Connexin gateway.

## 11. Security Boundaries

This client calls only Connexin's public gateway A2A endpoint.

It does not expose:

- `message_bus`
- `worker`
- `reviewer`
- container filesystems
- ledger files
- secrets
- gateway credentials
- arbitrary Message Bus publish
- direct `worker -> reviewer` communication

Connexin still routes the request internally through:

```text
gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway
```

## 12. Statement

This is an Endoglin-side client wrapper over Connexin's existing A2A endpoint. It is not a new Connexin runtime feature.
