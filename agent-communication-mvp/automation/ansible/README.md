# AgentCom Rehearsal Deployment Kit

This kit installs a pinned AgentCom Peer release on one arbitrary Linux host through Ansible. It is a local controller workflow: it does not change AgentCom source on the target and does not modify system packages, Docker, firewalls, SSH, Tailscale, NetBird, or unrelated services unless the operator selects and approves an explicit network setup plan.

## Controller prerequisites

- Ansible Core with `ansible-playbook` on the controller;
- SSH client access to the target, using a key or an interactive password prompt;
- the release archive and its independently verified SHA-256;
- optionally, an operator-provided bearer credential file with Unix mode `0600`; otherwise the wrapper generates one locally from a cryptographically secure source.

The current controller used for development does not have Ansible or ShellCheck installed. The repository tests therefore perform YAML/static checks and an equivalent unsafe-command review; they do not claim Ansible syntax-check or ShellCheck success.

The remote host must be Linux with Python 3.12 or newer and `jsonschema` already available. The default and Tailscale flows do not install packages or fetch content from the Internet. The NetBird provider can install the official NetBird client from the official package repository only after a read-only inspection and explicit operator approval.

## Commands

Password authentication (the password is requested by Ansible and is never an argument):

```sh
./agentcom-rehearse <host> <ssh-user> --ask-pass
```

SSH-key authentication:

```sh
./agentcom-rehearse <host> <ssh-user> --private-key ~/.ssh/<key>
```

Both commands verify the local archive before Ansible runs, request only `node_id`, `agent_id`, and `skill_id` when they are not supplied in `--vars-file`, derive the display and skill labels, default the listen port to `18443`, derive the advertised endpoint from the selected network provider, and generate a protected temporary credential. The operator confirms the SSH target, AgentCom listen address, advertised endpoint, listen port, and credential status before deployment; credential contents are never displayed. An explicitly supplied `--credential-file` is reused. Credential contents are never printed, placed in variables, or written into `peer.json`. Add `--approve-start` only when that explicit approval is supplied through a controlled automation workflow. Use `--check` for controller, connectivity, prerequisite, and Ansible check-mode validation only; it does not transfer or render anything. With `--network netbird`, `--check` is an inspection-only network setup plan and performs no approved setup or AgentCom deployment. Use `--preflight-only` for a real remote preparation that transfers and verifies the release, renders configuration, provisions a missing credential, runs `validate`, displays `preflight`, and exits before approval or start. It does not run status, health, or Agent Card checks. Use `--accept-new-host-key` only after independently verifying the host identity; host-key checking remains enabled by default.

### Controller-managed client credential provisioning

The MVP bearer model is peer-level authentication: the remote Peer verifies one protected bearer credential, and authorized clients use a protected local copy of that same credential. This is not yet per-client authorization. The client credential store is structured by peer identity so future pair-specific credentials can replace the MVP shared secret without changing the operator workflow.

To provision a client copy during first deployment, add:

```sh
./agentcom-rehearse <host> <ssh-user> --provision-client-credential --client-id <client-label>
```

The wrapper presents a separate `AgentCom Client Authorization` prompt before generating or provisioning credential material. After approval, the controller generates the bearer credential locally, transfers only the server copy to the managed remote credential file, and writes the client copy to `~/.local/share/agentcom/credentials/<peer-id>.credential` with mode `0600`. The store directory is mode `0700`. The credential value is not printed, placed in normal command arguments, written to the Agent Card, or stored in the installation manifest.

For an existing managed installation whose server credential has no authorized client copy, use explicit rotation:

```sh
./agentcom-rehearse <host> <ssh-user> --rotate-credential --provision-client-credential --client-id <client-label>
```

Rotation is guarded by the existing installation manifest and expected managed paths. It stops only the managed AgentCom Peer, replaces only the managed server credential file, validates the installed configuration, restarts the Peer as the onboarding user, and then stores the protected client copy. Existing credentials are not read back from the remote host.

