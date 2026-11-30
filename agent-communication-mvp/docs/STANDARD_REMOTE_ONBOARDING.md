# Standard Remote Onboarding

This runbook prepares one AgentCom Peer installation for a later two-operator meeting. It is generic: node and agent identities, endpoints, skills, credentials, and persistence paths come from configuration. No Codex session is required at runtime, and this runbook does not deploy or contact a remote server.

## Target Setup

Allow 20 minutes for a first installation when Python or the isolated runtime is already available. Allow 30 minutes when the operator must build the dedicated container image locally.

The workflow produces:

- one configured node/agent identity;
- one protected bearer credential file referenced by path only;
- one validated Agent Card endpoint;
- one local persistence database and audit trail;
- a repeatable start, status, stop, and runtime-removal sequence.

One node may host multiple agents by running separate configuration files with the same `node_id`, distinct `agent_id` values, distinct listen ports, credential files, and persistence paths. A node-level configuration may also declare `hosted_agent_ids`; those identities must be unique and include the active `agent_id`.

## Prerequisites

- Python 3.12 or newer, or the dedicated isolated runtime described below;
- a writable AgentCom data directory;
- a listen host and port owned by this installation;
- an advertised HTTP endpoint that the other operator can reach later;
- an out-of-band method for exchanging bearer credentials, such as a password manager or secure meeting channel;
- agreement that the remote operator will approve pairing through the public operator API.

Do not put credentials in command arguments, URLs, JSON payloads, Agent Cards, shell history, tickets, or chat messages. The credential file must be readable only by its owner (`chmod 600` on Unix-like systems).

## Information From Remote Owner

Request these values before the meeting:

- `node_id` and `agent_id`, kept as separate identifiers;
- display name;
- advertised URL and HTTP+JSON A2A version;
- supported skill IDs, names, input modes, and output modes;
- whether the participant is A2A-native;
- if not A2A-native, the adapter owner, adapter endpoint, and adapter security contract;
- the remote operator who can approve or reject the pairing request;
- the credential exchange method, never the credential in a command or URL;
- whether a separately managed TLS terminator exists before any untrusted-network exposure.

Connexin, Endoglin, and TGF-B are example deployment identities only. They are not required values. TGF-B can refer to a node or an agent, so use explicit `node_id` and `agent_id` fields.

## Prepare Configuration

For a direct local Peer setup, create a generic template. This command creates a configuration file but does not create a secret:

```sh
./agentcom-peer init \
  --config ./runtime/peer.json \
  --node-id <node-id> \
  --agent-id <agent-id> \
  --display-name "<display name>" \
  --listen-host 127.0.0.1 \
  --listen-port <listen-port> \
  --advertised-url http://<reachable-hostname-or-ip>:<listen-port> \
  --skill-id <skill-id>
```

Expected output includes:

```text
[PASS] wrote configuration template: .../runtime/peer.json
[WARNING] create the protected credential file before validate or preflight; no secret was generated
```

Edit the generated JSON to replace the placeholder skill name and description, then create the referenced credential file out of band:

```sh
install -m 600 /dev/null ./runtime/peer.credential
```

Use the approved password manager or secure editor to place the credential in that file. Do not type the credential into a shell command.

The Ansible rehearsal wrapper uses the same contract but generates a temporary owner-only bearer file automatically when `--credential-file` is omitted. The file is transferred with secret redaction and removed from the controller after Ansible exits. A rerun repairs a missing managed credential but never replaces an existing one.

For the MVP controller-managed path, the controller can also retain a protected client copy at provisioning time:

```sh
./agentcom-rehearse <host> <ssh-user> --provision-client-credential --client-id <client-label>
```

This adds a distinct `AgentCom Client Authorization` approval boundary. Only after approval does the controller generate the peer-level bearer credential, provision the server copy to the remote managed credential file, and write the client copy to `~/.local/share/agentcom/credentials/<peer-id>.credential` with mode `0600`. The credential store uses the remote peer identity as non-secret lookup metadata; the credential value is not printed, placed in normal command arguments, written to Agent Cards, manifests, pairing state, or logs. This is MVP peer-level authentication, not per-client authorization. The store layout is intentionally peer-addressed so future pair-specific credentials can replace the shared bearer model.

