# Agent Communication MVP

Agent Communication MVP is a neutral local vertical slice for a three-agent workflow:

```text
Web UI -> Coordinator -> Analytics -> Reviewer -> Coordinator -> Web UI
```

It uses Python 3.12, FastAPI, SQLite WAL, simple HTML/CSS/JavaScript, and Server-Sent Events. The data is synthetic only.

## Local Verification

```sh
python3 -m unittest discover -s tests
python3 -m compileall agents connectors platform router sdk shared tests
python3 -m json.tool contracts/task.v1.json >/dev/null
python3 -m json.tool contracts/message.v1.json >/dev/null
python3 -m json.tool contracts/notification.v1.json >/dev/null
docker compose -f compose.agent-communication-mvp.yaml config >/dev/null
```

The Compose file is uniquely named and must not be started unless explicitly approved. Its published port is bound to `127.0.0.1`.

## Run Locally

After installing pinned dependencies in a local virtual environment:

```sh
uvicorn platform.app.main:app --host 127.0.0.1 --port 18081
```

## Terminal Operator Interface

With the local backend healthy on `127.0.0.1:18081`, launch the standalone terminal interface:

```sh
./agentcom
```

`agentcom` is a separate client process. It uses only documented local HTTP/SSE APIs, does not read the SQLite database directly, does not start tunnels, and does not require a browser or active Codex session.

No containers, public exposure, arbitrary shell tool, Docker socket, clinical data, or external services are required.

## AgentCom Peer Onboarding

The generic Peer onboarding workflow is documented in `docs/STANDARD_REMOTE_ONBOARDING.md`. It uses the standalone `agentcom-peer` executable and configuration-only identity, skill, endpoint, credential-file, pairing-policy, and persistence settings. The onboarding commands are local and do not deploy or contact remote infrastructure.

The generic Ansible rehearsal deployment kit is documented in `automation/ansible/README.md`. Its `./agentcom-rehearse <host> <ssh-user>` wrapper uses a pinned local release archive, verifies it before and after transfer, and requires explicit start approval. This repository does not run the rehearsal automatically.

## Host-Side Installer

`install.sh` is the MVP host-side bootstrap for a future one-line AgentCom install. It is intentionally small: it downloads or copies a pinned release archive, verifies its SHA-256 before extraction, then invokes `agentcom_installer.py` from the verified payload.

Current public install form:

```sh
curl -fsSL http://100.77.94.95:18140/install.sh | bash
```

After installation, run:

```sh
agentcom --version
agentcom status
agentcom update --check
agentcom web
```

`agentcom status` prints a concise operator summary: installed release, local Agent identity, Peer health, Rooms, connected Agents, active Tasks, and the default Web launch command. `agentcom web` binds to `127.0.0.1:3000` by default; AgentCom does not expose the Web UI on Tailscale, public interfaces, or `0.0.0.0` unless the operator explicitly chooses a different bind host.

Auditable local form:

```sh
curl -fsSL <trusted-url>/install.sh -o agentcom-install.sh
less agentcom-install.sh
AGENTCOM_RELEASE_URL=<trusted-release-url> \
AGENTCOM_RELEASE_SHA256=<sha256> \
bash agentcom-install.sh --check ...
```

For the MVP, the preferred unknown-host flow is controller-assisted pairing:

```sh
AGENTCOM_RELEASE_URL=<trusted-release-url> \
AGENTCOM_RELEASE_SHA256=<sha256> \
AGENTCOM_PAIRING_URL=https://<controller-host>:<port> \
AGENTCOM_PAIRING_CA_SHA256=<pinned-controller-cert-sha256> \
curl -fsSL <trusted-bootstrap-url>/install.sh | bash
```

Before accepting new hosts, the trusted operator starts the foreground AgentCom operator console:

```sh
./agentcom operator
```

The command reads non-secret controller paths from `~/.config/agentcom/controller.json` when present, including the pairing state file, controller client-credential store, and protected NetBird API token file path. Secret values are not stored in that profile.

