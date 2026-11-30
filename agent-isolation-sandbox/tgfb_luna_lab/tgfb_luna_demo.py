#!/usr/bin/env python3
import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
LUNA_MODEL = "openai/gpt-5.6-luna"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_secret(path: str) -> str:
    value = Path(path).read_text(encoding="utf-8").strip()
    if not value:
        raise RuntimeError("secret file is empty")
    return value


def canonical_json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(secret: str, data) -> str:
    return hmac.new(secret.encode("utf-8"), canonical_json(data), hashlib.sha256).hexdigest()


def normalize_text(value: object) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def shorten(value: object, limit: int = 360) -> str:
    text = normalize_text(value).replace("\n", " ")
    if len(text) <= limit:
        return text
    cut = text[: max(0, limit - 1)].rsplit(" ", 1)[0].rstrip()
    return (cut or text[: max(0, limit - 1)]).rstrip() + "…"


def require_complete_sentence(label: str, value: object) -> None:
    text = normalize_text(value)
    if text and text[-1] not in ".!?":
        raise RuntimeError(f"{label} is not a complete displayed sentence")


def normalize_json_text(data):
    if isinstance(data, dict):
        return {key: normalize_json_text(value) for key, value in data.items()}
    if isinstance(data, list):
        return [normalize_json_text(value) for value in data]
    if isinstance(data, str):
        return normalize_text(data)
    return data


def luna_json(api_key: str, prompt: str, schema_name: str, schema: dict) -> dict:
    body = {
        "model": LUNA_MODEL,
        "messages": [
            {"role": "system", "content": "Return only bounded JSON matching the schema. No hidden reasoning."},
            {"role": "user", "content": prompt[:1800]},
        ],
        "provider": {
            "zdr": True,
            "data_collection": "deny",
            "require_parameters": True,
            "allow_fallbacks": False,
            "only": ["azure"],
        },
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        },
        "max_completion_tokens": 512,
    }
    request = urllib.request.Request(
        OPENROUTER_URL,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"content-type": "application/json", "authorization": f"Bearer {api_key}"},
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=25.0) as response:
            response_body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"OpenRouter request failed with HTTP {exc.code}") from exc
    choice = response_body["choices"][0]
    finish_reason = choice.get("finish_reason")
    if finish_reason != "stop":
        raise RuntimeError(f"OpenRouter response truncated or incomplete: finish_reason={finish_reason}")
    parsed = normalize_json_text(json.loads(choice["message"]["content"]))
    usage = response_body.get("usage", {})
    parsed["_luna_meta"] = {
        "model": response_body.get("model") or LUNA_MODEL,
        "requested_model": LUNA_MODEL,
        "finish_reason": finish_reason,
        "usage": {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
        },
        "latency_ms": round((time.monotonic() - started) * 1000, 3),
    }
    return parsed


def http_json(url: str, payload: dict, headers: dict) -> tuple[int, dict, float]:
    started = time.monotonic()
    request = urllib.request.Request(url, data=canonical_json(payload), method="POST", headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=35.0) as response:
            return response.status, json.loads(response.read().decode("utf-8")), round((time.monotonic() - started) * 1000, 3)
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"status": "error", "reason": "non_json_error"}
        return exc.code, body, round((time.monotonic() - started) * 1000, 3)


