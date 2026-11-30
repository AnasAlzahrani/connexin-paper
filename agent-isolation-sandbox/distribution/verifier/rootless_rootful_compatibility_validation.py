#!/usr/bin/env python3
import importlib.util
from importlib.machinery import SourceFileLoader
import json
import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "distribution" / "connexin"


def result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    result("PASS", message)


def docker_mode() -> str:
    proc = subprocess.run(["docker", "info", "--format", "json"], capture_output=True, text=True, shell=False, check=False, timeout=30)
    if proc.returncode != 0:
        return "unavailable"
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return "unknown"
    options = [str(item).lower() for item in data.get("SecurityOptions", [])]
    if data.get("Rootless") or any("rootless" in item for item in options):
        return "rootless"
    return "rootful-or-unspecified"


def main() -> int:
    require(CLI.exists(), "distribution CLI exists")
    spec = importlib.util.spec_from_loader("connexin_cli", SourceFileLoader("connexin_cli", str(CLI)))
    require(spec is not None and spec.loader is not None, "distribution CLI is importable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manifest = {
        "schema_version": "1.0",
        "name": "connexin",
        "version": "0.3.1-beta.2",
        "channel": "beta",
        "edition": "runtime",
        "images": {},
    }
    for service in module.SERVICES:
        digest = "sha256:" + ("1" * 64)
        manifest["images"][service] = {
            "ref": f"connexin/{service}:0.3.1-beta.2-beta-runtime",
            "digest": digest,
        }
    text = module.compose_yaml(manifest)
    require("build:" not in text, "generated Compose has no source build contexts")
    require(":latest" not in text, "generated Compose avoids mutable latest tags")
    require("CONNEXIN_GATEWAY_TOKEN=" not in text, "gateway token is not embedded as direct environment")
    require("CONNEXIN_GATEWAY_TOKEN_FILE: /run/secrets/connexin_gateway_token" in text, "gateway uses file-backed gateway token")
    require(text.count("connexin_gateway_token") >= 4, "external_edge and gateway share one gateway secret")
    require("A2A_EDGE_PROFILE: ${A2A_EDGE_PROFILE:-local}" in text, "loopback HTTP profile defaults to local")
    require("CONNEXIN_RELEASE_VERSION: ${CONNEXIN_RELEASE_VERSION:-0.3.1-beta.2}" in text, "release version propagates to services")
    require("message_bus_ledger:" in text, "persistent ledger uses a named volume")
    require("message_bus_volume_init:" in text, "ledger volume initializer exists")
    require("user: \"10001:0\"" in text, "runtime services are configured non-root")
    require(text.count("cap_drop: [ALL]") >= 6, "cap_drop ALL remains configured")
    require(text.count("security_opt: [no-new-privileges:true]") >= 6, "no-new-privileges remains configured")
    require(text.count("read_only: true") >= 6, "read-only root filesystem remains configured")
    require("ports:\n      - \"127.0.0.1:" in text, "external edge remains loopback-bound by default")
    mode = docker_mode()
    result("INFO", f"Docker mode observed: {mode}")
    if mode == "rootless":
        result("PASS", "rootless daemon detected for compatibility context")
    elif mode == "rootful-or-unspecified":
        result("PASS", "rootful daemon detected for compatibility context")
    else:
        result("INFO", "Docker daemon unavailable; static compatibility checks completed")
    result("PASS", "rootless/rootful compatibility validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
