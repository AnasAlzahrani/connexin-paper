# Ticket Triage Workflow Visual Design

## 1. Simple Purpose

This document visually explains the ticket triage workflow design.

It describes a design for a ticket triage workflow, not a runtime implementation. The design shows how the existing sandbox could process a simple support ticket while keeping the Message Bus as the default communication path.

```text
Goal:

  Take a user ticket
        |
        v
  Create a worker triage draft
        |
        v
  Review the draft
        |
        v
  Return a final reviewed result
```

## 2. Architecture Diagram

The workflow is designed to move through the existing Message Bus architecture:

```text
+------+        +---------+        +-------------+        +--------+
| User | -----> | gateway | -----> | message_bus | -----> | worker |
+------+        +---------+        +-------------+        +--------+
                                                        |
                                                        | through message_bus
                                                        v
                 +--------+        +-------------+        +----------+
                 | Result | <----- |   gateway   | <----- | reviewer |
                 +--------+        +-------------+        +----------+
                                      ^
                                      |
                                message_bus
```

Same path written linearly:

```text
User -> gateway -> message_bus -> worker -> message_bus -> reviewer -> message_bus -> gateway -> Result
```

## 3. Services Diagram

```text
+-------------+------------------------------------------------------+
| Service     | Role                                                 |
+-------------+------------------------------------------------------+
| gateway     | Receives the user ticket and returns the final result |
| message_bus | Mediates messages, policy checks, ledger, metrics     |
| worker      | Creates a simple triage draft                         |
| reviewer    | Reviews or adjusts the triage result                  |
+-------------+------------------------------------------------------+
```

Visual role map:

```text
             +------------------+
             |     gateway      |
             | input / output   |
             +------------------+
                      |
                      v
             +------------------+
             |   message_bus    |
             | policy + ledger  |
             +------------------+
              /                \
             v                  v
    +------------------+   +------------------+
    |      worker      |   |     reviewer     |
    | triage draft     |   | approve/adjust   |
    +------------------+   +------------------+
```

## 4. Message Flow Diagram

The design uses three main workflow messages:

```text
1. ticket_triage_request

   gateway -----> message_bus -----> worker


2. ticket_triage_draft

   worker  -----> message_bus -----> reviewer


3. ticket_triage_result

   reviewer ----> message_bus -----> gateway
```

Important: `worker -> reviewer` is not direct communication.

```text
Direct path is not used:

  worker  -X->  reviewer

Actual path:

  worker  --->  message_bus  --->  reviewer
```

## 5. Payload Journey

The ticket payload is refined in stages.

```text
Stage 1: User input

  {
    "title": "Cannot log in",
    "description": "User reports repeated login failures.",
    "category": "account_access"
  }
```

```text
Stage 2: Worker triage draft

  {
    "ticket": {...},
    "triage": {
      "priority": "high",
      "suggested_action": "Check account lock status and password reset logs.",
      "rationale": "Login failure may block account access."
    }
  }
```

```text
Stage 3: Reviewer final result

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

Payload journey diagram:

```text
User ticket
    |
    | ticket_triage_request
    v
Worker triage draft
    |
    | ticket_triage_draft
    v
Reviewer final result
    |
    | ticket_triage_result
    v
Gateway returns result to user
```

## 6. What This Design Preserves

```text
+--------------------------------------+----------+
| Constraint                           | Preserved |
+--------------------------------------+----------+
| No direct route                      | yes      |
| No new agents                        | yes      |
| No new services                      | yes      |
| No Docker network changes            | yes      |
| Message Bus remains default          | yes      |
+--------------------------------------+----------+
```

Visual constraint summary:

```text
worker  -X->  reviewer

worker  --->  message_bus  --->  reviewer

No new agent:
  existing worker + existing reviewer only

No new service:
  existing gateway + message_bus + worker + reviewer only

No network change:
  keep gateway_net, alpha_net, beta_net
```

## 7. Why This Matters

This workflow matters because it shows the sandbox can support a real task while preserving the core architecture.

```text
Real task capability:

  ticket input -> triage draft -> reviewed result

Preserved sandbox properties:

  isolation
  policy checks
  ledger events
  metrics
  Message Bus mediation
```

The design proves that useful agent-style work can be added without bypassing the Message Bus, weakening isolation, adding services, or changing Docker networks.
