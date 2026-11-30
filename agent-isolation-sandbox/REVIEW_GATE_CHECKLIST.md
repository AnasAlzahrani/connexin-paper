# Review Gate Checklist

## Before Implementation

- [ ] Read `LITERATURE_REVIEW.md`
- [ ] Read `ARCHITECTURE_GAP_ANALYSIS.md`
- [ ] Read `ARCHITECTURE_DECISION_RECORD.md`
- [ ] Identify the gap this step addresses
- [ ] Define success criteria
- [ ] Define allowed files to modify
- [ ] Define tests to run
- [ ] Confirm no unrelated features will be added

## After Implementation

- [ ] Run `python3 -m compileall` where relevant
- [ ] Run `python3 verifier/run_all.py`
- [ ] Confirm connectivity PASS
- [ ] Confirm isolation PASS
- [ ] Confirm metrics_report PASS
- [ ] Confirm overall PASS
- [ ] Check that docs were updated
- [ ] Check that no unrelated architecture changes were made
- [ ] List remaining gaps
- [ ] Decide whether to proceed to the next step
