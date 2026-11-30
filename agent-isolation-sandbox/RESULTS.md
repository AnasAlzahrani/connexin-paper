# Step 3 Results

Step 3 provides automated proof for the current sandboxing model.

- Gateway is the only public entrypoint on the host.
- Message Bus remains internal to Docker networks.
- `agent_alpha` and `agent_beta` are isolated on separate Docker networks.
- Valid communication through Message Bus succeeds.
- Direct agent-to-agent communication is blocked.
- Invalid routes are denied by Message Bus.
- Ledger records both delivered and denied events.
- Metrics report delivered and denied message counts.
