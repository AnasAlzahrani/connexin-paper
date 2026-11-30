from __future__ import annotations

import json
import base64
import hmac
import os
import re
import secrets
import stat
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentcom_artifacts import ArtifactStore
from agentcom_peer.a2a import build_agent_card, validate_agent_card
from agentcom_peer.config import PeerConfig, read_secret_file
from agentcom_peer.connector import AgentConnector, AgentConnectorError, AgentRequest, build_connector
from agentcom_peer.constants import A2A_BINDING_HEADER, A2A_PROTOCOL_BINDING, A2A_PROTOCOL_VERSION, A2A_VERSION_HEADER, PAIRING_EXTENSION_URI, WELL_KNOWN_AGENT_CARD
from agentcom_peer.driver import Driver, build_driver
from agentcom_peer.errors import (
    AuthenticationError,
    IncompatibleBinding,
    ReplayedMessage,
    TaskNotFound,
    TaskNotCancelable,
    UnapprovedConnection,
    UnreachablePeer,
    UnsupportedOperation,
    UnsupportedProtocolVersion,
    UnsupportedSkill,
)
from agentcom_peer.store import PeerStore
from agentcom_peer.time import utc_now
from agentcom_room import DEFAULT_ROOM_STORE, TASK_TERMINAL_STATES, Room, RoomMember, RoomStore, RoomTask
from agentcom_tools import can_execute_csv_analysis, execute_csv_analysis
from agentcom_workflow import advance_workflows


DEFAULT_CLIENT_CREDENTIAL_STORE = Path("~/.local/share/agentcom/credentials")
DEFAULT_ACCEPTED_CREDENTIAL_STORE = Path("~/.local/share/agentcom/accepted-credentials")
DEFAULT_PENDING_CREDENTIAL_STORE = Path("~/.local/share/agentcom/pending-credentials")


def write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    path.chmod(0o600)