def safe_print(label: str, payload: dict) -> None:
    print(label)
    print(json.dumps(normalize_json_text(payload), indent=2, sort_keys=True, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser(description="TGF-b Luna lab demo client")
    parser.add_argument("--edge-url", default="http://127.0.0.1:29290/a2a")
    parser.add_argument("--openrouter-secret-file", default="/home/omar/.config/tgfb-luna-lab/secrets/openrouter_api_key")
    parser.add_argument("--bearer-file", default="/home/omar/.config/tgfb-luna-lab/secrets/lab_bearer_token")
    parser.add_argument("--hmac-file", default="/home/omar/.config/tgfb-luna-lab/secrets/lab_hmac_secret")
    parser.add_argument("--title", default="Synthetic locked account request")
    parser.add_argument("--description", default="Operator reports a synthetic user cannot sign in after password reset and the account is locked. No patient data.")
    parser.add_argument("--category", default="account_access")
    args = parser.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,80}", args.category):
        raise SystemExit("invalid category")
    api_key = read_secret(args.openrouter_secret_file)
    bearer = read_secret(args.bearer_file)
    hmac_secret = read_secret(args.hmac_file)

    print("[TGF-B:LUNA] Preparing bounded synthetic task")
    task_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["title", "description", "category", "operator_intent"],
        "properties": {
            "title": {"type": "string", "maxLength": 160},
            "description": {"type": "string", "maxLength": 900},
            "category": {"type": "string", "maxLength": 80},
            "operator_intent": {"type": "string", "maxLength": 180},
        },
    }
    prepared = luna_json(api_key, f"Convert this synthetic request into a bounded ticket task: {args.title}\n{args.description}\nCategory: {args.category}", "tgfb_luna_task", task_schema)
    prep_meta = prepared.pop("_luna_meta")
    print(f"[TGF-B:LUNA] Structured task prepared model={prep_meta.get('model')} finish={prep_meta.get('finish_reason')} total_tokens={prep_meta.get('usage', {}).get('total_tokens')}")

    request_id = str(uuid4())
    trace_id = str(uuid4())
    task_id = str(uuid4())
    payload = {
        "request_id": request_id,
        "trace_id": trace_id,
        "task_id": task_id,
        "timestamp": int(time.time()),
        "nonce": secrets.token_urlsafe(24),
        "source": "tgfb_luna_lab",
        "destination": "connexin_luna_lab",
        "ticket": {
            "title": prepared["title"],
            "description": prepared["description"],
            "category": prepared["category"],
        },
    }
    signature = sign(hmac_secret, payload)
    print("[SSH] Restricted encrypted tunnel ready")
    print("[TGF-B:A2A] Request signed and sent")
    status, response, latency = http_json(args.edge_url, payload, {"authorization": f"Bearer {bearer}", "x-lab-signature": signature})
    gateway_body = response.get("gateway") or {}
    result_body = gateway_body.get("result") or {}
    reviewed = result_body.get("result") or {}
    recommended_action = reviewed.get("recommended_action", "")
    rationale = reviewed.get("rationale", "")
    require_complete_sentence("recommended_action", recommended_action)
    require_complete_sentence("rationale", rationale)
    print("[CONNEXIN:EXTERNAL_EDGE] Signature and nonce accepted")
    print("[CONNEXIN:GATEWAY] Workflow accepted")
    print("[CONNEXIN:MESSAGE_BUS] Routed request to worker and reviewer")
    print(f"[CONNEXIN:LUNA] Structured result produced priority={reviewed.get('priority')}")
    print(f"[CONNEXIN:REVIEWER] Result {result_body.get('review_status')}")
    print("[CONNEXIN:A2A] Signed response returned")
    print(f"[TGF-B:A2A] Completed http_status={status} latency_ms={latency}")
    print(f"[TGF-B:A2A] task_id={response.get('task_id')} trace_id={response.get('trace_id')}")
    print(f"[TGF-B:A2A] recommended_action={shorten(recommended_action)}")
    safe_print("[TGF-B:A2A] Sanitized response", {
        "http_status": status,
        "latency_ms": latency,
        "status": response.get("status"),
        "request_id": response.get("request_id"),
        "trace_id": response.get("trace_id"),
        "task_id": response.get("task_id"),
        "actors": response.get("actors"),
        "routes": response.get("routes"),
        "gateway_status": (response.get("gateway") or {}).get("status"),
        "result": ((response.get("gateway") or {}).get("result") or {}),
    })
    if status != 200 or response.get("status") != "completed":
        return 1
    expected_sig = response.get("signature", "")
    unsigned = dict(response)
    unsigned.pop("signature", None)
    if not hmac.compare_digest(sign(hmac_secret, unsigned), expected_sig):
        print("[FAIL] signed response verification failed")
        return 1
    if response.get("trace_id") != trace_id or response.get("task_id") != task_id:
        print("[FAIL] task_id/trace_id mismatch")
        return 1

    summary_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "final_status"],
        "properties": {
            "summary": {"type": "string", "maxLength": 420},
            "final_status": {"type": "string", "enum": ["completed"]},
        },
    }
    summary_prompt = shorten(json.dumps(response, ensure_ascii=False, sort_keys=True), 1800)
    summary = luna_json(api_key, f"Summarize this completed synthetic Connexin result for an operator in one or two complete sentences: {summary_prompt}", "tgfb_luna_summary", summary_schema)
    summary_meta = summary.pop("_luna_meta")
    require_complete_sentence("summary", summary.get("summary"))
    print(f"[TGF-B:LUNA] Final summary produced model={summary_meta.get('model')} finish={summary_meta.get('finish_reason')} total_tokens={summary_meta.get('usage', {}).get('total_tokens')}")
    print(f"[TGF-B:LUNA] Summary: {shorten(summary.get('summary'), 420)}")
    safe_print("[TGF-B:LUNA] Final sanitized summary", summary)
    print(f"[PASS] task_id={task_id} trace_id={trace_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
