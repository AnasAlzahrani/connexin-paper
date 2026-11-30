# Connexin experiments (paper evaluation)

Two experiments, each run against two relay variants in throwaway compose projects
(`cxexp-baseline`, `cxexp-hardened`) with no host ports. The live sandbox is not touched;
`results/host_check.txt` records a before/after comparison of every other container.

| Variant | Relay | Networks |
|---|---|---|
| baseline | `message_bus/` exactly as deployed (sender identity taken from the request body) | bridge (default egress) |
| hardened | `experiments/message_bus_hardened/`: per-agent bearer token identity, 30 s nonce/timestamp replay window, owner-only mailbox and ack, operator-only ledger/metrics | `internal: true` (no egress) |

**Experiment 1, mediation cost** (`scripts/exp_latency.py`, receiver `scripts/recv.py`)
- *handoff*: one sender, relay vs direct route, randomised order within each pair, 1 KB / 10 KB / 100 KB payloads, N per cell (default 1000).
- *concurrency*: 1, 4 and 16 concurrent senders sharing 400 messages; throughput and per-request latency.
- *delivery*: 200 messages at 10/s; end-to-end time to the receiver when it polls every 0.5 s (as the sandbox agents do) or 0.05 s, vs direct.

The direct route goes to `echo_peer`, the same FastAPI/uvicorn stack and request model as the relay but with no policy check and no ledger, attached to the worker's network.

**Experiment 2, compromised worker** (`scripts/attacks.py`): 12 attacks × TRIALS (default 100) attempts, from bypassing the relay to impersonation, inbox reading, ack hijacking, ledger reading, replay and internet egress. `succeeded` always means the attacker got what they wanted.

Run on the host:

```sh
cd experiments && nohup bash run_all.sh > results/run.log 2>&1 &
```
