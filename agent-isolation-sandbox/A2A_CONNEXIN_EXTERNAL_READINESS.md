# Connexin External A2A Readiness

## Purpose

Phase 3B-B makes the official Connexin A2A edge reachable through the existing Connexin Tailscale node while preserving the verified baseline workflow.

This does not expose the old Gateway `/a2a` compatibility endpoint as the external A2A endpoint. The external path is:

```text
external A2A peer
  -> Tailscale HTTPS Serve
  -> 127.0.0.1:19090
  -> official Connexin A2A edge
  -> existing Gateway /a2a compatibility target
  -> message_bus
  -> worker
  -> reviewer
  -> Gateway
  -> official Connexin A2A edge
  -> external A2A response
```

## Non-Secret URLs And Ports

- Public Agent Card URL: `https://connexin.tail0a1917.ts.net/.well-known/agent-card.json`
- Public A2A URL: `https://connexin.tail0a1917.ts.net/a2a`
- Local edge listener: `127.0.0.1:19090`
- Internal edge container port: `8080`
- Baseline Gateway compatibility target remains local to the host path on port `18080`

## Phase 3B-B Result

Phase 3B-B is not externally ready yet.

Read-only preflight found:

- Baseline verifier before changes: `overall PASS`
- Tailscale installed: `1.98.9`
- Connexin Tailscale IPv4: `100.77.94.95`
- Connexin MagicDNS name: `connexin.tail0a1917.ts.net`
- Existing Tailscale Serve config before activation: empty
- Host port `443`: no listener detected before activation
- Official external edge local listener after update: `127.0.0.1:19090`
- Official external edge Agent Card now advertises: `https://connexin.tail0a1917.ts.net/a2a`

Blocking result:

```text
Tailscale Serve is not enabled on the tailnet.
```

The activation command returned an operator approval URL. This workspace did not open the URL, change tailnet settings, run Funnel, reset Serve, or contact any external device.

Because HTTPS Serve is unavailable, Connexin must not be declared externally ready for A2A.

## Authentication Boundary

- External `/a2a` requires Bearer authentication.
- Credentials are mounted as read-only Docker secret files.
- Token values must not appear in Agent Cards, Compose output, logs, command arguments, reports, or process listings.
- Missing and wrong tokens return `401`.
- A valid identity without skill permission returns `403`.

## Isolation Boundary

- The external edge is not attached to `gateway_net`, `alpha_net`, or `beta_net`.
- The external edge does not resolve or connect to `message_bus`, `worker`, or `reviewer` by Docker service name.
- The external edge forwards only to the existing Gateway A2A compatibility endpoint.
- Gateway host port `18080` was found bound on `0.0.0.0`.
- Temporary bypass-block firewall rules were tested, then removed after the Serve blocker stopped the readiness attempt.
- Before declaring readiness later, Gateway `18080` must be blocked from public and Tailscale ingress while preserving localhost baseline verifier access and official-edge access.

## Startup

```bash
./connexin-external start
```

This starts only `docker-compose.a2a-external-edge.yml` and configures Tailscale Serve for:

```bash
tailscale serve --bg --https=443 http://127.0.0.1:19090
```

Current blocker:

```text
Tailscale Serve must be enabled on the tailnet before this command can succeed.
```

## Validation

```bash
./connexin-external validate
```

Expected result:

```text
PASS: Connexin external A2A readiness validation completed
```

Current validation status:

- Baseline `python3 verifier/run_all.py`: PASS after rollback of temporary firewall rules.
- Local loopback Agent Card: PASS.
- Agent Card advertised URL: PASS, HTTPS MagicDNS URL.
- Existing local SDK conformance send: blocked until HTTPS Serve is available, because the SDK follows the advertised HTTPS interface URL.

## Rollback

Stop the external edge and remove only its Tailscale Serve listener:

```bash
./connexin-external stop
```

If manual Serve rollback is needed:

```bash
tailscale serve clear connexin
```

Do not run `tailscale serve reset` unless a separate operator explicitly approves resetting all Serve configuration.

Temporary firewall rollback commands used during this attempt:

```bash
iptables -D DOCKER-USER -s 172.30.90.10/32 -d 172.21.0.3/32 -p tcp --dport 8080 -m comment --comment connexin-a2a-edge-allow-gateway -j ACCEPT
iptables -D DOCKER-USER -d 172.21.0.3/32 -p tcp --dport 8080 -m comment --comment connexin-a2a-block-gateway-bypass -j DROP
```

## Remaining Limitations

- Real cross-device readiness still requires doctor-approved Tailscale ACLs.
- Endoglin Agent Card URL, A2A port, protocol version, and authentication scheme are still external dependencies.
- The official edge is protocol-ready only for `ticket_triage`.
- Streaming, push notifications, task cancellation, task listing, and multi-turn flows are not implemented.
- This is not a public internet exposure and does not use Tailscale Funnel.

## Final Decision

CONNEXIN NOT EXTERNALLY READY

Reason: Tailscale HTTPS Serve is not enabled on the tailnet, so the official external A2A edge cannot be reached through the required HTTPS MagicDNS endpoint yet.
