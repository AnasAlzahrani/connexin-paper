# Architecture Review Gate

## Purpose

Every future implementation step must be checked against the literature review and architecture decision files before work starts and after work finishes.

The goal is to prevent random feature additions and keep the project tied to the research-backed roadmap. The current Step 3 sandbox is a verified baseline, not the final architecture.

Each new step must preserve:

- connectivity PASS
- isolation PASS
- metrics_report PASS
- overall PASS

## Lifecycle

## 1. Pre-Implementation Review

Before implementation, answer:

- Why is this step needed?
- Which gap from `ARCHITECTURE_GAP_ANALYSIS.md` does it address?
- Which architecture decision supports it?
- What files are allowed to change?
- What tests must pass?

## 2. Implementation

Implementation must follow the approved step scope.

- Implement only the requested step.
- Do not add unrelated features.
- Do not change architecture without approval.

## 3. Test Gate

After implementation:

- Run existing verifier tests.
- Confirm overall PASS.
- Add new tests only if the step requires them.

The baseline test expectation remains:

- connectivity PASS
- isolation PASS
- metrics_report PASS
- overall PASS

## 4. Post-Implementation Review

After tests pass, review:

- Did the implementation satisfy the intended goal?
- Did it preserve the baseline?
- Did it introduce new risks or gaps?
- Are docs updated?
- What should be fixed before the next step?

## 5. Fix Policy

Small bug fixes can be fixed automatically.

Architecture changes must be reported first and require approval.

New features must not be added without approval.
