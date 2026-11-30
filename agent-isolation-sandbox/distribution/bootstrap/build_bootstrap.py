#!/usr/bin/env python3
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipapp
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "distribution"
sys.path.insert(0, str(DIST))
from signing_tools import minisign_sign, validate_signature_file  # noqa: E402
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)[.](0|[1-9][0-9]*)[.](0|[1-9][0-9]*)(?:[-]([0-9A-Za-z.-]+))?$")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, shell=False, check=False, timeout=120)


def validate_version(value: str) -> str:
    match = VERSION_RE.fullmatch(value)
    if not match:
        raise SystemExit("FAIL: invalid version")
    prerelease = match.group(4)
    if prerelease:
        for ident in prerelease.split("."):
            if not ident or not re.fullmatch(r"[0-9A-Za-z-]+", ident):
                raise SystemExit("FAIL: invalid version")
            if ident.isdigit() and len(ident) > 1 and ident.startswith("0"):
                raise SystemExit("FAIL: invalid version")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone Connexin recipient CLI artifact")
    parser.add_argument("--version", default="0.1.0-signed-bundle")
    parser.add_argument("--output-dir", default="distribution/bootstrap/artifacts")
    parser.add_argument("--sign", action="store_true")
    parser.add_argument("--minisign-secret-key")
    args = parser.parse_args()
    version = validate_version(args.version)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stage = out / "connexin_cli"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    shutil.copy2(DIST / "connexin", stage / "__main__.py")
    (stage / "connexin_build_info.py").write_text(
        "CLI_VERSION = " + json.dumps(version) + "\n",
        encoding="utf-8",
    )
    artifact = out / f"connexin-cli-{version}.pyz"
    zipapp.create_archive(stage, artifact, interpreter="/usr/bin/env python3")
    checksum = sha256(artifact)
    checksum_path = artifact.with_suffix(artifact.suffix + ".sha256")
    checksum_path.write_text(f"{checksum}  {artifact.name}\n", encoding="utf-8")
    if args.sign:
        if not shutil.which("minisign") or not args.minisign_secret_key:
            raise SystemExit("FAIL: Minisign and --minisign-secret-key are required for signing")
        signature = artifact.with_suffix(artifact.suffix + ".minisig")
        minisign_sign(artifact, Path(args.minisign_secret_key), signature)
        validate_signature_file(signature)
    shutil.rmtree(stage)
    print(f"PASS: bootstrap artifact created: {artifact}")
    print(f"PASS: checksum created: {checksum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
