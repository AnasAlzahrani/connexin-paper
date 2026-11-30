from __future__ import annotations

import argparse
import json
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from agentcom_conversation import (
    DEFAULT_CONVERSATION_STORE,
    ConversationRunner,
    ConversationStore,
    build_openai_compatible_local_agent,
    format_transcript,
    validate_secret_file,
)
from agentcom_peer.constants import A2A_PROTOCOL_BINDING, A2A_PROTOCOL_VERSION, PAIRING_EXTENSION_URI


DEFAULT_CREDENTIAL_STORE = Path("~/.local/share/agentcom/credentials")
IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


def credential_path(peer_id: str, store_dir: Path = DEFAULT_CREDENTIAL_STORE) -> Path:
    if not isinstance(peer_id, str) or not IDENTITY_PATTERN.fullmatch(peer_id):
        raise ValueError("peer id must use only letters, digits, '.', '_', ':', or '-' and be 1-128 characters")
    return store_dir.expanduser() / f"{peer_id}.credential"


def read_credential(peer_id: str, store_dir: Path = DEFAULT_CREDENTIAL_STORE) -> str:
    path = credential_path(peer_id, store_dir)
    if not path.is_file():
        raise ValueError(f"client credential is unavailable for peer {peer_id}: {path}")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError("client credential file must not be readable, writable, or executable by group/other")
    secret = path.read_text(encoding="utf-8").strip()
    if not secret:
        raise ValueError("client credential file is empty")
    return secret


def _url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + path