For an existing managed deployment whose server credential was generated remotely or whose client copy is missing, use explicit managed rotation:

```sh
./agentcom-rehearse <host> <ssh-user> --rotate-credential --provision-client-credential --client-id <client-label>
```

Rotation requires the same client-authorization approval, never reads the old remote credential back, verifies the existing AgentCom manifest and expected managed paths, replaces only the managed server credential file, validates, and restarts only the managed Peer if validation succeeds.

After the client credential exists, `agentcom-client` can use it without exposing the secret:

```sh
./agentcom-client --endpoint http://<peer-host>:<port> --peer-id <remote-peer-id> card
./agentcom-client --endpoint http://<peer-host>:<port> --peer-id <remote-peer-id> pair-request --sender-peer-id <local-peer-id> --sender-url http://<local-peer-host>:<port>
./agentcom-client --endpoint http://<peer-host>:<port> --peer-id <remote-peer-id> send-message --sender-peer-id <local-peer-id> --skill-id <skill-id> --text "rehearsal message"
```

The helper reads `~/.local/share/agentcom/credentials/<peer-id>.credential`, validates owner-only permissions, sends the bearer value only in the HTTP `Authorization` header, and prints only non-secret response JSON.

To enable a real LLM-backed Agent Connector for the configured skill, deploy with:

```sh
./agentcom-rehearse <host> <ssh-user> \
  --agent-adapter openai-compatible \
  --llm-model <model-id> \
  --llm-api-key-file <mode-0600-api-key-file>
```

The LLM API key is a separate provider credential. Do not reuse the A2A bearer credential. The key file stays protected on the controller and is copied only to the managed remote AgentCom credential directory as `llm-api.key` with mode `0600`. The adapter uses an OpenAI-compatible Responses API endpoint and stores only non-secret provider/model/timeout configuration in `peer.json`. If no authorized LLM credential exists, stop after local validation and provision one through a protected file before the live Agent Connector rehearsal.

The SSH target and AgentCom network endpoint are independent. The rehearsal wrapper supports `--network direct`, `--network tailscale`, and `--network netbird`. Network providers are transport and reachability mechanisms only; they do not change A2A, pairing, Agent Cards, messages, skills, authentication, replay protection, persistence, or audit behavior. `--network direct` derives the advertised endpoint from the SSH target unless the operator supplies explicit endpoint values. `--network tailscale` preserves the existing `--prefer-tailscale` behavior: the wrapper performs a read-only remote Tailscale lookup before the confirmation prompt, defaults the AgentCom listen address and advertised endpoint to the detected `100.64.0.0/10` IPv4, and fails closed if no valid Tailscale IPv4 is found. `--network netbird` performs a read-only NetBird setup inspection before approval, reports missing client/enrollment/IP state, and requires a protected `--netbird-setup-key-file` only when enrollment is needed. It uses `netbird up --setup-key-file` under Ansible `no_log` and never accepts a setup key as a literal command-line value. No provider silently falls back to another provider or to the public SSH address. The confirmation summary displays the SSH target, AgentCom listen address, advertised endpoint, listen port, and credential status without revealing credential contents. Binding to `0.0.0.0` remains available only through an explicit operator listen-host override; this workflow does not change firewall rules or expose a public port.

For controller-created NetBird enrollment, use `--netbird-api-token-file <controller-token-file>` instead of a pre-created setup-key file. The controller token stays on the controller, must be mode `0600`, and is never copied to the remote peer or written into AgentCom configuration, manifests, Ansible output, or enrollment request state. AgentCom requires a separate network-enrollment approval before calling the NetBird API. The remote receives only a one-off setup key after approval, and only through a temporary protected file used by `netbird up --setup-key-file`; the temporary key material is removed after use or failure. The future installer architecture is `one-line installer -> AgentCom control service -> approval -> short-lived enrollment credential`; this runbook still uses the Ansible wrapper and does not claim that hosted service exists.

