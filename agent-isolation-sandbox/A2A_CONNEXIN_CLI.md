# Connexin A2A Local CLI

## Purpose

`./connexin-a2a` is a project-local usability wrapper for the existing Phase 2B-A Connexin A2A experiment.

It does not change the A2A protocol, the baseline Connexin services, Docker networks, policies, schemas, or verifiers.

## Commands

```sh
./connexin-a2a help
./connexin-a2a start
./connexin-a2a status
./connexin-a2a card
./connexin-a2a triage
./connexin-a2a demo
./connexin-a2a stop
```

## Security Notes

- The wrapper never reads or parses the Bearer token value.
- The token remains in `.env.a2a.connexin`.
- `.env.a2a.connexin` must remain mode `600`.
- The token is read only inside `external_peer`.
- No host ports are opened.
- No baseline Docker network attachments are added.
- Ticket input is sent to the container over stdin and is not written to files.

## Manual Triage

Run:

```sh
./connexin-a2a triage
```

The CLI asks for:

- ticket title
- ticket description
- ticket category

Expected successful response fields:

- `http_status`
- `status`
- `trace_id`
- `task_id`
- `review_status`
- `priority`
- `recommended_action`
- `message_bus_path`

## Live Demo Mode

Run:

```sh
./connexin-a2a demo
```

The demo is an honest terminal walkthrough for screen sharing. It identifies
`external_peer` as an isolated A2A test peer, not an autonomous AI agent, and
Connexin as the receiving A2A endpoint. It uses the current minimal
A2A-compatible adapter and does not claim full A2A specification compliance,
Tailscale, or cross-device communication.

The demo asks for local operator approval before Agent Card discovery and before
each ticket task. These prompts are labeled as local operator approval, not A2A
authentication. The demo sends only real HTTP requests and does not display fake
internal worker/reviewer events, fake pairing codes, or simulated delays.

The displayed Message Bus path is labeled as the path reported by the Connexin
response. Host-side ledger correlation is shown only if a real read-only ledger
check succeeds.

## Rollback

```sh
./connexin-a2a stop
```