def _require_http_url(value: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Agent Card URL must be an http or https URL")
    return parsed


def agent_card_urls(location: str) -> list[str]:
    parsed = _require_http_url(location)
    normalized_path = parsed.path.rstrip("/")
    if normalized_path in {"/.well-known/agent-card.json", "/agent-card.json"}:
        return [location]
    base_path = parsed.path.rstrip("/")
    return [
        urllib.parse.urlunparse(parsed._replace(path=base_path + "/.well-known/agent-card.json", params="", query="", fragment="")),
        urllib.parse.urlunparse(parsed._replace(path=base_path + "/agent-card.json", params="", query="", fragment="")),
    ]


def request_json(method: str, url: str, *, payload: dict | None = None, headers: dict[str, str] | None = None, timeout: float = 10.0) -> dict:
    request_headers = dict(headers or {})
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def agentcom_headers(secret: str, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {secret}",
        "A2A-Version": A2A_PROTOCOL_VERSION,
        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
    }
    headers.update(extra or {})
    return headers


def fetch_agent_card(location: str, *, timeout: float = 10.0) -> dict:
    urls = agent_card_urls(location)
    for index, url in enumerate(urls):
        try:
            return request_json("GET", url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if index == 0 and len(urls) > 1 and exc.code == 404:
                continue
            raise
    raise ValueError("Agent Card is unavailable")


def request_pairing(
    base_url: str,
    secret: str,
    *,
    sender_peer_id: str,
    sender_url: str,
    request_id: str | None = None,
    requester_client_credential: str | None = None,
    timeout: float = 10.0,
) -> dict:
    request_id = request_id or f"conn_{uuid4().hex}"
    payload = {
        "request_id": request_id,
        "requester_peer_id": sender_peer_id,
        "requester_url": sender_url,
        "extension": PAIRING_EXTENSION_URI,
    }
    if requester_client_credential:
        payload["requester_client_credential"] = requester_client_credential
    return request_json(
        "POST",
        _url(base_url, "/pairing/requests"),
        payload=payload,
        headers=agentcom_headers(secret, extra={"A2A-Extensions": PAIRING_EXTENSION_URI}),
        timeout=timeout,
    )


def send_a2a_message(
    base_url: str,
    secret: str,
    *,
    sender_peer_id: str,
    skill_id: str,
    text: str,
    timeout: float = 10.0,
) -> dict:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    message_id = f"msg_{uuid4().hex}"
    context_id = f"ctx_{uuid4().hex}"
    payload = {
        "message": {
            "messageId": message_id,
            "contextId": context_id,
            "role": "ROLE_USER",
            "parts": [{"text": text, "mediaType": "text/plain"}],
            "metadata": {
                "agentcom": {
                    "sender_peer_id": sender_peer_id,
                    "skill_id": skill_id,
                    "correlation_id": context_id,
                    "trace_id": context_id,
                    "nonce": f"nonce_{uuid4().hex}",
                    "idempotency_key": f"idem_{uuid4().hex}",
                    "timestamp": now,
                }
            },
        }
    }
    return request_json(
        "POST",
        _url(base_url, "/message:send"),
        payload=payload,
        headers=agentcom_headers(secret, extra={"AgentCom-Sender-Peer-ID": sender_peer_id, "AgentCom-Skill-ID": skill_id}),
        timeout=timeout,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom-client", description="Use protected AgentCom client credentials for authenticated A2A calls.")
    parser.add_argument("--endpoint", required=True, help="remote AgentCom Peer base URL")
    parser.add_argument("--peer-id", required=True, help="remote peer id used for protected credential lookup")
    parser.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    parser.add_argument("--timeout", type=float, default=10.0)
    subcommands = parser.add_subparsers(dest="command", required=True)

    subcommands.add_parser("card", help="retrieve the remote Agent Card")

    pair = subcommands.add_parser("pair-request", help="submit an authenticated pairing request")
    pair.add_argument("--sender-peer-id", required=True)
    pair.add_argument("--sender-url", required=True)
    pair.add_argument("--request-id")
    pair.add_argument("--requester-client-credential")

    send = subcommands.add_parser("send-message", help="send an authenticated A2A HTTP+JSON message")
    send.add_argument("--sender-peer-id", required=True)
    send.add_argument("--skill-id", required=True)
    send.add_argument("--text", required=True)

    conversation = subcommands.add_parser("conversation-run", help="run a bounded real agent-to-agent conversation")
    conversation.add_argument("--local-agent-id", required=True)
    conversation.add_argument("--remote-agent-id", required=True)
    conversation.add_argument("--skill-id", required=True)
    conversation.add_argument("--topic", required=True)
    conversation.add_argument("--max-turns", type=int, default=4)
    conversation.add_argument("--conversation-id")
    conversation.add_argument("--conversation-store", type=Path, default=DEFAULT_CONVERSATION_STORE)
    conversation.add_argument("--llm-api-key-file", type=Path, required=True)
    conversation.add_argument("--llm-base-url", default="https://api.openai.com/v1")
    conversation.add_argument("--llm-model", required=True)
    conversation.add_argument("--llm-system-instruction", default="You are an AgentCom coordinator. Propose, synthesize, and ask focused follow-up questions.")
    conversation.add_argument("--llm-timeout", type=float, default=30.0)
    conversation.add_argument("--llm-max-output-tokens", type=int, default=160)
    conversation.add_argument("--llm-max-response-chars", type=int, default=4000)
    conversation.add_argument("--total-timeout", type=float, default=180.0)
    conversation.add_argument("--max-context-chars", type=int, default=6000)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        card = fetch_agent_card(args.endpoint, timeout=args.timeout)
        if args.command == "card":
            print(json.dumps({"agent_card": card}, sort_keys=True))
            return 0
        secret = read_credential(args.peer_id, args.credential_store)
        if args.command == "pair-request":
            result = request_pairing(
                args.endpoint,
                secret,
                sender_peer_id=args.sender_peer_id,
                sender_url=args.sender_url,
                request_id=args.request_id,
                requester_client_credential=args.requester_client_credential,
                timeout=args.timeout,
            )
        elif args.command == "send-message":
            result = send_a2a_message(
                args.endpoint,
                secret,
                sender_peer_id=args.sender_peer_id,
                skill_id=args.skill_id,
                text=args.text,
                timeout=args.timeout,
            )
        elif args.command == "conversation-run":
            validate_secret_file(args.llm_api_key_file)
            local_agent = build_openai_compatible_local_agent(
                agent_id=args.local_agent_id,
                skill_id=args.skill_id,
                model=args.llm_model,
                base_url=args.llm_base_url,
                api_key_file=args.llm_api_key_file,
                system_instruction=args.llm_system_instruction,
                timeout_seconds=args.llm_timeout,
                max_output_tokens=args.llm_max_output_tokens,
                max_response_chars=args.llm_max_response_chars,
            )

            def remote_sender(text: str, conversation_id: str) -> dict:
                return send_a2a_message(
                    args.endpoint,
                    secret,
                    sender_peer_id=args.local_agent_id,
                    skill_id=args.skill_id,
                    text=text,
                    timeout=args.timeout,
                )

            runner = ConversationRunner(
                local_agent=local_agent,
                remote_sender=remote_sender,
                local_agent_id=args.local_agent_id,
                remote_agent_id=args.remote_agent_id,
                remote_skill_id=args.skill_id,
                store=ConversationStore(args.conversation_store),
                per_turn_timeout_seconds=args.timeout,
                total_timeout_seconds=args.total_timeout,
                max_context_chars=args.max_context_chars,
            )
            session = runner.run(topic=args.topic, max_turns=args.max_turns, conversation_id=args.conversation_id)
            print(format_transcript(session))
            return 0
        else:
            raise ValueError(f"unknown command: {args.command}")
        print(json.dumps(result, sort_keys=True))
        return 0
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8"))
        except Exception:
            detail = {"error": {"message": exc.reason}}
        print(f"agentcom-client: HTTP {exc.code}: {json.dumps(detail, sort_keys=True)}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"agentcom-client: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
