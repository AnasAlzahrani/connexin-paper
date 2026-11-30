from __future__ import annotations

import argparse
import json
import sys

from agentcom_peer.config import load_config, validate_config
from agentcom_peer.onboarding import (
    format_preflight,
    initialize_template,
    preflight_config,
    preflight_passes,
    remove_runtime,
    start_peer,
    status_peer,
    stop_peer,
)
from agentcom_peer.runtime import PeerRuntime
from agentcom_peer.server import record_startup_phase, serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom-peer", description="AgentCom reusable peer runtime.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "card", "serve", "validate", "preflight", "start", "status", "stop"):
        command = subcommands.add_parser(name)
        command.add_argument("--config", required=True)
    init = subcommands.add_parser("init", help="write a generic configuration template without credentials")
    init.add_argument("--config", required=True)
    init.add_argument("--node-id", required=True)
    init.add_argument("--agent-id", required=True)
    init.add_argument("--display-name", required=True)
    init.add_argument("--advertised-url", required=True)
    init.add_argument("--listen-host", default="127.0.0.1")
    init.add_argument("--listen-port", required=True, type=int)
    init.add_argument("--skill-id", required=True)
    init.add_argument("--credential-file", default="./peer.credential")
    init.add_argument("--persistence-path", default="./peer.sqlite3")
    init.add_argument("--force", action="store_true")
    remove = subcommands.add_parser("remove", help="remove only AgentCom runtime resources")
    remove.add_argument("--config", required=True)
    remove.add_argument("--yes", action="store_true", help="confirm removal of the configured runtime database and pid state")
    return parser


def main(argv: list[str] | None = None, stdout=sys.stdout, stderr=sys.stderr) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            config_path = initialize_template(
                args.config,
                node_id=args.node_id,
                agent_id=args.agent_id,
                display_name=args.display_name,
                advertised_url=args.advertised_url,
                listen_host=args.listen_host,
                listen_port=args.listen_port,
                skill_id=args.skill_id,
                credential_secret_file=args.credential_file,
                persistence_path=args.persistence_path,
                force=args.force,
            )
            print(f"[PASS] wrote configuration template: {config_path}", file=stdout)
            print("[WARNING] create the protected credential file before validate or preflight; no secret was generated", file=stdout)
            return 0
        if args.command == "remove":
            if not args.yes:
                print("agentcom-peer: remove requires --yes and deletes only the configured runtime database, WAL files, and pid state", file=stderr)
                return 2
            ok, message = remove_runtime(args.config)
            print(message, file=stdout if ok else stderr)
            return 0 if ok else 1
        config = load_config(args.config)
        if args.command == "serve":
            record_startup_phase("CONFIG_LOADED")
        if args.command == "doctor":
            runtime = PeerRuntime(config)
            print(json.dumps(runtime.doctor(), indent=2, sort_keys=True), file=stdout)
            return 0
        if args.command == "card":
            runtime = PeerRuntime(config)
            print(json.dumps(runtime.card(), indent=2, sort_keys=True), file=stdout)
            return 0
        if args.command == "validate":
            config = validate_config(args.config)
            print(f"[PASS] configuration valid for node_id={config.node_id}, agent_id={config.agent_id}", file=stdout)
            return 0
        if args.command == "preflight":
            checks = preflight_config(args.config)
            print(format_preflight(checks), file=stdout)
            return 0 if preflight_passes(checks) else 1
        if args.command == "start":
            ok, message = start_peer(args.config)
            print(message, file=stdout if ok else stderr)
            return 0 if ok else 1
        if args.command == "status":
            status, message = status_peer(args.config)
            print(f"[{status}] {message}", file=stdout)
            return 0 if status != "FAIL" else 1
        if args.command == "stop":
            ok, message = stop_peer(args.config)
            print(message, file=stdout if ok else stderr)
            return 0 if ok else 1
        if args.command == "serve":
            serve(config)
            return 0
    except Exception as exc:
        print(f"agentcom-peer: {exc}", file=stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
