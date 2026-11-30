"""Bounded synthetic-lab contracts and model-call receipts, not semantic review."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def validate_ticket(ticket: Any) -> dict[str, str]:
    import re
    if not isinstance(ticket, dict) or set(ticket) - {"title", "description", "category"}:
        raise ValueError("invalid_ticket_shape")
    result = {}
    for name, limit in [("title", 160), ("description", 1200), ("category", 80)]:
        value = ticket.get(name, "general" if name == "category" else None)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError("invalid_ticket_field")
        value = value.strip()
        if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
            raise ValueError("invalid_ticket_control_character")
        result[name] = value
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,80}", result["category"]):
        raise ValueError("invalid_ticket_category")
    return result


def valid_identity(value: Any) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 128 and all(ch.isascii() and (ch.isalnum() or ch in "_.:-") for ch in value)


def draft_checks(value: Any) -> dict[str, bool]:
    candidate = value if isinstance(value, dict) else {}
    def sentence(name: str) -> bool:
        text = candidate.get(name)
        return (isinstance(text, str) and 1 <= len(text.strip()) <= 360 and len(text) <= 360
                and text.rstrip()[-1:] in {".", "!", "?"}
                and not any(ord(ch) < 32 and ch not in "\n\t" for ch in text))
    return {"draft_shape": isinstance(value, dict) and set(value) == {"priority", "recommended_action", "rationale"},
            "priority_allowed": type(candidate.get("priority")) is str and candidate["priority"] in {"low", "medium", "high"},
            "action_complete": sentence("recommended_action"), "rationale_complete": sentence("rationale")}


def model_checks(value: Any, model: str) -> dict[str, bool]:
    meta = value if isinstance(value, dict) else {}
    usage = meta.get("usage") if isinstance(meta.get("usage"), dict) else {}
    counts = [usage.get(k) for k in ["prompt_tokens", "completion_tokens", "total_tokens"]]
    return {"model_matches": meta.get("model") == model and meta.get("requested_model") == model,
            "generation_finished": meta.get("finish_reason") == "stop",
            "usage_present": all(type(n) is int and n >= 0 for n in counts) and counts[0] + counts[1] == counts[2]}


def review_payload(payload: Any, task_id: str, trace_id: str, model: str) -> dict:
    value = payload if isinstance(payload, dict) else {}
    draft, meta = value.get("draft"), value.get("luna")
    try:
        ticket = validate_ticket(value.get("ticket"))
        ticket_valid = True
    except ValueError:
        ticket, ticket_valid = {}, False
    checks = {"ticket_valid": ticket_valid, "identity_valid": valid_identity(task_id) and valid_identity(trace_id),
              "worker_completed": value.get("generation") == {"status": "succeeded"},
              **draft_checks(draft), **model_checks(meta, model)}
    # Bind the exact draft and model metadata to this request. This is contract
    # validation; it does not establish whether the recommended action is wise.
    request_hash = digest({"task_id": task_id, "trace_id": trace_id, "ticket": ticket})
    try:
        artifact_hash = digest({"request_sha256": request_hash, "draft": draft, "luna": meta})
    except (TypeError, ValueError):
        artifact_hash = None
        checks["draft_shape"] = False
    return {"review_status": "approved" if all(checks.values()) else "rejected",
            "review_scope": "synthetic_ticket_contract", "checks": checks,
            "request_sha256": request_hash, "artifact_sha256": artifact_hash,
            "result": draft, "luna": meta, "generation": value.get("generation")}


def verify_review(review: Any, ticket: dict, task_id: str, trace_id: str, model: str) -> bool:
    if not isinstance(review, dict):
        return False
    expected = review_payload({"ticket": ticket, "draft": review.get("result"), "luna": review.get("luna"), "generation": review.get("generation")}, task_id, trace_id, model)
    return expected["review_status"] == "approved" and review == expected


def atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            os.chmod(temporary, 0o600)
            json.dump(value, handle, sort_keys=True, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def generation_failure(ticket: dict, code: str) -> dict:
    return {"ticket": ticket, "draft": {}, "luna": {}, "generation": {"status": "failed", "code": code}}


def run_once(directory: Path, task_id: str, trace_id: str, ticket: dict, model: str, generate: Callable) -> dict:
    """One automatic provider attempt per task/trace, even after restart or lost ack.

    A started receipt without a durable result is uncertain. Never issue another
    paid call for that identity. An operator can reconcile it; this lab has no
    automatic paid retry or retry-by-new-ID policy.
    """
    if not valid_identity(task_id) or not valid_identity(trace_id):
        raise ValueError("invalid_job_identity")
    ticket = validate_ticket(ticket)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = digest({"task_id": task_id, "trace_id": trace_id})
    fingerprint = digest({"ticket": ticket, "model": model, "contract": "synthetic-ticket-v2", "max_output_tokens": 512})
    path = directory / (key + ".json")
    with (directory / (key + ".lock")).open("a+") as lock:
        os.chmod(lock.name, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.exists():
            if path.stat().st_size > 32768:
                raise ValueError("invalid_generation_receipt")
            receipt = json.loads(path.read_text())
            if not isinstance(receipt, dict) or receipt.get("fingerprint") != fingerprint:
                return generation_failure(ticket, "request_identity_conflict")
            if receipt.get("state") == "complete" and isinstance(receipt.get("payload"), dict):
                return receipt["payload"]
            return generation_failure(ticket, "prior_generation_unconfirmed")
        atomic_json(path, {"state": "started", "fingerprint": fingerprint})
        try:
            result = generate(ticket)
            if not isinstance(result, dict):
                raise ValueError("invalid_model_result")
            result = dict(result)
            meta = result.pop("_luna_meta", None)
            if not all(draft_checks(result).values()) or not all(model_checks(meta, model).values()):
                raise ValueError("invalid_model_result")
            payload = {"ticket": ticket, "draft": result, "luna": meta, "generation": {"status": "succeeded"}}
        except Exception:
            # No provider response, exception text or credential enters the public
            # failure. The receipt still prevents automatic repeated billing.
            payload = generation_failure(ticket, "generation_failed_or_unconfirmed")
        atomic_json(path, {"state": "complete", "fingerprint": fingerprint, "payload": payload})
        return payload
