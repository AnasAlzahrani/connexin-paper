#!/usr/bin/env python3
import json
import hashlib
import hmac
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.connexin-luna-lab.yml"
PROJECT = "connexin-luna-lab"


def run(args, *, check=False, capture=True):
    return subprocess.run(args, cwd=ROOT, text=True, capture_output=capture, check=check)


def result(ok: bool, msg: str) -> bool:
    print(("PASS" if ok else "FAIL") + f": {msg}")
    return ok


def compose_json(*args):
    proc = run(["docker", "compose", "-p", PROJECT, "-f", str(COMPOSE), *args])
    if proc.returncode != 0:
        return []
    rows = []
    for line in proc.stdout.splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def http(method: str, url: str, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {}
        return exc.code, body
    except Exception:
        return 0, {}


def canonical_json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(secret: str, body) -> str:
    return hmac.new(secret.encode("utf-8"), canonical_json(body), hashlib.sha256).hexdigest()


def signed_probe_body(nonce: str | None = None, timestamp: int | None = None, ticket: dict | None = None) -> dict:
    return {
        "request_id": str(uuid4()),
        "trace_id": str(uuid4()),
        "task_id": str(uuid4()),
        "timestamp": int(time.time()) if timestamp is None else timestamp,
        "nonce": nonce or str(uuid4()),
        "source": "tgfb_luna_lab_verifier",
        "destination": "connexin_luna_lab",
        "ticket": ticket or {"title": "", "description": "", "category": "verifier"},
    }


def main() -> int:
    ok = True
    ps = compose_json("ps", "--format", "json")
    services = {row.get("Service"): row for row in ps}
    expected = {"external_edge", "gateway", "message_bus", "worker", "reviewer"}
    ok &= result(expected.issubset(services), "all Connexin Luna lab services exist")
    ok &= result(all(services[s].get("State") == "running" for s in expected if s in services), "all Connexin Luna lab services running")

    inspect = run(["docker", "inspect", *[services[s]["ID"] for s in expected if s in services]])
    containers = json.loads(inspect.stdout or "[]") if inspect.returncode == 0 else []
    for c in containers:
        name = c.get("Name", "").lstrip("/")
        cfg = c.get("HostConfig", {})
        mounts = c.get("Mounts", [])
        ports = cfg.get("PortBindings") or {}
        ok &= result(not cfg.get("Privileged"), f"{name} privileged disabled")
        ok &= result("ALL" in (cfg.get("CapDrop") or []), f"{name} cap_drop ALL")
        ok &= result("no-new-privileges:true" in (cfg.get("SecurityOpt") or []), f"{name} no-new-privileges")
        ok &= result(bool(cfg.get("ReadonlyRootfs")), f"{name} read-only root filesystem")
        ok &= result(bool(cfg.get("Memory")) and bool(cfg.get("CpuQuota") or cfg.get("NanoCpus")), f"{name} memory and CPU limits configured")
        ok &= result(bool(cfg.get("PidsLimit")), f"{name} PID limit configured")
        ok &= result("/var/run/docker.sock" not in json.dumps(mounts), f"{name} Docker socket not mounted")
        if "external_edge" not in name:
            ok &= result(not ports, f"{name} has no host-published ports")
    edge_ports = [b for p in containers for b in (p.get("HostConfig", {}).get("PortBindings") or {}).values() if "external_edge" in p.get("Name", "")]
    ok &= result("127.0.0.1" in json.dumps(edge_ports), "external edge published only on loopback")

    status, card = http("GET", "http://127.0.0.1:19290/.well-known/agent-card.json")
    ok &= result(status == 200 and card.get("name") == "Connexin Luna Lab Edge", "Agent Card reachable on loopback lab edge")
    status, _ = http("POST", "http://127.0.0.1:19290/a2a", {})
    ok &= result(status in {401, 403}, "missing auth rejected")
    status, _ = http("POST", "http://127.0.0.1:19290/a2a", {}, {"authorization": "Bearer wrong", "x-lab-signature": "bad"})
    ok &= result(status == 403, "wrong auth/HMAC rejected")

    bearer_path = ROOT / ".connexin-luna-lab/secrets/lab_bearer_token"
    hmac_path = ROOT / ".connexin-luna-lab/secrets/lab_hmac_secret"
    bearer = bearer_path.read_text(encoding="utf-8").strip()
    hmac_secret = hmac_path.read_text(encoding="utf-8").strip()
    expired = signed_probe_body(timestamp=int(time.time()) - 3600)
    status, body = http(
        "POST",
        "http://127.0.0.1:19290/a2a",
        expired,
        {"authorization": f"Bearer {bearer}", "x-lab-signature": sign(hmac_secret, expired)},
    )
    ok &= result(status == 400 and body.get("reason") == "expired_timestamp", "expired signed request rejected")
    malformed_status, _ = http("POST", "http://127.0.0.1:19290/a2a", {"not": "valid"}, {"authorization": f"Bearer {bearer}", "x-lab-signature": "bad"})
    ok &= result(malformed_status == 403, "malformed request with invalid HMAC rejected before processing")
    replay_nonce = str(uuid4())
    replay = signed_probe_body(nonce=replay_nonce)
    headers = {"authorization": f"Bearer {bearer}", "x-lab-signature": sign(hmac_secret, replay)}
    first_status, _ = http("POST", "http://127.0.0.1:19290/a2a", replay, headers)
    second_status, second_body = http("POST", "http://127.0.0.1:19290/a2a", replay, headers)
    ok &= result(first_status == 400 and second_status == 409 and second_body.get("reason") == "nonce_replay", "nonce replay rejected without invoking a valid workflow")

    oversized = "x" * 9000
    proc = run([
        "python3",
        "-c",
        "import urllib.request, urllib.error; data=b'" + oversized + "'; req=urllib.request.Request('http://127.0.0.1:19290/a2a',data=data,method='POST',headers={'content-type':'application/json'});\n"
        "try:\n urllib.request.urlopen(req, timeout=5); print('0')\n"
        "except urllib.error.HTTPError as e:\n print(e.code)\n"
        "except Exception:\n print('ERR')",
    ])
    ok &= result(proc.stdout.strip() in {"401", "403", "413"}, "oversized unauthenticated payload did not reach workflow")

    logs = run(["docker", "compose", "-p", PROJECT, "-f", str(COMPOSE), "logs", "--no-color", "--tail", "300"])
    leak_patterns = ["Authorization: Bearer", "OPENROUTER_API_KEY", "sk-or-", "lab_bearer_token=", "lab_hmac_secret="]
    ok &= result(logs.returncode == 0 and not any(p in logs.stdout for p in leak_patterns), "no obvious secret values in recent lab logs")
    ok &= result("luna_worker_result" in logs.stdout and "openai/gpt-5.6-luna" in logs.stdout, "Connexin worker Luna model use recorded in sanitized logs")

    ledger_proc = run([
        "docker", "compose", "-p", PROJECT, "-f", str(COMPOSE), "exec", "-T", "gateway",
        "python3", "-c",
        "import json, urllib.request; print(urllib.request.urlopen('http://message_bus:8080/ledger', timeout=5).read().decode())",
    ])
    try:
        ledger = json.loads(ledger_proc.stdout)
    except json.JSONDecodeError:
        ledger = {"events": []}
    delivered = {(e.get("sender"), e.get("receiver"), e.get("message_type")) for e in ledger.get("events", []) if e.get("status") == "delivered"}
    ok &= result(
        {
            ("gateway", "worker", "luna_ticket_request"),
            ("worker", "reviewer", "luna_ticket_draft"),
            ("reviewer", "gateway", "luna_ticket_result"),
        }.issubset(delivered),
        "Message Bus ledger contains complete lab route",
    )

    tunnel = run(["ssh", "-i", str(ROOT / ".connexin-luna-lab/ssh/connexin_luna_lab_tunnel"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "omar@138.68.59.100", "true"])
    ok &= result(tunnel.returncode == 0 and "connexin-luna-lab-tunnel-only" in (tunnel.stdout + tunnel.stderr), "restricted tunnel key cannot execute arbitrary shell command")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
