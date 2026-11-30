# Workflow Design: Ticket Triage

## 1. Purpose

Step 13 adds a simple real workflow design to prove the current Message Bus baseline can support useful agent-style task flow.

This design keeps the architecture unchanged. It uses the existing `gateway`, `message_bus`, `worker`, and `reviewer` services and keeps all communication mediated by `message_bus`.

## 2. Selected Use Case

Use case: ticket triage with reviewer approval.

The workflow accepts a simple support-style ticket, creates a rule-based triage draft, reviews that draft, and returns a reviewed result.

## 3. Current Architecture Used

Workflow flow:

```text
gateway -> message_bus -> worker
worker -> message_bus -> reviewer
reviewer -> message_bus -> gateway
```

Architecture constraints:

- no direct route
- no new agents
- no new services
- no Docker network changes
- Message Bus remains default

## 4. Agent Responsibilities

## gateway

- receives a ticket payload
- sends `ticket_triage_request` to `worker` through `message_bus`
- receives final reviewed result

## worker

- reads ticket title, description, and category if provided
- assigns simple priority: `low`, `medium`, or `high`
- suggests a short action
- sends `ticket_triage_draft` to `reviewer` through `message_bus`

## reviewer

- checks the worker decision
- approves or adjusts priority/action
- sends `ticket_triage_result` back to `gateway` through `message_bus`

## 5. Proposed Message Types

Proposed message types:

- `ticket_triage_request`
- `ticket_triage_draft`
- `ticket_triage_review`
- `ticket_triage_result`

## 6. Proposed Payload Shape

Gateway to worker:

```json
{
  "ticket": {
    "title": "Cannot log in",
    "description": "User reports repeated login failures after password reset.",
    "category": "account_access"
  }
}
```

Worker to reviewer:

```json
{
  "ticket": {
    "title": "Cannot log in",
    "description": "User reports repeated login failures after password reset.",
    "category": "account_access"
  },
  "triage": {
    "priority": "high",
    "suggested_action": "Check account lock status and password reset logs.",
    "rationale": "Login failure after reset may block account access."
  }
}
```

Reviewer review:

```json
{
  "review": {
    "status": "approved",
    "priority": "high",
    "suggested_action": "Check account lock status and password reset logs.",
    "notes": "Priority and action are appropriate for account access failure."
  }
}
```

Reviewer to gateway:

```json
{
  "ticket": {
    "title": "Cannot log in",
    "category": "account_access"
  },
  "result": {
    "status": "approved",
    "priority": "high",
    "recommended_action": "Check account lock status and password reset logs."
  }
}
```

## 7. Future Implementation Files

Files that may change later if implementation is approved:

- `gateway/main.py`
- `agent_alpha/main.py`
- `agent_beta/main.py`
- `policies/agent_capabilities.json`
- `verifier/workflow_ticket_validation.py`
- docs/handoff files

## 8. Tests Required Later

Required tests after a future implementation:

- `python3 -m compileall gateway agent_alpha agent_beta verifier metrics message_bus`
- `python3 verifier/registry_validation.py`
- `python3 verifier/policy_validation_test.py`
- `python3 verifier/workflow_ticket_validation.py`
- `python3 verifier/hardening_validation.py`
- `python3 verifier/egress_validation.py`
- `python3 verifier/secret_isolation_validation.py`
- `python3 verifier/security_boundary_validation.py`
- `python3 verifier/run_all.py`

Expected result: `overall PASS`.

## 9. Risks

Risks to avoid:

- avoid UI
- avoid external LLM/API calls
- avoid high-risk domain decisions
- avoid direct communication
- avoid changing architecture
- keep triage simple and rule-based at first

## 10. Decision

Step 13A is design-only.

No ticket workflow implementation has been added.

Implementation requires separate approval.