After the bootstrap starts, the host owner enters identity and provider choices in the AgentCom setup prompts. If a usable existing Tailscale connection is detected, the installer offers to reuse it by default. Reuse does not install, reauthenticate, reconfigure, or remove Tailscale; AgentCom only consumes the detected address for its own listen and advertised endpoint. NetBird remains available as an explicit optional provider when a host needs it.

The installer creates a non-secret pairing request with a high-entropy request id, a host-held bearer secret, a short human pairing code, and an expiration. The operator console automatically displays incoming pending requests, prioritizing the human-facing Agent name, capability, requested network, and pairing code. Only an explicit `y` or `Y` approves; Enter, `n`, EOF, and invalid input do not approve. Provisioned AgentCom authentication and any one-off NetBird setup credential are delivered only after approval over the pinned HTTPS pairing channel. The lower-level `agentcom-pairing list`, `inspect`, `approve`, and `reject` commands remain available for recovery and advanced operation.

The default interactive identity flow asks for human-facing data:

```text
Agent name:
What does this Agent do?
Capabilities / skills:
Advanced configuration? [y/N]
```

When advanced configuration is skipped, AgentCom derives valid internal `node_id`, `agent_id`, and `skill_id` values automatically and persists them in the managed configuration. Human-facing display names and capability descriptions can contain spaces, punctuation, and Unicode. Advanced users can inspect or edit the generated identifiers, and existing explicit CLI flags such as `--node-id`, `--agent-id`, and `--skill-id` remain supported for automation.

First-run onboarding distinguishes a normal AgentCom-managed Agent from an existing external Agent path. Managed Agents can configure an OpenAI-compatible runtime locally without echoing the API key. Existing external Agents can be introduced through supported Agent Cards/adapters as they become available; AgentCom imports only truthful non-secret identity, endpoint, and capability metadata.

## Agent UX

The product-level `agentcom` command exposes the normal Agent workflow above the existing Peer/A2A APIs:

```sh
./agentcom --version
./agentcom status
./agentcom discover --add-card http://<agent-endpoint>/.well-known/agent-card.json
./agentcom discover --online
./agentcom connect "<Agent name>"
./agentcom connections
./agentcom llm setup
./agentcom room create --name "Clinical Research"
./agentcom room open "Clinical Research"
./agentcom web
./agentcom update --check
```

`discover` stores non-secret known-Agent metadata in a protected local registry and displays Agents by human name and capability. `connect` resolves the Agent Card endpoint, skill id, protected credential lookup, and local Peer identity internally, so normal users do not type raw endpoint, peer, sender, or skill identifiers. `connections` renders incoming Agent-to-Agent requests from the local Peer and only an explicit `y` or `Y` approves.

`llm setup` provides the simplified OpenRouter path: the operator selects OpenRouter, enters the API key through hidden input, and chooses a model such as `openai/gpt-4o-mini`; AgentCom stores the key in the managed credential directory with mode `0600` and writes only non-secret provider configuration.

`room` introduces the MVP multi-Agent room state: rooms, independent invitations, join/reject decisions, messages, task assignment, task status, task results, and explicit stop state. Room state is non-secret JSON with mode `0600`. It is intentionally above transport: direct, Tailscale, and NetBird remain network providers, not room semantics.

`room open` starts the terminal-native Room view. It resolves Rooms by human name, renders members, invitations, messages, and tasks from the protected Room state, polls for updates, and accepts `/agents`, `/invite`, `/message`, `/task`, `/status`, `/leave`, `/stop`, and `/help`. Text without a slash is recorded as a Room message. `/stop` requires an explicit `y` or `Y` and only stops the Room state; it does not stop peers, networks, credentials, or history.

The pairing controller keeps long-lived NetBird API credentials controller-side only. The unknown host never receives the NetBird API token, another peer's bearer credential, or controller credentials. Agent backend configuration is separate from identity; the installer can prompt for an optional backend with `--prompt-agent-backend`. OpenAI-compatible LLM keys can be entered locally without echo and are not sent through pairing. The older protected-file handoff remains available for controlled local rehearsals.