## Network providers

Network providers are transport and reachability mechanisms only. They do not change A2A, pairing, Agent Cards, messages, skills, authentication, replay protection, persistence, or audit behavior.

- `--network direct` is the default. AgentCom derives the advertised endpoint from the SSH target unless `listen_host` or `advertised_url` is supplied through `--vars-file`. It does not install or configure network software.
- `--network tailscale` preserves the existing `--prefer-tailscale` behavior. The wrapper performs a read-only remote Tailscale lookup before confirmation, uses the detected `100.64.0.0/10` IPv4 as both the default AgentCom listen address and advertised endpoint, and fails closed if detection is unavailable or invalid. It never falls back silently to the SSH target. `--prefer-tailscale` remains as a compatibility alias.
- `--network netbird` performs a read-only setup inspection before approval. It detects whether `netbird` is installed, checks `netbird status`, inspects the normal Linux NetBird interface `wt0` with machine-readable `ip -j -4 addr`, and reports required changes, privilege requirements, setup-key requirements, the AgentCom endpoint that would be produced, and rollback boundaries. If NetBird is missing, installation requires explicit approval and administrative privileges through Ansible become; otherwise the workflow stops with `NETBIRD_INSTALL_REQUIRES_ADMIN`. If enrollment is required, provide `--netbird-setup-key-file <path>` where the file is owner-only mode `0600`. The setup key value is copied to a temporary owner-only remote file under `no_log`, used with `netbird up --setup-key-file`, and removed after use. The key is never accepted as a literal command-line argument and is not written to `peer.json` or the installation manifest.

Provider selection is fail-closed. If `--network netbird` is selected and NetBird setup or address validation fails, the workflow stops; it does not silently use Tailscale, direct public networking, or the SSH target. Future `--network auto` provider selection is intentionally not implemented in this milestone.

### Controller-side NetBird enrollment

The MVP can create a one-off NetBird setup key after a separate AgentCom network-enrollment approval:

```sh
./agentcom-rehearse <host> <ssh-user> --network netbird --become --netbird-api-token-file <controller-token-file>
```

The token file is controller-side only, must already exist, must be mode `0600`, and is never copied to the remote peer, written to `peer.json`, written to the installation manifest, placed in Ansible extra-vars, or printed. AgentCom first presents the environment-change plan. If that is approved and NetBird enrollment is required, AgentCom then presents a distinct network-enrollment approval prompt. Rejection stops with `NETBIRD_ENROLLMENT_REJECTED`; no setup key is created and no remote network setup is attempted.

After enrollment approval, the controller calls the NetBird API with `Authorization: Token <token>` and creates exactly one setup key using `type: one-off`, `ephemeral: false`, `expires_in: 86400`, `usage_limit: 1`, and explicit `auto_groups` from `--netbird-auto-group` values, or an empty list when no group is provided. AgentCom does not invent groups, policies, tenants, or accounts. The returned setup key is written only to a temporary controller file with mode `0600`, passed as a file path to the existing `netbird up --setup-key-file` Ansible flow, and removed in cleanup paths. If Ansible enrollment fails after a key was created, AgentCom removes the local temporary key and attempts to delete the unused NetBird setup key without hiding the original failure.

Current remote rehearsal execution still uses this Ansible wrapper. The host-side bootstrap path is separate: one-line installer -> AgentCom pairing controller -> approval -> short-lived enrollment credential. The MVP controller is a small HTTPS pairing service, not a hosted SaaS control plane.

The current rehearsal archive may be selected explicitly with `--archive <path> --checksum <sha256>`. Its values are release-specific, not product defaults.

For repeatable non-secret values, pass `--vars-file <json-file>`. Never put bearer credentials, passwords, tokens, or private keys in that file or in command-line arguments. On a repeat after a failed preflight, the existing manifest/configuration is checked; the same release/configuration is reused and a missing managed credential is repaired without replacing an existing credential. A different release or configuration is refused.

## Real Agent Connector

