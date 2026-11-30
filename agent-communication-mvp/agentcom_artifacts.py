from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentcom_room import require_identity, utc_timestamp, write_private_json


DEFAULT_ARTIFACT_STORE = Path("~/.local/share/agentcom/artifacts")
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
SUPPORTED_ARTIFACT_TYPES = {
    "text/plain",
    "text/markdown",
    "application/json",
    "text/csv",
    "image/png",
    "application/pdf",
}


def safe_artifact_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "-", str(value or "").replace("\x00", "")).strip(" .-")
    if not cleaned:
        cleaned = "artifact"
    return cleaned[:120]


def artifact_id_for(task_id: str, sha256: str, name: str) -> str:
    require_identity(task_id, "task_id")
    digest = hashlib.sha256(f"{task_id}:{sha256}:{name}".encode("utf-8")).hexdigest()[:12]
    return f"artifact-{digest}"


@dataclass(frozen=True)
class StoredArtifact:
    artifact_id: str
    task_id: str
    root_task_id: str
    producer_agent_id: str
    name: str
    content_type: str
    size: int
    sha256: str
    created_at: str
    storage_key: str
    transfer_status: str = "AVAILABLE"
    metadata: dict[str, Any] | None = None

    def to_metadata(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "task_id": self.task_id,
            "root_task_id": self.root_task_id,
            "producer_agent_id": self.producer_agent_id,
            "name": self.name,
            "content_type": self.content_type,
            "size": self.size,
            "sha256": self.sha256,
            "created_at": self.created_at,
            "storage_key": self.storage_key,
            "transfer_status": self.transfer_status,
            "metadata": dict(self.metadata or {}),
        }


class ArtifactStore:
    def __init__(self, root: Path = DEFAULT_ARTIFACT_STORE) -> None:
        self.root = root.expanduser()
        self.blobs = self.root / "blobs"
        self.meta = self.root / "metadata"

    def put_bytes(
        self,
        *,
        task_id: str,
        root_task_id: str,
        producer_agent_id: str,
        name: str,
        content_type: str,
        data: bytes,
        metadata: dict[str, Any] | None = None,
    ) -> StoredArtifact:
        require_identity(task_id, "task_id")
        require_identity(root_task_id or task_id, "root_task_id")
        require_identity(producer_agent_id, "producer_agent_id")
        if content_type not in SUPPORTED_ARTIFACT_TYPES:
            raise ValueError(f"unsupported artifact content type: {content_type}")
        if len(data) > MAX_ARTIFACT_BYTES:
            raise ValueError("artifact is too large")
        sha256 = hashlib.sha256(data).hexdigest()
        safe_name = safe_artifact_name(name)
        artifact_id = artifact_id_for(task_id, sha256, safe_name)
        storage_key = f"{sha256[:2]}/{sha256}"
        blob_path = self.blobs / storage_key
        blob_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not blob_path.exists():
            tmp = blob_path.with_name(f".{blob_path.name}.tmp-{os.getpid()}-{uuid4().hex[:8]}")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            tmp.chmod(0o600)
            os.replace(tmp, blob_path)
            blob_path.chmod(0o600)
        artifact = StoredArtifact(
            artifact_id=artifact_id,
            task_id=task_id,
            root_task_id=root_task_id or task_id,
            producer_agent_id=producer_agent_id,
            name=safe_name,
            content_type=content_type,
            size=len(data),
            sha256=sha256,
            created_at=utc_timestamp(),
            storage_key=storage_key,
            metadata=dict(metadata or {}),
        )
        write_private_json(self.meta / f"{artifact_id}.json", artifact.to_metadata())
        return artifact

    def metadata(self, artifact_id: str) -> dict[str, Any]:
        require_identity(artifact_id, "artifact_id")
        path = self.meta / f"{artifact_id}.json"
        if not path.is_file():
            raise FileNotFoundError(artifact_id)
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("artifact metadata is malformed")
        return data

    def read(self, artifact_id: str) -> tuple[dict[str, Any], bytes]:
        data = self.metadata(artifact_id)
        storage_key = str(data.get("storage_key") or "")
        blob_path = (self.blobs / storage_key).resolve()
        root = self.blobs.resolve()
        if root not in blob_path.parents:
            raise ValueError("artifact storage reference is unsafe")
        payload = blob_path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != str(data.get("sha256") or ""):
            raise ValueError("artifact checksum mismatch")
        return data, payload
