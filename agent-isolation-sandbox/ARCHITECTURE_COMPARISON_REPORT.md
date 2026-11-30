# Architecture Comparison Report

## 1. Purpose

This report compares the verified Message Bus baseline against the benchmark-only direct route experiment.

The goal is to interpret the direct route benchmark without changing the default architecture. The Message Bus baseline remains the verified control architecture for policy enforcement, auditability, ledger events, and metrics.

## 2. Compared Architectures

Message Bus path:

```text
worker -> message_bus -> reviewer
```

Direct benchmark path:

```text
worker -> reviewer
```

## 3. Benchmark Conditions

Benchmark conditions:

- The direct route only works when `docker-compose.direct-benchmark.yml` is explicitly used.
- The default `docker-compose.yml` was unchanged.
- `verifier/run_all.py` was unchanged.
- Message Bus remains the default architecture.
- The direct route is experimental and benchmark-only.
- Benchmark results were written to `logs/direct_route_benchmark_results.json`.

## 4. Results

Benchmark sample count: `10`

Direct route latency:

- avg: `29.92 ms`
- min: `17.07 ms`
- max: `68.484 ms`
- p50: `20.315 ms`
- p95: `68.484 ms`

Bus-mediated publish latency:

- avg: `50.118 ms`
- min: `17.68 ms`
- max: `71.794 ms`
- p50: `68.8695 ms`
- p95: `71.794 ms`

## 5. Interpretation

The direct route was faster in this small benchmark. Average latency was lower for `worker -> reviewer` direct communication than for `worker -> message_bus -> reviewer` publish latency.

This result is useful, but limited. The sample size is small, the benchmark is local, and the direct path measures a simple health request while the bus path performs policy validation and ledger-backed message publication.

The direct route also has security and auditability tradeoffs. It weakens the simplicity of the current isolation story and can bypass the Message Bus unless carefully constrained. Message Bus provides policy enforcement, ledger events, metrics, routing control, and clearer network isolation.

## 6. Decision

Direct route should not become the default based on this benchmark.

Message Bus remains the verified default baseline.

Direct route remains benchmark-only and experimental.

## 7. Future Work

Future work:

- run more samples
- add richer trace/audit comparison
- test under load
- compare failure modes
- compare operational complexity
- decide later whether controlled direct routes are worth keeping