To route the configured skill through a real LLM backend, enable the generic Agent Connector during deployment:

```sh
./agentcom-rehearse <host> <ssh-user> \
  --agent-adapter openai-compatible \
  --llm-model <model-id> \
  --llm-api-key-file <mode-0600-api-key-file>
```

The `--llm-api-key-file` value must be a protected controller file with mode `0600`. Its contents are copied under Ansible `no_log` to the managed remote path `runtime/credentials/llm-api.key` with mode `0600`. The secret value is never placed in normal CLI arguments, Agent Cards, A2A messages, manifests, stdout, stderr, or audit metadata. The adapter configuration in `peer.json` contains only non-secret values plus the remote secret-file path.

The first backend uses an OpenAI-compatible Responses API endpoint: `POST <base-url>/responses`. Override the default `https://api.openai.com/v1` with `--llm-base-url` for compatible providers. This layer does not change network providers, A2A authentication, pairing, replay protection, persistence, or Agent Card semantics.

Removal is guarded and explicit:

```sh
./agentcom-rehearse <host> <ssh-user> --private-key ~/.ssh/<key> --remove --confirm-remove
```

This stops the Peer and removes only the versioned AgentCom release and its installation manifest. Runtime configuration, credentials, persistence, and audit data remain. Add `--purge-data` only after separately confirming that the existing guarded Peer removal command may delete AgentCom runtime database and PID state.

For a fully confirmed rehearsal cleanup that returns the managed AgentCom installation to a clean first-install state, add the stronger full-clean option:

```sh
./agentcom-rehearse <host> <ssh-user> --private-key ~/.ssh/<key> --remove --confirm-remove --full-remove
```

`--full-remove` implies the guarded runtime purge, then removes only manifest-owned AgentCom configuration, credential, release, manifest, and empty managed `runtime`/`releases`/installation directories. It refuses to continue if the manifest and configuration do not match the expected managed paths or if unexpected files exist under the installation root.

## What is requested and changed

The deployment requests only the node, agent, and skill identities when they are not already supplied. Display and skill labels, listen host, port, and advertised endpoint are derived defaults; identity and skill declarations are never invented. It creates a versioned release below the selected AgentCom target directory, protected runtime and credential directories, a non-secret configuration containing only a credential-file reference, and a local installation manifest. It calls the existing `agentcom-peer validate`, `preflight`, `start`, and `status` commands. Direct deployments also check `/health` and the standard Agent Card endpoint from the target host. Overlay providers rely on managed startup readiness locally and leave network reachability validation to another peer on that overlay.

The playbooks do not change the source tree outside the selected AgentCom directory, parent directories, operating-system packages, services, containers, firewall, SSH configuration, Docker configuration, Tailscale, or unrelated files. A repeat with the same release and configuration reuses the installation; a different release or configuration is refused rather than upgraded automatically.

## First rehearsal plan (documentation only)

The first future rehearsal is planned for host `138.68.59.100` with SSH user `omar`. These are not product defaults and this task does not connect to that host. The sequence is: verify SSH connectivity; deploy with `--check` or without start approval; review validation and preflight output; explicitly approve start; verify status, health, and the local Agent Card; later test application communication as a separate step; remove and reinstall once to prove repeatability.

## A2A-native versus adapter

This kit installs an AgentCom Peer that exposes the documented A2A HTTP+JSON v1 boundary. A remote participant that is already A2A-native can be connected after discovery and approved pairing. A non-A2A agent must be integrated through a separately implemented and reviewed adapter; this kit does not silently turn a non-A2A endpoint into an A2A peer.

## Rollback and security

If validation, checksum verification, or preflight fails, start is not attempted. If start fails, use the guarded removal command without `--purge-data`, inspect the preserved runtime data, and rerun after correcting the configuration. Verify host keys out of band before using `--accept-new-host-key`. Keep bearer files owner-readable only, use an out-of-band credential exchange, and do not paste secrets into shell history, tickets, logs, URLs, Agent Cards, or chat.
