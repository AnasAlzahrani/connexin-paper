# Baseline Verification Summary

## 1. Current Test Status

The current verified baseline is the bus-mediated architecture:

```text
gateway -> message_bus -> worker/reviewer
```

Latest known validation status:

- registry validation PASS
- policy validation PASS
- metrics validation PASS
- connectivity PASS
- isolation PASS
- metrics_report PASS
- overall PASS

## 2. Baseline Metrics Reference

Clean Step 8 baseline metrics are saved in:

```text
logs/fresh_step8_baseline_metrics.json
```

This file is the clean bus-mediated baseline for future architecture comparisons.

## 3. Baseline Meaning

The baseline proves:

- the registry is valid
- policy-backed routing works
- valid bus-mediated communication succeeds
- invalid routes are denied
- direct `worker -> reviewer` network communication is blocked
- metrics and ledger reporting are available
- advanced metrics include route counts, delivered/denied breakdowns, message type counts, denial reasons, and policy-decision latency

## 4. Baseline Limits

The baseline does not prove:

- direct-route performance
- full container hardening
- container escape resistance
- production-grade durability
- authentication or authorization beyond local policy checks
- end-to-end domain workflow correctness

This baseline should be preserved while future architecture experiments are added separately.
