#!/usr/bin/env python3
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field


LOCAL_TEST = os.environ.get("CONNEXIN_ENROLLMENT_LOCAL_TEST") == "1"
DATABASE_URL = os.environ.get("CONNEXIN_ENROLLMENT_DATABASE_URL", "")
ADMIN_TOKEN_FILE = os.environ.get("CONNEXIN_ADMIN_TOKEN_FILE", "")
PUBLIC_BASE_URL = os.environ.get("CONNEXIN_ENROLLMENT_PUBLIC_URL", "")
ph = PasswordHasher()
app = FastAPI()


def fail_closed_startup() -> None:
    if LOCAL_TEST:
        return
    if not PUBLIC_BASE_URL.startswith("https://"):
        raise RuntimeError("production enrollment service requires HTTPS public URL")
    if not DATABASE_URL.startswith("postgresql://"):
        raise RuntimeError("production enrollment service requires PostgreSQL")


def db_path() -> Path:
    return Path(os.environ.get("CONNEXIN_ENROLLMENT_SQLITE_PATH", "/tmp/connexin-enrollment-local.db"))


def conn() -> sqlite3.Connection:
    if not LOCAL_TEST:
        raise HTTPException(status_code=503, detail="production database adapter must be configured")
    c = sqlite3.connect(db_path())
    c.row_factory = sqlite3.Row
    c.execute("create table if not exists invitations(id text primary key, code_hash text, edition text, channel text, expires_at integer, max_uses integer, uses integer, device_label text)")
    c.execute("create table if not exists devices(id text primary key, credential_hash text, edition text, channel text, label text, revoked integer, created_at integer)")
    c.execute("create table if not exists audit(ts integer, event text, device_id text, detail text)")
    return c


@app.on_event("startup")
def startup() -> None:
    fail_closed_startup()
    if LOCAL_TEST:
        with conn() as c:
            c.commit()


def read_private(path: str) -> str:
    if not path:
        raise HTTPException(status_code=401, detail="unauthorized")
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise HTTPException(status_code=401, detail="unauthorized")


def require_admin(authorization: str | None) -> None:
    expected = read_private(ADMIN_TOKEN_FILE)
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="unauthorized")
    if not hmac.compare_digest(authorization[7:], expected):
        raise HTTPException(status_code=401, detail="unauthorized")


def hash_value(value: str) -> str:
    return ph.hash(value)


def verify_hash(stored: str, value: str) -> bool:
    try:
        return ph.verify(stored, value)
    except Exception:
        return False


def opaque_token() -> str:
    return secrets.token_urlsafe(48)


def safe_text(value: str, limit: int = 128) -> str:
    if not value or len(value) > limit or any(ord(ch) < 32 or ord(ch) == 127 for ch in value) or ".." in value or "/" in value:
        raise HTTPException(status_code=400, detail="invalid request")
    return value


class RedeemRequest(BaseModel):
    invitation: str = Field(min_length=20, max_length=256)
    device_label: str | None = Field(default=None, max_length=128)
    edition: str = Field(pattern="^(runtime|admin)$")
    channel: str = Field(pattern="^(stable|beta)$")


class InviteRequest(BaseModel):
    edition: str = Field(pattern="^(runtime|admin)$")
    channel: str = Field(pattern="^(stable|beta)$")
    expires_in_seconds: int = Field(default=86400, ge=60, le=2592000)
    max_uses: int = Field(default=1, ge=1, le=10)
    device_label: str | None = Field(default=None, max_length=128)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/redeem")
def redeem(req: RedeemRequest) -> dict[str, Any]:
    safe_text(req.edition)
    safe_text(req.channel)
    now = int(time.time())
    with conn() as c:
        c.execute("begin immediate")
        rows = c.execute("select * from invitations where edition=? and channel=?", (req.edition, req.channel)).fetchall()
        match = None
        for row in rows:
            if row["expires_at"] >= now and row["uses"] < row["max_uses"] and verify_hash(row["code_hash"], req.invitation):
                match = row
                break
        if not match:
            raise HTTPException(status_code=403, detail="invalid or expired invitation")
        c.execute("update invitations set uses=uses+1 where id=?", (match["id"],))
        credential = opaque_token()
        device_id = "dev_" + secrets.token_hex(16)
        c.execute("insert into devices values(?,?,?,?,?,?,?)", (device_id, hash_value(credential), req.edition, req.channel, req.device_label or match["device_label"], 0, now))
        c.execute("insert into audit values(?,?,?,?)", (now, "redeem", device_id, "invitation redeemed"))
        return {"device_id": device_id, "credential": credential, "edition": req.edition, "channel": req.channel}


def require_device(authorization: str | None) -> sqlite3.Row:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="unauthorized")
    supplied = authorization[7:]
    with conn() as c:
        rows = c.execute("select * from devices where revoked=0").fetchall()
        for row in rows:
            if verify_hash(row["credential_hash"], supplied):
                return row
    raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/device/status")
def device_status(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    device = require_device(authorization)
    return {"device_id": device["id"], "edition": device["edition"], "channel": device["channel"], "revoked": False}


@app.get("/releases/manifest")
def release_manifest(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    device = require_device(authorization)
    return {"authorized": True, "edition": device["edition"], "channel": device["channel"]}


@app.post("/devices/refresh")
def refresh(authorization: str | None = Header(default=None)) -> dict[str, str]:
    device = require_device(authorization)
    credential = opaque_token()
    with conn() as c:
        c.execute("update devices set credential_hash=? where id=?", (hash_value(credential), device["id"]))
        c.execute("insert into audit values(?,?,?,?)", (int(time.time()), "refresh", device["id"], "credential rotated"))
    return {"credential": credential}


@app.post("/admin/invitations")
def create_invitation(req: InviteRequest, authorization: str | None = Header(default=None)) -> dict[str, str]:
    require_admin(authorization)
    code = opaque_token()
    invitation_id = "inv_" + secrets.token_hex(12)
    with conn() as c:
        c.execute("insert into invitations values(?,?,?,?,?,?,?,?)", (invitation_id, hash_value(code), req.edition, req.channel, int(time.time()) + req.expires_in_seconds, req.max_uses, 0, req.device_label))
    return {"invitation_id": invitation_id, "invitation_code": code}


@app.get("/admin/invitations")
def list_invitations(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    require_admin(authorization)
    with conn() as c:
        rows = [dict(row) for row in c.execute("select id, edition, channel, expires_at, max_uses, uses, device_label from invitations")]
    return {"invitations": rows}


@app.get("/admin/devices")
def list_devices(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    require_admin(authorization)
    with conn() as c:
        rows = [dict(row) for row in c.execute("select id, edition, channel, label, revoked, created_at from devices")]
    return {"devices": rows}


@app.post("/admin/devices/{device_id}/revoke")
def revoke(device_id: str, authorization: str | None = Header(default=None)) -> dict[str, str]:
    require_admin(authorization)
    safe_text(device_id)
    with conn() as c:
        c.execute("update devices set revoked=1 where id=?", (device_id,))
        c.execute("insert into audit values(?,?,?,?)", (int(time.time()), "revoke", device_id, "device revoked"))
    return {"status": "revoked"}


@app.get("/admin/audit")
def audit(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    require_admin(authorization)
    with conn() as c:
        rows = [dict(row) for row in c.execute("select * from audit order by ts desc limit 100")]
    return {"events": rows}