The placeholder credential value must never be committed or copied into a ticket. The configuration also contains `pairing_policy.require_approval: true` and `audit.enabled: true`; do not disable either setting.

## Host-Side Self-Service Installer

Phase 10 adds a bootstrap suitable for a future Endoglin owner running AgentCom from the host terminal:

```sh
curl -fsSL http://100.77.94.95:18140/install.sh | bash
```

The normal first-run path asks for the minimum human-facing configuration needed to create a routable AgentCom participant:

- Agent name;
- short description;
- capabilities / skills for Smart Routing;
- managed runtime or existing external-Agent path;
- optional OpenAI-compatible model/provider configuration when the managed runtime needs an LLM;
- network endpoint selection using safe defaults;
- explicit approval before starting the managed Peer.

After first run:

```sh
agentcom --version
agentcom status
agentcom update --check
agentcom web
```

`agentcom web` binds to loopback by default. AgentCom may detect existing private networking for the Peer endpoint, but it does not expose the Web UI on Tailscale, a public interface, or `0.0.0.0` unless the operator explicitly chooses that bind.

Auditable pinned form:

```sh
curl -fsSL <trusted-url>/install.sh -o agentcom-install.sh
less agentcom-install.sh
AGENTCOM_RELEASE_URL=<trusted-release-url> \
AGENTCOM_RELEASE_SHA256=<sha256> \
bash agentcom-install.sh \
  --credential-file <mode-0600-agentcom-credential> \
  --node-id <node-id> \
  --agent-id <agent-id> \
  --display-name "<display name>" \
  --skill-id <skill-id> \
  --network <direct|tailscale|netbird>
```

The script is a bootstrap, not a second deployment engine. It verifies Linux, Python, the pinned archive checksum, and the archive shape before extraction. It then invokes `agentcom_installer.py` from the verified release. The Python installer performs read-only environment inspection first, prints the requested changes and the will-not-modify list, requires explicit approval unless `--check` is used, installs under the invoking user's `~/.local/share/agentcom-peer`, renders `peer.json`, copies only protected credential files, and calls the existing `agentcom-peer validate`, `preflight`, `start`, `status`, and `remove` lifecycle commands.

The bootstrap URL is still a trust boundary. Phase 10 verifies release integrity with SHA-256 from trusted bootstrap metadata; it does not claim full release signing.

For MVP network enrollment, the host installer uses protected handoff rather than carrying controller secrets:

- `direct`: uses an explicit advertised URL or the configured listen host and port.
- `tailscale`: reuses an already-working local Tailscale client and fails closed if no valid `100.64.0.0/10` IPv4 is detected.
- `netbird`: reuses an already-connected local NetBird client and derives the AgentCom endpoint from exactly one private `wt0` IPv4. If enrollment is needed, the installer requires a mode-`0600` one-off setup-key file supplied by the approved controller/operator. It never contains or reads a long-lived NetBird API token.

AgentCom authentication also uses protected handoff. The installer requires a mode-`0600` AgentCom credential file, copies it to the managed runtime credential path as mode `0600`, and never prints the value. Optional OpenAI-compatible LLM configuration is supported with `--agent-adapter openai-compatible`, a non-secret base URL/model, and a separate mode-`0600` LLM API key file copied to `runtime/credentials/llm-api.key`.

Capability onboarding is deliberately open-ended. Operators can advertise generic capabilities such as Research, Reasoning, Data Analysis, CSV Processing, Chart Generation, Review, or Summarization, and can add other truthful task types supported by their Agent. External Agent Cards are treated as untrusted input and imported only through supported adapters after sanitization; secrets, provider tokens, credential paths, and authorization headers are never imported into product metadata.

Uninstall is explicit:

```sh
bash agentcom-install.sh --uninstall
```

Removal uses the managed manifest and existing Peer removal semantics. It stops only the managed AgentCom Peer, removes manifest-owned config, credentials, release, runtime state, and empty AgentCom-managed directories, and refuses unexpected remaining files. It does not uninstall NetBird, Tailscale, Docker, SSH configuration, firewall rules, or unrelated services.

