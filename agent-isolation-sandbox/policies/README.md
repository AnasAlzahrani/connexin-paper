# Agent Capability Registry

`agent_capabilities.json` defines metadata for the current sandbox agents.

The registry exists to prepare for policy-based route validation in Step 6. It records each current agent's role, allowed receivers, allowed message types, allowed tools, data labels, trust level, network scope, and notes.

In Step 5, this registry is metadata only. It does not change runtime behavior, Docker networking, Message Bus enforcement, or verifier behavior.

Step 6 will use this registry as input for policy-based route validation.

Validate the registry with:

```sh
python3 verifier/registry_validation.py
```
