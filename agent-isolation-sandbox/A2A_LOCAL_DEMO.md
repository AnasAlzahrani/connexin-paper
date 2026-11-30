# Local A2A Simulation CLI

## Purpose

`./a2a-local` is an honest terminal wrapper for the local two-device A2A simulation defined by `docker-compose.a2a-local-simulation.yml`.

It controls only the local simulation stack. It does not control the baseline Connexin stack, the Connexin external edge, Tailscale, or any external device.

## What It Demonstrates

The demo uses:

- `worker_device`: minimal A2A-compatible test endpoint
- `reviewer_device`: minimal A2A-compatible test endpoint
- `transport_router`: stateless transport, not an agent

These are not the real Connexin Worker and Reviewer. They are not autonomous AI agents. This is not a Tailscale or cross-device test, and it does not claim official A2A 1.0 compliance.

## Commands

```bash
./a2a-local help
./a2a-local start
./a2a-local status
./a2a-local topology
./a2a-local cards
./a2a-local demo
./a2a-local validate
./a2a-local stop
```

`demo` and `validate` do not automatically start the stack. If the simulation is stopped, run:

```bash
./a2a-local start
```

## Live Topology Checked By The CLI

```text
worker_device
  expected network: worker_local_net
  expected IP:      10.241.1.10
  expected port:    19081

reviewer_device
  expected network: reviewer_local_net
  expected IP:      10.241.2.10
  expected port:    19082

transport_router
  expected worker-side IP:   10.241.1.254
  expected reviewer-side IP: 10.241.2.254
  expected port:             18080
```

The CLI inspects running containers before reporting topology. It does not print expected values as if they were live evidence.

## Agent Card Inspection

Use:

```bash
./a2a-local cards
```

This fetches the live Agent Card from each test endpoint inside its own container:

```text
worker_device   -> http://127.0.0.1:19081/.well-known/agent-card.json
reviewer_device -> http://127.0.0.1:19082/.well-known/agent-card.json
```

The command does not use host-published ports and does not route the card request through `transport_router`. It prints sanitized formatted JSON, endpoint IPs, internal A2A ports, agent names, skills, protocol/version fields, and security scheme metadata. It does not print Bearer tokens, Docker environment values, or secret-file contents.

## Demo Flow

```text
operator
  -> ./a2a-local demo
  -> live topology check
  -> choose direction
  -> direct path isolation check
  -> Agent Card through transport_router
  -> local operator approval
  -> one routed A2A request through transport_router
  -> sanitized response display
```

The demo sends no fake events and uses no simulated processing delays. It displays only actual checks, request results, response identifiers, and measured timings.

## Security Notes

- The wrapper uses Python subprocess argument arrays with `shell=False`.
- It does not use `eval`, `os.system`, or shell command strings.
- It never reads, prints, or accepts Bearer tokens from the user.
- The private `.env.a2a.local` file must remain mode `600`.
- Ticket messages are passed through stdin where possible.
- The wrapper does not persist user messages or response payloads.

## What This Is Not

This is not the baseline Connexin workflow. It is not Endoglin. It is not cross-device Tailscale communication. It is a local simulation proving that two separate containers on separate Docker networks can exchange A2A-style requests only through a stateless router.