Future controller-assisted enrollment can replace the setup-key file handoff with:

```text
one-line installer -> AgentCom control service -> approval -> short-lived enrollment credential
```

That hosted control service is not implemented in this phase.

## Validate And Preflight

Validate the configuration without starting the Peer:

```sh
./agentcom-peer validate --config ./runtime/peer.json
```

Expected output:

```text
[PASS] configuration valid for node_id=<node-id>, agent_id=<agent-id>
```

Run the read-only preflight:

```sh
./agentcom-peer preflight --config ./runtime/peer.json
```

Preflight checks Python/runtime availability, OS and architecture, configuration syntax, distinct identities, endpoint syntax, listen-port availability, persistence-path permissions, credential-file presence and permissions, managed-process conflicts, and local binding assumptions. It does not create files, start services, contact remote hosts, or print secret values.

`PASS` means the check is satisfied. `WARNING` requires operator judgment but is not blocking. `FAIL` returns a nonzero exit code and must be corrected before starting.

Common failures:

- `node_id and agent_id must be distinct`: the node and participant identities were conflated;
- `unsupported driver type`: only the production `reference` driver is selectable in this Phase 1 package; the TCK driver is test-only;
- `credential secret file must not be readable ...`: fix ownership and mode, then rerun;
- `listen port unavailable`: choose an unused port or stop the conflicting local service;
- `parent directory is not writable`: select a writable AgentCom data path;
- TLS warning: the Peer runtime serves HTTP; use a separately managed TLS terminator before untrusted-network exposure.

## Lifecycle Commands

Start a managed local Peer:

```sh
./agentcom-peer start --config ./runtime/peer.json
```

Expected output names the process ID and local health URL. The command uses no shell, stores only an owner-readable PID file beside the configured database, and waits for `/health`.

Check process and health state:

```sh
./agentcom-peer status --config ./runtime/peer.json
```

Stop the managed Peer:

```sh
./agentcom-peer stop --config ./runtime/peer.json
```

Remove only AgentCom runtime resources after stopping:

```sh
./agentcom-peer remove --config ./runtime/peer.json --yes
```

This removes only the configured SQLite database, SQLite WAL/SHM files, and managed PID file. It never removes the configuration or credential file. It refuses to remove runtime data while a matching Peer process is running. The Ansible rehearsal wrapper preserves this local contract: `--purge-data` invokes that guarded runtime cleanup but does not remove `peer.json` or the credential.

The existing foreground command remains available for supervised process managers:

```sh
./agentcom-peer serve --config ./runtime/peer.json
```

## Two-Peer Rehearsal

Run the following with two separate configurations and two separate data directories. Use the same executable for both peers; only configuration, identities, credentials, ports, and skills differ.

1. On Peer A, run `preflight`, then `start` and `status`.
2. On Peer B, run `preflight`, then `start` and `status`.
3. Discover Peer B:

```sh
curl --fail --silent \
  -H 'A2A-Version: 1.0' \
  -H 'A2A-Protocol-Binding: HTTP+JSON' \
  http://<peer-b-host>:<peer-b-port>/.well-known/agent-card.json
```

The response must contain the advertised HTTP+JSON interface, protocol version `1.0`, capabilities, skills, and the declared AgentCom pairing extension. Never paste the bearer value into a shared transcript.

4. Create an owner-readable curl config file out of band for Peer B. It must contain only the header below and must never be committed:

```text
header = "Authorization: Bearer <peer-b-credential>"
```

Call that file `<peer-b-curl-config>` below. Request pairing from the initiating operator. The request is an AgentCom extension, not core A2A:

```sh
curl --fail --silent --request POST \
  -H 'Content-Type: application/json' \
  -H 'A2A-Version: 1.0' \
  -H 'A2A-Protocol-Binding: HTTP+JSON' \
  -H 'A2A-Extensions: urn:agentcom:extension:pairing:v1' \
  --config <peer-b-curl-config> \
  --data '{"requester_peer_id":"<peer-a-agent-id>","requester_url":"http://<peer-a-host>:<peer-a-port>"}' \
  http://<peer-b-host>:<peer-b-port>/pairing/requests
```

