# Egress Control Plan

## 1. Purpose

The current sandbox proves Docker network isolation between `worker` and `reviewer`: they do not share a Docker network and direct service-to-service access is blocked.

The current sandbox does not yet prove that containers cannot reach unwanted external destinations. Egress control matters because unrestricted outbound access can create data exfiltration risk, even when internal service isolation is working.

Phase 4B defines an egress-control plan only. It does not implement egress restrictions.

## 2. Current Baseline

Current services:

- `gateway`
- `message_bus`
- `worker`
- `reviewer`

Current baseline:

- Message Bus remains the default communication path.
- Phase 1 hardening is active.
- Phase 2 hardening is active.
- Phase 3 hardening is active.
- Direct `worker -> reviewer` communication remains blocked.
- Latest verifier result is `overall PASS`.

## 3. Allowed Outbound Access

Default allowed outbound access should be:

- `gateway -> message_bus` only
- `worker -> message_bus` only
- `reviewer -> message_bus` only
- `message_bus` internal communication only on attached networks
- no external internet required by default

The default application architecture remains Message Bus mediated.

## 4. Denied Outbound Access

Default denied outbound access should include:

- `worker -> reviewer`
- `reviewer -> worker`
- `worker/reviewer -> gateway`
- agents -> external internet
- `message_bus -> external internet` unless explicitly approved
- any direct route bypassing Message Bus

## 5. Egress Control Options

Options:

- documentation-only egress policy
- verifier-only reachability tests
- application-level allowlists
- Docker network changes only with approval
- host firewall rules only with approval
- controlled proxy is not in current scope

Network enforcement should not be added until required internal routes and verifier behavior are fully understood.

## 6. Safest First Implementation Later

The safest first implementation later is verifier-only egress validation.

That future verifier should:

- avoid enforcing restrictions initially
- measure current allowed and denied paths
- confirm required internal communication still works
- confirm direct agent-to-agent paths remain blocked
- report external egress behavior clearly

Enforcement should be considered only after measurement and separate approval.

## 7. Future Acceptance Criteria

Future egress enforcement can only be accepted if:

- `gateway -> message_bus` still works
- `worker -> message_bus` still works
- `reviewer -> message_bus` still works
- `worker -> reviewer` remains blocked
- external egress is denied or clearly reported
- `verifier/run_all.py` still returns `overall PASS`
- no direct communication is introduced

## 8. Decision

Phase 4B is design-only.

No egress control has been implemented.

Implementation requires separate approval.