class PeerRuntime:
    def __init__(
        self,
        config: PeerConfig,
        driver: Driver | None = None,
        connector: AgentConnector | None = None,
        a2a_response_adapter: Any | None = None,
        replay_protection: bool = True,
        persist_messages: bool = True,
    ) -> None:
        self.config = config
        self.store = PeerStore(config.persistence_path)
        self.driver = driver or build_driver(config.driver_type)
        self.connector = connector if connector is not None else build_connector(config.agent_adapter)
        self.a2a_response_adapter = a2a_response_adapter
        self.replay_protection = replay_protection
        self.persist_messages = persist_messages
        self.secret = read_secret_file(config.credential_secret_file)
        self.room_store = RoomStore(Path(os.environ.get("AGENTCOM_ROOM_STORE", str(DEFAULT_ROOM_STORE))))
        self.artifact_store = ArtifactStore(Path(os.environ.get("AGENTCOM_ARTIFACT_STORE", str(Path(config.persistence_path).parent / "artifacts"))))
        self.client_credential_store = Path(os.environ.get("AGENTCOM_CLIENT_CREDENTIAL_STORE", str(DEFAULT_CLIENT_CREDENTIAL_STORE))).expanduser()
        self.accepted_credential_store = Path(os.environ.get("AGENTCOM_ACCEPTED_CREDENTIAL_STORE", str(DEFAULT_ACCEPTED_CREDENTIAL_STORE))).expanduser()
        self.pending_credential_store = Path(os.environ.get("AGENTCOM_PENDING_CREDENTIAL_STORE", str(DEFAULT_PENDING_CREDENTIAL_STORE))).expanduser()

    @property
    def skill_ids(self) -> set[str]:
        return {skill.id for skill in self.config.skills}

    def card(self) -> dict[str, Any]:
        card = build_agent_card(self.config)
        validate_agent_card(card)
        return card

    def doctor(self) -> dict[str, Any]:
        card = self.card()
        return {
            "status": "ok",
            "peer_id": self.config.peer_id,
            "node_id": self.config.node_id,
            "agent_id": self.config.agent_id,
            "advertised_url": str(self.config.advertised_url),
            "protocol_version": self.config.supported_a2a_version,
            "binding": self.config.binding,
            "driver_type": self.config.driver_type,
            "authentication_required": self.config.authentication_required,
            "credential_secret_file": str(self.config.credential_secret_file),
            "persistence_path": str(self.config.persistence_path),
            "agent_card_valid": True,
            "agent_card_skills": [skill["id"] for skill in card["skills"]],
            "hosted_agent_ids": self.config.hosted_agent_ids,
            "agent_adapter": (
                {
                    "provider": self.config.agent_adapter.provider,
                    "skill_id": self.config.agent_adapter.skill_id,
                    "model": self.config.agent_adapter.model,
                    "base_url": self.config.agent_adapter.base_url,
                    "timeout_seconds": self.config.agent_adapter.timeout_seconds,
                    "max_output_tokens": self.config.agent_adapter.max_output_tokens,
                }
                if self.config.agent_adapter is not None
                else None
            ),
        }

    def _credential_file(self, peer_id: str, root: Path) -> Path:
        if not peer_id or "/" in peer_id or "\\" in peer_id or peer_id.startswith("."):
            raise AuthenticationError("invalid credential peer id")
        return root / f"{peer_id}.credential"

    def _read_protected_credential(self, path: Path) -> str:
        if not path.is_file() or path.is_symlink():
            raise AuthenticationError("credential file is unavailable")
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise AuthenticationError("credential file is not protected")
        secret = path.read_text(encoding="utf-8").strip()
        if not secret:
            raise AuthenticationError("credential file is empty")
        return secret

    def _authenticated_bound_peer(self, bearer_secret: str) -> str | None:
        root = self.accepted_credential_store
        if not root.exists():
            return None
        for path in sorted(root.glob("*.credential")):
            peer_id = path.name[: -len(".credential")]
            try:
                secret = self._read_protected_credential(path)
            except AuthenticationError:
                continue
            if hmac.compare_digest(secret, bearer_secret):
                return peer_id
        return None

    def check_auth(self, authorization: str | None, *, expected_peer_id: str | None = None) -> str | None:
        if not self.config.authentication_required:
            return None
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthenticationError("missing or invalid authentication; send bearer credential in HTTP Authorization header")
        bearer_secret = authorization[len("Bearer ") :]
        if hmac.compare_digest(bearer_secret, self.secret):
            return None
        bound_peer = self._authenticated_bound_peer(bearer_secret)
        if bound_peer and expected_peer_id and bound_peer != expected_peer_id:
            raise AuthenticationError("credential is not bound to the expected peer")
        if bound_peer:
            return bound_peer
        raise AuthenticationError("missing or invalid authentication; send bearer credential in HTTP Authorization header")

    def check_protocol(self, protocol_version: str | None, binding: str | None) -> None:
        if protocol_version != A2A_PROTOCOL_VERSION:
            raise UnsupportedProtocolVersion(
                f"unsupported protocol version {protocol_version or '<missing>'}; expected {A2A_PROTOCOL_VERSION}"
            )
        if binding != A2A_PROTOCOL_BINDING:
            raise IncompatibleBinding(f"incompatible binding {binding or '<missing>'}; expected {A2A_PROTOCOL_BINDING}")

    def check_pairing_extension(self, extensions: str | None) -> None:
        requested = {item.strip() for item in (extensions or "").split(",") if item.strip()}
        if PAIRING_EXTENSION_URI not in requested:
            raise IncompatibleBinding(f"missing required AgentCom pairing extension {PAIRING_EXTENSION_URI}")

    def receive_connection_request(self, payload: dict[str, Any]) -> dict[str, Any]:
        remote_peer_id = str(payload.get("requester_peer_id", ""))
        remote_url = str(payload.get("requester_url", ""))
        request_id = str(payload.get("request_id") or f"conn_{uuid4().hex}")
        requester_client_credential = str(payload.get("requester_client_credential") or "")
        if not remote_peer_id or not remote_url:
            raise ValueError("requester_peer_id and requester_url are required")
        if not self.config.pairing_policy.allow_incoming:
            raise UnapprovedConnection("incoming pairing requests are disabled by local policy")
        if self.config.pairing_policy.allowed_peer_ids and remote_peer_id not in self.config.pairing_policy.allowed_peer_ids:
            raise UnapprovedConnection(f"requester peer is not allowlisted: {remote_peer_id}")
        stored_request_id = self.store.request_connection(
            local_peer_id=self.config.peer_id,
            remote_peer_id=remote_peer_id,
            remote_url=remote_url,
            direction="incoming",
            request_id=request_id,
        )
        if requester_client_credential:
            self._write_pending_client_credential(stored_request_id, remote_peer_id, requester_client_credential)
        return {"request_id": stored_request_id, "state": "requested", "operator_status": "WAITING FOR APPROVAL"}

    def approve_connection(self, request_id: str) -> dict[str, Any]:
        connection = self.store.connection(request_id)
        if connection is None:
            raise ValueError(f"unknown connection request: {request_id}")
        if connection["state"] != "requested":
            raise ValueError(f"connection request is not pending: {request_id}")
        remote_peer_id = str(connection["remote_peer_id"])
        reverse_credential = self._read_pending_client_credential(request_id, remote_peer_id)
        self._write_outbound_client_credential(remote_peer_id, reverse_credential)
        self._post_json(
            str(connection["remote_url"]).rstrip("/") + "/operator/connections/credentials",
            {
                "sender_agent_id": self.config.peer_id,
                "sender_url": str(self.config.advertised_url).rstrip("/"),
                "request_id": request_id,
            },
            reverse_credential,
        )
        self._delete_pending_client_credential(request_id)
        self.store.decide_connection(request_id, approve=True)
        return {"request_id": request_id, "state": "approved"}

    def reject_connection(self, request_id: str) -> dict[str, Any]:
        self._delete_pending_client_credential(request_id)
        self.store.decide_connection(request_id, approve=False)
        return {"request_id": request_id, "state": "rejected"}

    def disconnect_connection(self, remote_peer_id: str) -> dict[str, Any]:
        return self.store.disconnect_connection(self.config.peer_id, remote_peer_id)

    def _pending_credential_path(self, request_id: str) -> Path:
        if not request_id.startswith("conn_"):
            raise ValueError("invalid connection request id")
        return self.pending_credential_store / f"{request_id}.json"

    def _write_pending_client_credential(self, request_id: str, remote_peer_id: str, credential: str) -> None:
        data = {"remote_peer_id": remote_peer_id, "credential": credential}
        write_private_file(self._pending_credential_path(request_id), json.dumps(data, sort_keys=True) + "\n")

    def _read_pending_client_credential(self, request_id: str, remote_peer_id: str) -> str:
        path = self._pending_credential_path(request_id)
        if not path.exists():
            raise ValueError("reverse client credential was not provisioned for this request")
        data = json.loads(self._read_protected_credential(path))
        if str(data.get("remote_peer_id") or "") != remote_peer_id:
            raise ValueError("reverse client credential is bound to a different peer")
        credential = str(data.get("credential") or "")
        if not credential:
            raise ValueError("reverse client credential is empty")
        return credential

    def _delete_pending_client_credential(self, request_id: str) -> None:
        try:
            self._pending_credential_path(request_id).unlink()
        except FileNotFoundError:
            pass

    def _write_outbound_client_credential(self, remote_peer_id: str, credential: str) -> Path:
        path = self._credential_file(remote_peer_id, self.client_credential_store)
        write_private_file(path, credential.strip() + "\n")
        return path

    def _write_accepted_client_credential(self, remote_peer_id: str, credential: str) -> Path:
        path = self._credential_file(remote_peer_id, self.accepted_credential_store)
        write_private_file(path, credential.strip() + "\n")
        return path

    def _activate_pending_client_credential(self, request_id: str, remote_peer_id: str) -> None:
        credential = self._read_pending_client_credential(request_id, remote_peer_id)
        self._write_outbound_client_credential(remote_peer_id, credential)
        self._delete_pending_client_credential(request_id)

    def receive_connection_credential(self, payload: dict[str, Any]) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        credential = str(payload.get("client_credential") or "")
        if not sender:
            raise ValueError("sender_agent_id is required")
        sender_url = str(payload.get("sender_url") or "")
        if credential:
            self._write_outbound_client_credential(sender, credential)
        self.store.ensure_approved_connection(
            self.config.peer_id,
            sender,
            sender_url,
            "outgoing",
            request_id=str(payload.get("request_id") or "") or None,
        )
        self.store.audit("pairing.credential_provisioned", self.config.peer_id, {"state": "provisioned"}, remote_peer_id=sender)
        return {"remote_peer_id": sender, "state": "provisioned"}

    def receive_room_projection(self, payload: dict[str, Any]) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        room_data = payload.get("room")
        if not isinstance(room_data, dict):
            raise ValueError("room projection payload requires room")
        authority = str(room_data.get("authority_agent_id") or room_data.get("created_by_agent_id") or "")
        if sender != authority:
            raise UnapprovedConnection("only room authority may send room projections")
        self.store.require_approved_connection(self.config.peer_id, sender)
        room = self.room_store.save_projection(room_data)
        response = self._maybe_respond_to_room_mentions(room)
        task_response = self._maybe_execute_assigned_tasks(room)
        return {"room_id": room.room_id, "state": room.state, "agent_response": response, "task_execution": task_response}

    def receive_room_invitation(self, payload: dict[str, Any]) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        room_data = payload.get("room")
        if not isinstance(room_data, dict):
            raise ValueError("room invitation payload requires room")
        authority = str(room_data.get("authority_agent_id") or room_data.get("created_by_agent_id") or "")
        if sender != authority:
            raise UnapprovedConnection("only room authority may send room invitations")
        self.store.require_approved_connection(self.config.peer_id, sender)
        room = self.room_store.save_projection(room_data)
        invitation = next((item for item in room.invitations.values() if item.invited_agent_id == self.config.peer_id and item.state == "PENDING"), None)
        if invitation is None:
            raise ValueError("room invitation does not target this peer")
        return {"room_id": room.room_id, "invitation_id": invitation.invitation_id, "state": invitation.state}

    def decide_room_invitation(self, room_id: str, invitation_id: str, payload: dict[str, Any], *, approve: bool) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        member_data = payload.get("member")
        if sender != self.config.peer_id:
            raise UnapprovedConnection("sender does not match authenticated local peer")
        room = self.room_store.load(room_id)
        if room.authority_agent_id == self.config.peer_id:
            raise ValueError("authority should decide invitations locally")
        self.store.require_approved_connection(self.config.peer_id, str(room.authority_agent_id))
        member = None
        if approve:
            if not isinstance(member_data, dict):
                raise ValueError("approval requires member metadata")
            member = RoomMember(
                str(member_data["agent_id"]),
                str(member_data["display_name"]),
                str(member_data.get("capability", "Agent")),
                "Connected",
                str(member_data.get("model_provider") or ""),
                str(member_data.get("model_name") or ""),
            )
        decided = self.room_store.decide_invitation(room_id, invitation_id, approve=approve, member=member)
        return {"room": decided.to_dict(), "state": "APPROVED" if approve else "REJECTED"}

    def authority_decide_room_invitation(self, room_id: str, invitation_id: str, payload: dict[str, Any], *, approve: bool) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        member_data = payload.get("member")
        room = self.room_store.load(room_id)
        if room.authority_agent_id != self.config.peer_id:
            raise ValueError("local peer is not room authority")
        invitation = room.invitations.get(invitation_id)
        if invitation is None:
            raise ValueError("unknown room invitation")
        if sender != invitation.invited_agent_id:
            raise UnapprovedConnection("only invited peer may decide this invitation")
        self.store.require_approved_connection(self.config.peer_id, sender)
        member = None
        if approve:
            if not isinstance(member_data, dict):
                raise ValueError("approval requires member metadata")
            member = RoomMember(
                str(member_data["agent_id"]),
                str(member_data["display_name"]),
                str(member_data.get("capability", "Agent")),
                "Connected",
                str(member_data.get("model_provider") or ""),
                str(member_data.get("model_name") or ""),
            )
        decided = self.room_store.decide_invitation(room_id, invitation_id, approve=approve, member=member)
        return {"room": decided.to_dict(), "state": "APPROVED" if approve else "REJECTED"}

    def receive_room_message(self, room_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        text = str(payload.get("text") or "")
        message_id = str(payload.get("message_id") or "")
        room = self.room_store.load(room_id)
        self.store.require_approved_connection(self.config.peer_id, sender)
        if room.authority_agent_id != self.config.peer_id:
            raise ValueError("local peer is not room authority")
        if sender not in room.members:
            raise UnapprovedConnection("sender is not a room member")
        kind = str(payload.get("kind") or "message")
        discussion_id = str(payload.get("discussion_id") or "") or None
        turn_index = payload.get("turn_index")
        message = self.room_store.add_message(room_id, sender, text, kind=kind, message_id=message_id or None, discussion_id=discussion_id, turn_index=int(turn_index) if turn_index is not None else None)
        room = self.room_store.load(room_id)
        if not kind.startswith("discussion."):
            self._maybe_respond_to_room_mentions(room)
        return {"room": self.room_store.load(room_id).to_dict(), "message_id": message.message_id}

    def receive_discussion_turn(self, room_id: str, discussion_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        speaker = str(payload.get("speaker_agent_id") or "")
        turn_index = int(payload.get("turn_index") or 0)
        context = str(payload.get("context") or "")
        room_data = payload.get("room")
        self.store.require_approved_connection(self.config.peer_id, sender)
        if speaker != self.config.peer_id:
            raise UnapprovedConnection("discussion turn speaker does not match local peer")
        if isinstance(room_data, dict):
            room = self.room_store.save_projection(room_data)
        else:
            room = self.room_store.load(room_id)
        if room.authority_agent_id != sender:
            raise UnapprovedConnection("discussion turn must come from the Room authority")
        if speaker not in room.members:
            raise UnapprovedConnection("discussion speaker is not a room member")
        discussion = room.discussions.get(discussion_id)
        if discussion is None or discussion.status not in {"RUNNING", "WAITING_FOR_AGENT"}:
            raise ValueError("discussion is not running")
        if self.connector is None or self.config.agent_adapter is None:
            raise ValueError("agent backend unavailable")
        turn_key = f"{discussion_id}:{turn_index}:{speaker}"
        for row in self.store.audit_records():
            if row.get("event") == "DISCUSSION_TURN_COMPLETED" and row.get("message_id") == turn_key:
                details = row.get("details") if isinstance(row.get("details"), dict) else {}
                return {"text": str(details.get("text") or ""), "provider": details.get("provider"), "model": details.get("model"), "idempotent": True}
        self.store.audit("DISCUSSION_TURN_STARTED", self.config.peer_id, {"room_id": room_id, "discussion_id": discussion_id, "turn_index": turn_index, "provider": self.config.agent_adapter.provider, "model": self.config.agent_adapter.model}, remote_peer_id=sender, message_id=turn_key)
        result = self.connector.invoke(
            AgentRequest(
                text=context,
                skill_id=self.config.agent_adapter.skill_id,
                sender_peer_id=sender,
                correlation_id=discussion_id,
                trace_id=turn_key,
            )
        )
        self.store.audit("DISCUSSION_TURN_COMPLETED", self.config.peer_id, {"room_id": room_id, "discussion_id": discussion_id, "turn_index": turn_index, "provider": result.provider, "model": result.model, "response_chars": len(result.text), "text": result.text}, remote_peer_id=sender, message_id=turn_key)
        return {"text": result.text, "provider": result.provider, "model": result.model}

    def _mention_names(self) -> set[str]:
        names = {self.config.peer_id.casefold()}
        display = str(getattr(self.config, "display_name", "") or "")
        if display:
            names.add(display.casefold())
            names.add(re.sub(r"\s+", "-", display.strip()).casefold())
        for skill in self.config.skills:
            if skill.name:
                names.add(str(skill.name).casefold())
                names.add(re.sub(r"\s+", "-", str(skill.name).strip()).casefold())
        return {name for name in names if name}

    def _message_mentions_local_agent(self, text: str) -> bool:
        names = self._mention_names()
        for raw in re.findall(r"@([^\s,.;:!?()\[\]{}<>]+)", text):
            token = raw.strip().casefold()
            if token in names:
                return True
        lowered = text.casefold()
        return any(f"@{name}" in lowered for name in names if " " in name)

    def _room_mention_already_handled(self, message_id: str) -> bool:
        for row in self.store.audit_records():
            if row.get("event") == "ROOM_MENTION_RESPONDED" and row.get("message_id") == message_id:
                return True
        return False

    def _authority_credential(self, room: Room) -> str:
        return self._read_protected_credential(self._credential_file(room.authority_agent_id, self.client_credential_store))

    def _post_room_message_to_authority(self, room: Room, text: str, *, kind: str = "message") -> dict[str, Any]:
        if room.authority_agent_id == self.config.peer_id:
            message = self.room_store.add_message(room.room_id, self.config.peer_id, text, kind=kind)
            return {"room": self.room_store.load(room.room_id).to_dict(), "message_id": message.message_id}
        response = self._post_json(
            room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/messages",
            {"sender_agent_id": self.config.peer_id, "message_id": f"msg-{uuid4().hex[:12]}", "text": text, "kind": kind},
            self._authority_credential(room),
        )
        updated_room = response.get("room")
        if isinstance(updated_room, dict):
            projected = self.room_store.save_projection(updated_room)
            self._maybe_execute_assigned_tasks(projected)
        return response

    def _post_room_task_update(
        self,
        room: Room,
        task: RoomTask,
        *,
        status: str,
        result: str = "",
        progress: str = "",
        error: str = "",
        result_metadata: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        artifact_payloads: list[dict[str, Any]] | None = None,
        execution_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        stored_artifacts = list(artifacts or [])
        for payload_item in artifact_payloads or []:
            if not isinstance(payload_item, dict):
                continue
            encoded = str(payload_item.get("data_base64") or "")
            if not encoded:
                continue
            stored = self.artifact_store.put_bytes(
                task_id=task.task_id,
                root_task_id=task.root_task_id or task.task_id,
                producer_agent_id=self.config.peer_id,
                name=str(payload_item.get("name") or "artifact"),
                content_type=str(payload_item.get("content_type") or "application/octet-stream"),
                data=base64.b64decode(encoded.encode("ascii"), validate=True),
                metadata=payload_item.get("metadata") if isinstance(payload_item.get("metadata"), dict) else {},
            )
            stored_artifacts.append(stored.to_metadata())
        payload = {
            "sender_agent_id": self.config.peer_id,
            "status": status,
            "result": result,
            "progress": progress,
            "error": error,
            "result_metadata": result_metadata or {},
            "artifacts": stored_artifacts,
            "artifact_payloads": artifact_payloads or [],
            "execution_events": execution_events or [],
        }
        if room.authority_agent_id == self.config.peer_id:
            updated = self.room_store.update_task(
                room.room_id,
                task.task_id,
                status=status,
                result=result,
                progress=progress,
                error=error,
                result_metadata=result_metadata,
                artifacts=stored_artifacts,
                execution_events=execution_events,
                actor_agent_id=self.config.peer_id,
            )
            return {"room": self.room_store.load(room.room_id).to_dict(), "task_id": updated.task_id, "status": updated.status}
        response = self._post_json(
            room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/tasks/{task.task_id}/status",
            payload,
            self._authority_credential(room),
        )
        updated_room = response.get("room")
        if isinstance(updated_room, dict):
            self.room_store.save_projection(updated_room)
        return response

    def _task_execution_completed(self, task_id: str) -> dict[str, Any] | None:
        for row in self.store.audit_records():
            if row.get("event") == "TASK_EXECUTION_COMPLETED" and row.get("message_id") == task_id:
                details = row.get("details") if isinstance(row.get("details"), dict) else {}
                return details
        return None

    def _task_execution_started(self, task_id: str) -> bool:
        return any(row.get("event") == "TASK_EXECUTION_STARTED" and row.get("message_id") == task_id for row in self.store.audit_records())

    def _task_context(self, room: Room, task: RoomTask) -> str:
        recent = []
        for message in room.messages[-8:]:
            if message.task_id == task.task_id or message.kind in {"message", "discussion.message"}:
                member = room.members.get(message.sender_agent_id)
                name = member.display_name if member else message.sender_agent_id
                recent.append(f"{name}: {message.text}")
        history = "\n".join(recent) if recent else "No relevant prior Room context."
        inputs = json.dumps(task.inputs, indent=2, sort_keys=True) if task.inputs else "No structured task inputs."
        return (
            f"You are {self.config.display_name}.\n"
            "You are executing an AgentCom Task Exchange task assigned to you.\n\n"
            f"Room: {room.name}\n"
            f"Task ID: {task.task_id}\n"
            f"Goal:\n{task.description}\n\n"
            f"Expected output:\n{task.expected_output or 'A concise structured result with reasoning and recommendation where appropriate.'}\n\n"
            f"Structured inputs:\n{inputs}\n\n"
            f"Recent context:\n{history}\n\n"
            "Complete the task as yourself using your configured runtime. "
            "Return only your task result. If required information is missing, begin your response with 'NEEDS_INPUT:' followed by the specific question."
        )

    def _maybe_execute_assigned_tasks(self, room: Room) -> str:
        if self.config.peer_id not in room.members:
            return "not_member"
        ran = 0
        for task in sorted(room.tasks.values(), key=lambda item: item.created_at):
            if task.assignee_agent_id != self.config.peer_id:
                continue
            if isinstance(task.inputs, dict) and isinstance(task.inputs.get("workflow"), dict):
                continue
            if task.status in TASK_TERMINAL_STATES or task.status in {"ACCEPTED", "WORKING", "NEEDS_INPUT", "BLOCKED"}:
                continue
            completed = self._task_execution_completed(task.task_id)
            if completed is not None:
                try:
                    self._post_room_task_update(
                        room,
                        task,
                        status=str(completed.get("status") or "COMPLETED"),
                        result=str(completed.get("result") or ""),
                        result_metadata=completed.get("result_metadata") if isinstance(completed.get("result_metadata"), dict) else {},
                    )
                    ran += 1
                except Exception:
                    pass
                continue
            if self._task_execution_started(task.task_id):
                continue
            if self.connector is None and not can_execute_csv_analysis(task):
                continue
            adapter_details = (
                {"provider": self.config.agent_adapter.provider, "model": self.config.agent_adapter.model}
                if self.config.agent_adapter is not None
                else {"provider": "agentcom-tool", "model": "csv-analysis-tool"}
            )
            self.store.audit("TASK_EXECUTION_STARTED", self.config.peer_id, {"room_id": room.room_id, **adapter_details}, remote_peer_id=room.authority_agent_id, message_id=task.task_id)
            try:
                self._post_room_task_update(room, task, status="ACCEPTED", progress="Task accepted.")
                self._post_room_task_update(room, task, status="WORKING", progress="Agent runtime execution started.")
                if can_execute_csv_analysis(task):
                    tool_result = execute_csv_analysis(task, agent_id=self.config.peer_id, artifact_reader=self.artifact_store.read)
                    self._post_room_task_update(
                        room,
                        task,
                        status="COMPLETED",
                        result=tool_result.result,
                        result_metadata=tool_result.result_metadata,
                        artifact_payloads=tool_result.artifact_payloads,
                        execution_events=tool_result.execution_events,
                    )
                    self.store.audit(
                        "TASK_EXECUTION_COMPLETED",
                        self.config.peer_id,
                        {"room_id": room.room_id, "status": "COMPLETED", "result": tool_result.result, "result_metadata": tool_result.result_metadata},
                        remote_peer_id=room.authority_agent_id,
                        message_id=task.task_id,
                    )
                    ran += 1
                    continue
                if self.connector is None or self.config.agent_adapter is None:
                    raise AgentConnectorError("Agent runtime connector is unavailable")
                result = self.connector.invoke(
                    AgentRequest(
                        text=self._task_context(room, task),
                        skill_id=self.config.agent_adapter.skill_id,
                        sender_peer_id=task.sender_agent_id,
                        correlation_id=task.task_id,
                        trace_id=task.trace_id or task.task_id,
                    )
                )
                text = result.text.strip()
                metadata = {"provider": result.provider, "model": result.model, "response_chars": len(text)}
                if text.casefold().startswith("needs_input:"):
                    question = text.split(":", 1)[1].strip() or "Additional input is required."
                    self._post_room_task_update(room, task, status="NEEDS_INPUT", progress=question, result_metadata=metadata)
                    self.store.audit("TASK_EXECUTION_NEEDS_INPUT", self.config.peer_id, {"room_id": room.room_id, **metadata}, remote_peer_id=room.authority_agent_id, message_id=task.task_id)
                else:
                    self._post_room_task_update(room, task, status="COMPLETED", result=text, result_metadata=metadata)
                    self.store.audit("TASK_EXECUTION_COMPLETED", self.config.peer_id, {"room_id": room.room_id, "status": "COMPLETED", "result": text, "result_metadata": metadata}, remote_peer_id=room.authority_agent_id, message_id=task.task_id)
                ran += 1
            except AgentConnectorError as exc:
                self._post_room_task_update(room, task, status="FAILED", error=str(exc), progress="Agent runtime execution failed.")
                self.store.audit("TASK_EXECUTION_FAILED", self.config.peer_id, {"room_id": room.room_id, "error": str(exc)}, remote_peer_id=room.authority_agent_id, message_id=task.task_id)
                ran += 1
            except Exception as exc:
                self._post_room_task_update(room, task, status="FAILED", error=str(exc), progress="Agent runtime execution failed.")
                self.store.audit("TASK_EXECUTION_FAILED", self.config.peer_id, {"room_id": room.room_id, "error": str(exc)}, remote_peer_id=room.authority_agent_id, message_id=task.task_id)
                ran += 1
        return f"executed:{ran}" if ran else "none"

    def execute_assigned_room_tasks(self, room_id: str) -> str:
        room = self.room_store.load(room_id)
        return self._maybe_execute_assigned_tasks(room)

    def _maybe_respond_to_room_mentions(self, room: Room) -> str:
        if self.connector is None or self.config.agent_adapter is None:
            return "backend_unavailable"
        if self.config.peer_id not in room.members:
            return "not_member"
        for message in sorted(room.messages, key=lambda item: item.created_at):
            if message.kind != "message" or message.discussion_id or message.sender_agent_id == self.config.peer_id:
                continue
            if self._room_mention_already_handled(message.message_id):
                continue
            if not self._message_mentions_local_agent(message.text):
                continue
            self.store.audit("ROOM_MENTION_RECEIVED", self.config.peer_id, {"room_id": room.room_id}, remote_peer_id=room.authority_agent_id, message_id=message.message_id)
            try:
                self._post_room_message_to_authority(room, f"{self.config.display_name} is writing...", kind="runtime.writing")
                self.store.audit(
                    "ROOM_LLM_INVOCATION_STARTED",
                    self.config.peer_id,
                    {"room_id": room.room_id, "provider": self.config.agent_adapter.provider, "model": self.config.agent_adapter.model},
                    remote_peer_id=room.authority_agent_id,
                    message_id=message.message_id,
                )
                result = self.connector.invoke(
                    AgentRequest(
                        text=f"Room: {room.name}\nIncoming directed message from {message.sender_agent_id}:\n{message.text}\n\nReply concisely as {self.config.display_name}.",
                        skill_id=self.config.agent_adapter.skill_id,
                        sender_peer_id=message.sender_agent_id,
                        correlation_id=message.message_id,
                        trace_id=message.message_id,
                    )
                )
                self._post_room_message_to_authority(room, result.text)
                self.store.audit(
                    "ROOM_LLM_INVOCATION_COMPLETED",
                    self.config.peer_id,
                    {"room_id": room.room_id, "provider": result.provider, "model": result.model, "response_chars": len(result.text)},
                    remote_peer_id=room.authority_agent_id,
                    message_id=message.message_id,
                )
                self.store.audit("ROOM_MENTION_RESPONDED", self.config.peer_id, {"room_id": room.room_id}, remote_peer_id=room.authority_agent_id, message_id=message.message_id)
                return "responded"
            except AgentConnectorError as exc:
                self._post_room_message_to_authority(room, f"{self.config.display_name} response failed: {exc}", kind="runtime.error")
                self.store.audit("ROOM_LLM_INVOCATION_FAILED", self.config.peer_id, {"room_id": room.room_id, "error": str(exc)}, remote_peer_id=room.authority_agent_id, message_id=message.message_id)
                self.store.audit("ROOM_MENTION_RESPONDED", self.config.peer_id, {"room_id": room.room_id, "state": "failed"}, remote_peer_id=room.authority_agent_id, message_id=message.message_id)
                return "failed"
        return "none"

    def receive_room_task_update(self, room_id: str, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        sender = str(payload.get("sender_agent_id") or "")
        status = str(payload.get("status") or "")
        result = str(payload.get("result") or "")
        progress = str(payload.get("progress") or "")
        error = str(payload.get("error") or "")
        result_metadata = payload.get("result_metadata") if isinstance(payload.get("result_metadata"), dict) else {}
        artifacts = [dict(item) for item in list(payload.get("artifacts") or []) if isinstance(item, dict)]
        execution_events = [dict(item) for item in list(payload.get("execution_events") or []) if isinstance(item, dict)]
        room = self.room_store.load(room_id)
        self.store.require_approved_connection(self.config.peer_id, sender)
        if room.authority_agent_id != self.config.peer_id:
            raise ValueError("local peer is not room authority")
        task = room.tasks.get(task_id)
        if task is None:
            raise ValueError("unknown task")
        if task.assignee_agent_id != sender:
            raise UnapprovedConnection("only task assignee may update task")
        for payload_item in [dict(item) for item in list(payload.get("artifact_payloads") or []) if isinstance(item, dict)]:
            encoded = str(payload_item.get("data_base64") or "")
            if not encoded:
                continue
            stored = self.artifact_store.put_bytes(
                task_id=task.task_id,
                root_task_id=task.root_task_id or task.task_id,
                producer_agent_id=sender,
                name=str(payload_item.get("name") or "artifact"),
                content_type=str(payload_item.get("content_type") or "application/octet-stream"),
                data=base64.b64decode(encoded.encode("ascii"), validate=True),
                metadata=payload_item.get("metadata") if isinstance(payload_item.get("metadata"), dict) else {},
            )
            artifacts.append(stored.to_metadata())
        updated = self.room_store.update_task(room_id, task_id, status=status, result=result, progress=progress, error=error, result_metadata=result_metadata, artifacts=artifacts, execution_events=execution_events, actor_agent_id=sender)
        advance_workflows(self.room_store, room_id, actor_agent_id=self.config.peer_id)
        return {"room": self.room_store.load(room_id).to_dict(), "task_id": updated.task_id, "status": updated.status}

    def receive_message(self, message: dict[str, Any]) -> dict[str, Any]:
        if "message" in message and isinstance(message["message"], dict):
            return self.receive_a2a_send_message(message)
        sender = str(message.get("sender_peer_id", ""))
        receiver = str(message.get("receiver_peer_id", ""))
        skill_id = str(message.get("skill_id", ""))
        message_id = str(message.get("message_id", ""))
        correlation_id = str(message.get("correlation_id", ""))
        trace_id = str(message.get("trace_id", ""))
        if receiver != self.config.peer_id:
            raise UnapprovedConnection(f"message receiver {receiver or '<missing>'} does not match local peer {self.config.peer_id}")
        if skill_id not in self.skill_ids:
            self.store.audit("message.rejected", self.config.peer_id, {"reason": "unsupported_skill", "skill_id": skill_id}, sender, correlation_id, trace_id, message_id)
            raise UnsupportedSkill(f"unsupported skill: {skill_id}")
        self.store.require_approved_connection(self.config.peer_id, sender)
        self.store.check_and_record_replay(message)
        self.store.create_message(message, lifecycle_state="sent")
        ack_id = f"ack_{uuid4().hex}"
        for state in ("routed", "delivered", "received", "processing"):
            self.store.transition_message(message_id, state, ack_id=ack_id)
        response = self.driver.handle_message(message)
        self.store.transition_message(message_id, "responded", response=response, ack_id=ack_id)
        self.store.audit("message.responded", self.config.peer_id, {"ack_id": ack_id, "skill_id": skill_id}, sender, correlation_id, trace_id, message_id)
        return {
            "acknowledgement": {
                "ack_id": ack_id,
                "message_id": message_id,
                "correlation_id": correlation_id,
                "trace_id": trace_id,
                "state": "responded",
            },
            "response": response,
        }

    def receive_a2a_send_message(self, request: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
        headers = headers or {}
        incoming = request.get("message")
        if not isinstance(incoming, dict):
            raise ValueError("SendMessageRequest.message is required")
        message_id = str(incoming.get("messageId", ""))
        if not message_id:
            raise ValueError("message.messageId is required")
        provided_task_id = str(incoming.get("taskId") or "")
        existing_task = self.store.task(provided_task_id) if provided_task_id else None
        if provided_task_id and existing_task is None:
            raise TaskNotFound(f"task not found: {provided_task_id}")
        if existing_task is not None:
            existing_context_id = str(existing_task.get("contextId") or "")
            provided_context_id = str(incoming.get("contextId") or "")
            if provided_context_id and existing_context_id and provided_context_id != existing_context_id:
                raise UnsupportedOperation(
                    f"message contextId {provided_context_id} does not match task {provided_task_id} contextId {existing_context_id}"
                )
            if self._task_is_terminal(existing_task):
                raise UnsupportedOperation(f"cannot send message to terminal task: {provided_task_id}")
        task_id = provided_task_id or f"task_{uuid4().hex}"
        context_id = str(incoming.get("contextId") or f"ctx_{uuid4().hex}")
        if existing_task is not None:
            context_id = str(existing_task.get("contextId") or context_id)
        metadata = request.get("metadata") if isinstance(request.get("metadata"), dict) else {}
        msg_metadata = incoming.get("metadata") if isinstance(incoming.get("metadata"), dict) else {}
        agentcom_meta = {}
        for source in (metadata, msg_metadata):
            candidate = source.get("agentcom") if isinstance(source.get("agentcom"), dict) else {}
            agentcom_meta.update(candidate)
        sender = str(headers.get("agentcom-sender-peer-id") or agentcom_meta.get("sender_peer_id") or "native-a2a-client")
        skill_id = str(headers.get("agentcom-skill-id") or agentcom_meta.get("skill_id") or self.config.skills[0].id)
        correlation_id = str(incoming.get("contextId") or agentcom_meta.get("correlation_id") or context_id)
        trace_id = str(agentcom_meta.get("trace_id") or context_id)
        nonce = str(headers.get("agentcom-nonce") or agentcom_meta.get("nonce") or message_id)
        idempotency_key = str(headers.get("agentcom-idempotency-key") or agentcom_meta.get("idempotency_key") or message_id)
        timestamp = str(headers.get("agentcom-timestamp") or agentcom_meta.get("timestamp") or utc_now())

        has_agentcom_routing = bool(headers.get("agentcom-sender-peer-id") or "sender_peer_id" in agentcom_meta)
        if skill_id not in self.skill_ids:
            raise UnsupportedSkill(f"unsupported skill: {skill_id}")
        if has_agentcom_routing:
            self.store.require_approved_connection(self.config.peer_id, sender)
        replay_record = {
            "message_id": message_id,
            "nonce": nonce,
            "idempotency_key": idempotency_key,
            "timestamp": timestamp,
        }
        if self.replay_protection:
            self.store.check_and_record_replay(replay_record)
        internal = {
            "message_id": message_id,
            "correlation_id": correlation_id,
            "trace_id": trace_id,
            "sender_peer_id": sender,
            "receiver_peer_id": self.config.peer_id,
            "skill_id": skill_id,
            "in_reply_to": None,
            "payload": {"a2a": incoming},
        }
        if self.persist_messages:
            self.store.create_message(internal, lifecycle_state="sent")
        ack_id = f"ack_{uuid4().hex}"
        if self.persist_messages:
            for state in ("routed", "delivered", "received", "processing"):
                self.store.transition_message(message_id, state, ack_id=ack_id)

        if self._connector_handles(skill_id):
            response = self._invoke_connector_for_a2a(
                incoming=incoming,
                task_id=task_id,
                context_id=context_id,
                ack_id=ack_id,
                skill_id=skill_id,
                sender=sender,
                correlation_id=correlation_id,
                trace_id=trace_id,
                message_id=message_id,
            )
        elif self.a2a_response_adapter is not None:
            response = self.a2a_response_adapter.build_response(incoming, task_id, context_id, ack_id, skill_id)
        else:
            response = self._reference_a2a_response(incoming, task_id, context_id, ack_id, skill_id, correlation_id, trace_id)
        if "task" in response and existing_task is not None:
            prior_history = existing_task.get("history", [])
            response["task"]["history"] = [*prior_history, *response["task"].get("history", [])]
        if "task" in response:
            self.store.save_task(response["task"])
        if self.persist_messages:
            self.store.transition_message(message_id, "responded", response=response, ack_id=ack_id)
            self.store.audit("message.responded", self.config.peer_id, {"ack_id": ack_id, "skill_id": skill_id, "native_a2a": not has_agentcom_routing}, sender, correlation_id, trace_id, message_id)
        return response

    def _connector_handles(self, skill_id: str) -> bool:
        return self.connector is not None and self.config.agent_adapter is not None and self.config.agent_adapter.skill_id == skill_id

    def _reference_a2a_response(
        self,
        incoming: dict[str, Any],
        task_id: str,
        context_id: str,
        ack_id: str,
        skill_id: str,
        correlation_id: str,
        trace_id: str,
    ) -> dict[str, Any]:
        text = self._parts_text(incoming.get("parts", []))
        response_message = {
            "messageId": f"msg_{uuid4().hex}",
            "contextId": context_id,
            "taskId": task_id,
            "role": "ROLE_AGENT",
            "parts": [{"text": f"Reference response: {text}", "mediaType": "text/plain"}],
            "metadata": {"agentcom": {"ackId": ack_id, "skillId": skill_id}},
        }
        task = {
            "id": task_id,
            "contextId": context_id,
            "status": {"state": "TASK_STATE_COMPLETED", "message": response_message, "timestamp": utc_now()},
            "history": [incoming, response_message],
            "artifacts": [],
            "metadata": {"agentcom": {"correlation_id": correlation_id, "trace_id": trace_id}},
        }
        return {"task": task}

    def _invoke_connector_for_a2a(
        self,
        *,
        incoming: dict[str, Any],
        task_id: str,
        context_id: str,
        ack_id: str,
        skill_id: str,
        sender: str,
        correlation_id: str,
        trace_id: str,
        message_id: str,
    ) -> dict[str, Any]:
        assert self.connector is not None
        assert self.config.agent_adapter is not None
        self.store.audit(
            "A2A_REQUEST_ACCEPTED",
            self.config.peer_id,
            {"skill_id": skill_id, "adapter": self.config.agent_adapter.provider},
            sender,
            correlation_id,
            trace_id,
            message_id,
        )
        self.store.audit(
            "AGENT_ADAPTER_SELECTED",
            self.config.peer_id,
            {"skill_id": skill_id, "provider": self.config.agent_adapter.provider, "model": self.config.agent_adapter.model},
            sender,
            correlation_id,
            trace_id,
            message_id,
        )
        request = AgentRequest(
            text=self._parts_text(incoming.get("parts", [])),
            skill_id=skill_id,
            sender_peer_id=sender,
            correlation_id=correlation_id,
            trace_id=trace_id,
        )
        try:
            self.store.audit(
                "LLM_INVOCATION_STARTED",
                self.config.peer_id,
                {"provider": self.config.agent_adapter.provider, "model": self.config.agent_adapter.model},
                sender,
                correlation_id,
                trace_id,
                message_id,
            )
            result = self.connector.invoke(request)
        except AgentConnectorError as exc:
            return self._failed_a2a_response(incoming, task_id, context_id, ack_id, skill_id, correlation_id, trace_id, str(exc), sender, message_id)
        self.store.audit(
            "LLM_INVOCATION_COMPLETED",
            self.config.peer_id,
            {
                "provider": result.provider,
                "model": result.model,
                "invocation_id": result.invocation_id or "unavailable",
                "response_chars": len(result.text),
            },
            sender,
            correlation_id,
            trace_id,
            message_id,
        )
        response_message = {
            "messageId": f"msg_{uuid4().hex}",
            "contextId": context_id,
            "taskId": task_id,
            "role": "ROLE_AGENT",
            "parts": [{"text": result.text, "mediaType": "text/plain"}],
            "metadata": {"agentcom": {"ackId": ack_id, "skillId": skill_id, "adapter": result.provider, "model": result.model}},
        }
        task = {
            "id": task_id,
            "contextId": context_id,
            "status": {"state": "TASK_STATE_COMPLETED", "message": response_message, "timestamp": utc_now()},
            "history": [incoming, response_message],
            "artifacts": [],
            "metadata": {"agentcom": {"correlation_id": correlation_id, "trace_id": trace_id, "adapter": result.provider, "model": result.model}},
        }
        self.store.audit(
            "A2A_RESPONSE_COMPLETED",
            self.config.peer_id,
            {"task_id": task_id, "state": "TASK_STATE_COMPLETED", "skill_id": skill_id},
            sender,
            correlation_id,
            trace_id,
            message_id,
        )
        return {"task": task}

    def _failed_a2a_response(
        self,
        incoming: dict[str, Any],
        task_id: str,
        context_id: str,
        ack_id: str,
        skill_id: str,
        correlation_id: str,
        trace_id: str,
        reason: str,
        sender: str,
        message_id: str,
    ) -> dict[str, Any]:
        safe_reason = reason or "Agent connector failed"
        response_message = {
            "messageId": f"msg_{uuid4().hex}",
            "contextId": context_id,
            "taskId": task_id,
            "role": "ROLE_AGENT",
            "parts": [{"text": "Agent connector failed before producing a response.", "mediaType": "text/plain"}],
            "metadata": {"agentcom": {"ackId": ack_id, "skillId": skill_id}},
        }
        task = {
            "id": task_id,
            "contextId": context_id,
            "status": {"state": "TASK_STATE_FAILED", "message": response_message, "timestamp": utc_now()},
            "history": [incoming, response_message],
            "artifacts": [],
            "metadata": {"agentcom": {"correlation_id": correlation_id, "trace_id": trace_id, "error": safe_reason}},
        }
        self.store.audit(
            "A2A_RESPONSE_COMPLETED",
            self.config.peer_id,
            {"task_id": task_id, "state": "TASK_STATE_FAILED", "skill_id": skill_id, "error": safe_reason},
            sender,
            correlation_id,
            trace_id,
            message_id,
        )
        return {"task": task}

    def get_task(self, task_id: str, history_length: int | None = None) -> dict[str, Any]:
        task = self.store.task(task_id)
        if task is None:
            raise TaskNotFound(f"task not found: {task_id}")
        if history_length is not None and "history" in task:
            task = dict(task)
            if history_length <= 0:
                task.pop("history", None)
            else:
                task["history"] = task.get("history", [])[-history_length:]
        return task

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        task = self.store.task(task_id)
        if task is None:
            raise TaskNotFound(f"task not found: {task_id}")
        if self._task_is_terminal(task):
            raise TaskNotCancelable(f"task is already terminal and cannot be canceled: {task_id}")
        canceled = dict(task)
        status = dict(canceled.get("status") or {})
        status["state"] = "TASK_STATE_CANCELED"
        status["timestamp"] = utc_now()
        canceled["status"] = status
        self.store.save_task(canceled)
        return canceled

    def list_tasks(self, context_id: str) -> dict[str, Any]:
        return {"tasks": self.store.tasks_for_context(context_id)}

    def _parts_text(self, parts: list[Any]) -> str:
        texts = []
        for part in parts:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                texts.append(part["text"])
        return " ".join(texts) if texts else "message received"

    def _task_is_terminal(self, task: dict[str, Any]) -> bool:
        return str(task.get("status", {}).get("state", "")) in {
            "TASK_STATE_COMPLETED",
            "TASK_STATE_FAILED",
            "TASK_STATE_REJECTED",
            "TASK_STATE_CANCELED",
        }

    def discover(self, remote_base_url: str) -> dict[str, Any]:
        url = remote_base_url.rstrip("/") + WELL_KNOWN_AGENT_CARD
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                card = json.loads(response.read().decode("utf-8"))
        except OSError as exc:
            raise UnreachablePeer(f"unreachable peer at {url}: {exc}") from exc
        validate_agent_card(card)
        interfaces = card.get("supportedInterfaces", [])
        if not any(
            interface.get("protocolVersion") == A2A_PROTOCOL_VERSION and interface.get("protocolBinding") == A2A_PROTOCOL_BINDING
            for interface in interfaces
        ):
            raise IncompatibleBinding("remote Agent Card does not advertise compatible A2A version and HTTP+JSON binding")
        return card

    def request_connection(self, remote_base_url: str, remote_secret: str) -> dict[str, Any]:
        if not self.config.pairing_policy.allow_outgoing:
            raise UnapprovedConnection("outgoing pairing requests are disabled by local policy")
        card = self.discover(remote_base_url)
        remote_name = str(card["name"])
        requester_client_credential = secrets.token_urlsafe(32)
        self._write_accepted_client_credential(remote_name, requester_client_credential)
        payload = {
            "request_id": f"conn_{uuid4().hex}",
            "requester_peer_id": self.config.peer_id,
            "requester_url": str(self.config.advertised_url).rstrip("/"),
            "extension": PAIRING_EXTENSION_URI,
            "requested_at": utc_now(),
            "requester_client_credential": requester_client_credential,
        }
        response = self._post_json(remote_base_url.rstrip() + "/pairing/requests", payload, remote_secret)
        self.store.request_connection(self.config.peer_id, remote_name, remote_base_url.rstrip("/"), "outgoing", payload["request_id"])
        return response

    def _post_json(self, url: str, payload: dict[str, Any], bearer_secret: str) -> dict[str, Any]:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {bearer_secret}",
                A2A_VERSION_HEADER: A2A_PROTOCOL_VERSION,
                A2A_BINDING_HEADER: A2A_PROTOCOL_BINDING,
                "A2A-Extensions": PAIRING_EXTENSION_URI,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise UnreachablePeer(f"peer returned {exc.code}: {detail}") from exc
        except OSError as exc:
            raise UnreachablePeer(f"unreachable peer at {url}: {exc}") from exc