The receiving operator must observe `WAITING FOR APPROVAL` through:

```sh
curl --fail --silent \
  --config <peer-b-curl-config> \
  http://<peer-b-host>:<peer-b-port>/operator/connections
```

5. Approve the exact request through the operator API:

```sh
curl --fail --silent --request POST \
  http://<peer-b-host>:<peer-b-port>/operator/connections/<request-id>/approve
```

For a negative rehearsal, use `/reject` instead. A rejected or unapproved connection must not route messages.

6. Send a simple A2A message using the nested `SendMessageRequest` shape. AgentCom routing metadata belongs in headers:

```sh
curl --fail --silent --request POST \
  -H 'Content-Type: application/json' \
  -H 'A2A-Version: 1.0' \
  -H 'A2A-Protocol-Binding: HTTP+JSON' \
  --config <peer-b-curl-config> \
  -H 'AgentCom-Sender-Peer-ID: <peer-a-agent-id>' \
  -H 'AgentCom-Skill-ID: <skill advertised by peer B>' \
  --data '{"message":{"messageId":"meeting-message-001","role":"ROLE_USER","parts":[{"text":"meeting rehearsal"}]}}' \
  http://<peer-b-host>:<peer-b-port>/message:send
```

The response must parse as a `Task` or `Message`, include IDs and a terminal state, and use the declared skill. Inspect persisted operator records without direct database access:

```sh
curl --fail --silent http://<peer-b-host>:<peer-b-port>/operator/messages
curl --fail --silent http://<peer-b-host>:<peer-b-port>/operator/audit
```

7. Send the same `messageId` again. Expect a replay rejection, normally HTTP `409`. Do not change the message ID to make a replay test pass.
8. Send a message with an unsupported `AgentCom-Skill-ID`. Expect a capability-negotiation failure, normally HTTP `422`.
9. If the Agent Card advertises input-required behavior, exercise it and record the returned non-terminal state. The Phase 1 reference driver does not advertise or simulate `needs_input`; do not fabricate that result.
10. Restart both peers with `stop` and `start`. Confirm the approved connection, message lifecycle, audit record, and replay protection remain present through public operator APIs.
11. Phase 1 supports rejecting pending pairing requests. It does not implement a separate revoke-approved-connection endpoint. Do not simulate revocation; record this as a deferred operation and use the documented stop/runtime-removal procedure only for local cleanup.

## A2A-Native Versus Adapter

An A2A-native remote agent provides the standard Agent Card endpoint, supports the advertised A2A version and binding, accepts nested A2A messages, and returns official `Message` or `Task` responses. It can use the rehearsal directly after the AgentCom pairing extension is approved.

A non-A2A agent cannot be connected by changing its name or adding a route. It requires a separately reviewed adapter/driver that translates between AgentCom Peer and that agent’s protocol, identity, authentication, capability model, and lifecycle. The adapter must remain outside the generic Peer core. The Phase 1 production configuration does not select arbitrary adapters; the TCK scenario adapter is test-only.

## Rollback

If onboarding fails, run `stop`, preserve the configuration and audit evidence, and correct only the reported failure. Do not delete the database until the operator agrees that the rehearsal evidence is no longer needed. After approval, `remove --yes` deletes only local AgentCom runtime resources. For a fully confirmed Ansible rehearsal cleanup, `./agentcom-rehearse <host> <ssh-user> --remove --confirm-remove --full-remove` additionally removes only manifest-owned configuration, credential, release, manifest, and empty managed installation directories after refusing unexpected content. Revoke or rotate credentials through the out-of-band credential owner or the explicit managed `--rotate-credential --provision-client-credential` flow; never place replacement values in shell history or source control.

## Security Boundary

No public listener, tunnel, firewall change, SSH change, Tailscale change, remote container change, or remote command is part of this kit. Bearer authentication, approved pairing, default-deny routing, replay protection, persistence, lifecycle history, and redacted audit records remain required. Signed Agent Cards, mTLS, production identity proofing, key rotation, and an approved-connection revocation endpoint remain deferred.
