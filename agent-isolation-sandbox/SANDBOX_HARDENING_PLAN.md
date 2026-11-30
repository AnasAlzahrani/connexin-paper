# Sandbox Hardening Plan

## 1. Purpose

The current sandbox proves Docker network isolation: `worker` and `reviewer` do not share a Docker network, the `gateway` is the only public entrypoint, and allowed communication is mediated by `message_bus`.

This does not prove full container hardening. Docker network isolation does not by itself address container privilege, filesystem exposure, mounted host paths, resource limits, Linux capabilities, seccomp/AppArmor behavior, dependency pinning, or container escape risk.

Step 11 defines a hardening plan only. It does not implement hardening.

## 2. Current Baseline

Current services:

- `gateway`
- `message_bus`
- `worker`
- `reviewer`

Current baseline properties:

- Docker network isolation separates `worker` and `reviewer`.
- Message Bus remains the default communication path.
- Route validation is policy-backed.
- Ledger and advanced metrics are available.
- Verifier result is `overall PASS`.

## 3. Hardening Options

Future hardening candidates:

- non-root users
- drop Linux capabilities
- `no-new-privileges`
- read-only root filesystem where feasible
- explicit writable logs/tmp mounts
- CPU and memory limits
- process limits
- seccomp/AppArmor review
- minimal base images
- dependency/image pinning
- no unnecessary host mounts
- no secrets mounted into agents
- egress restrictions if needed
- hardening verifier tests

## 4. Mandatory vs Optional

Low-risk first controls:

- run services as non-root users
- drop unnecessary Linux capabilities
- enable `no-new-privileges`
- avoid unnecessary host mounts
- ensure agents receive no mounted secrets
- add explicit writable paths only where needed
- add hardening verifier checks

Higher-risk controls requiring more testing:

- read-only root filesystems
- strict CPU and memory limits
- process limits
- custom seccomp profiles
- AppArmor profile changes
- egress restrictions
- image digest pinning
- base image changes

Higher-risk controls may affect service startup, dependency behavior, logging, or local development ergonomics, so they should be introduced incrementally.

## 5. What Must Not Change

Hardening must not change these baseline decisions:

- Message Bus remains the default communication path.
- Direct communication is not introduced.
- Docker network changes require separate approval.
- No new services are added.
- The architecture is not declared final.

## 6. Future Acceptance Criteria

A future hardening implementation is accepted only if:

- services still start
- registry validation PASS
- policy validation PASS
- metrics validation PASS
- `verifier/run_all.py` overall PASS
- `docker compose config` valid
- hardening verifier passes if added

## 7. Decision

Step 11 does not implement hardening.

It only creates the hardening plan.

Implementation requires separate approval.
