#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "distribution"
sys.path.insert(0, str(DIST))
from signing_tools import minisign_sign, validate_signature_file  # noqa: E402


FINGERPRINT = "01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349"
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)[.](0|[1-9][0-9]*)[.](0|[1-9][0-9]*)(?:[-]([0-9A-Za-z.-]+))?$")
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,180}$")


def out(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    out("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    out("PASS", message)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_version(value: str) -> str:
    match = VERSION_RE.fullmatch(value)
    if not match:
        fail("invalid version")
    prerelease = match.group(4)
    if prerelease:
        for ident in prerelease.split("."):
            if not ident or not re.fullmatch(r"[0-9A-Za-z-]+", ident):
                fail("invalid version")
            if ident.isdigit() and len(ident) > 1 and ident.startswith("0"):
                fail("invalid version")
    return value


def validate_segment(name: str, value: str, allowed: set[str] | None = None) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value) or not SAFE_NAME_RE.fullmatch(value):
        fail(f"invalid {name}")
    if allowed is not None and value not in allowed:
        fail(f"unsupported {name}")
    return value


def reject_unsafe(path: Path, label: str) -> None:
    require(path.exists(), f"{label} exists")
    require(not path.is_symlink(), f"{label} is not a symlink")
    require(path.is_file(), f"{label} is a regular file")
    for current in (path, path.parent):
        mode = stat.S_IMODE(current.stat().st_mode)
        require(not (mode & 0o002), f"{label} path is not world-writable: {current}")


def validate_url(base_url: str, *, allow_http_test: bool) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in base_url):
        fail("invalid base URL")
    if base_url.endswith("/"):
        base_url = base_url[:-1]
    if base_url.startswith("https://"):
        return base_url
    if allow_http_test and base_url.startswith("http://127.0.0.1:"):
        return base_url
    if allow_http_test and base_url.startswith("http://localhost:"):
        return base_url
    fail("production base URL must use HTTPS")


def copy_public(src: Path, dest: Path, mode: int = 0o644) -> None:
    reject_unsafe(src, src.name)
    shutil.copy2(src, dest)
    dest.chmod(mode)


def installer_script(index_url: str, allow_http_test: bool) -> str:
    test_default = "1" if allow_http_test else "0"
    return f"""#!/usr/bin/env bash
set -Eeuo pipefail

INDEX_URL={json.dumps(index_url)}
PINNED_KEY_SHA256={json.dumps(FINGERPRINT)}
ALLOW_HTTP_TEST=${{CONNEXIN_ONLINE_BOOTSTRAP_ALLOW_HTTP:-{test_default}}}
MAX_INDEX_BYTES=$((1024 * 1024))
MAX_ARCHIVE_BYTES=$((1024 * 1024 * 1024))

fail() {{ printf 'FAIL: %s\\n' "$1" >&2; exit 1; }}
info() {{ printf 'INFO: %s\\n' "$1"; }}
pass() {{ printf 'PASS: %s\\n' "$1"; }}

case "$(uname -s)" in Linux) ;; *) fail "Linux is required";; esac
case "$(uname -m)" in x86_64|amd64) ARCH="x86_64";; *) fail "unsupported architecture: $(uname -m)";; esac

for cmd in curl python3 minisign zstd tar sha256sum docker; do
  command -v "$cmd" >/dev/null 2>&1 || fail "missing required dependency: $cmd"
done
docker compose version >/dev/null 2>&1 || fail "missing required dependency: docker compose"

if [[ "$ALLOW_HTTP_TEST" == "1" ]]; then
  CURL_PROTO=(--proto '=http,https')
else
  [[ "$INDEX_URL" == https://* ]] || fail "production installer requires HTTPS release index"
  CURL_PROTO=(--proto '=https' --tlsv1.2)
fi

WORKDIR="$(mktemp -d)"
LOCKDIR="${{XDG_CACHE_HOME:-$HOME/.cache}}/connexin"
mkdir -p "$LOCKDIR"
LOCK="$LOCKDIR/online-bootstrap.lock"
cleanup() {{ rm -rf "$WORKDIR"; }}
trap cleanup EXIT

if ! mkdir "$LOCK" 2>/dev/null; then
  fail "another Connexin bootstrap appears to be running"
fi
trap 'rm -rf "$LOCK"; cleanup' EXIT

download() {{
  local url="$1" out="$2" max="$3"
  if [[ "$ALLOW_HTTP_TEST" != "1" && "$url" != https://* ]]; then
    fail "refusing non-HTTPS URL"
  fi
  curl --fail --show-error --location "${{CURL_PROTO[@]}}" --max-filesize "$max" --output "$out" "$url"
  [[ -f "$out" && ! -L "$out" ]] || fail "download output is unsafe"
  local size
  size="$(wc -c < "$out")"
  [[ "$size" -le "$max" ]] || fail "download exceeds configured size bound"
}}

download "$INDEX_URL" "$WORKDIR/release-index.json" "$MAX_INDEX_BYTES"
download "$INDEX_URL.minisig" "$WORKDIR/release-index.json.minisig" "$MAX_INDEX_BYTES"

python3 - "$WORKDIR/release-index.json" "$ARCH" "$PINNED_KEY_SHA256" "$ALLOW_HTTP_TEST" > "$WORKDIR/selected.json" <<'PY'
import json, sys
from urllib.parse import urlparse
path, arch, fingerprint, allow_http = sys.argv[1:5]
data = json.load(open(path, encoding="utf-8"))
if data.get("schema") != "connexin.online-release-index.v1":
    raise SystemExit("bad schema")
if data.get("public_key_sha256") != fingerprint:
    raise SystemExit("public key fingerprint mismatch")
releases = data.get("releases")
if not isinstance(releases, list):
    raise SystemExit("missing releases")
selected = None
for item in releases:
    if item.get("channel") == "stable" and item.get("edition") == "runtime" and item.get("architecture") == arch:
        if selected is None or item.get("version", "") > selected.get("version", ""):
            selected = item
if not selected:
    raise SystemExit("no matching stable runtime release")
for key in ("delivery_url", "signature_url", "checksum_url", "public_key_url"):
    parsed = urlparse(str(selected.get(key, "")))
    if allow_http == "1":
        if parsed.scheme not in {"http", "https"}:
            raise SystemExit("unsafe URL scheme")
    elif parsed.scheme != "https":
        raise SystemExit("unsafe URL scheme")
    if parsed.username or parsed.password:
        raise SystemExit("URL user-info is forbidden")
print(json.dumps(selected, sort_keys=True))
PY

python3 - "$WORKDIR/selected.json" <<'PY' > "$WORKDIR/urls.env"
import json, shlex, sys
item = json.load(open(sys.argv[1], encoding="utf-8"))
for key in ("delivery_url", "signature_url", "checksum_url", "public_key_url", "filename", "signature_filename", "checksum_filename", "version"):
    print(f"BOOT_{{key.upper()}}={{shlex.quote(str(item[key]))}}")
print(f"BOOT_SIZE_BYTES={{int(item['size_bytes'])}}")
print(f"BOOT_SHA256={{shlex.quote(str(item['sha256']))}}")
PY
. "$WORKDIR/urls.env"

download "$BOOT_PUBLIC_KEY_URL" "$WORKDIR/connexin-release.pub" "$MAX_INDEX_BYTES"
ACTUAL_KEY_SHA="$(python3 - "$WORKDIR/connexin-release.pub" <<'PY'
import hashlib, sys
text = open(sys.argv[1], encoding="utf-8").read()
lines = [line.strip() for line in text.splitlines() if line.strip()]
comments = [line for line in lines if line.startswith("untrusted comment:")]
keys = [line for line in lines if not line.startswith("untrusted comment:")]
if len(keys) != 1 or not keys[0].startswith("R"):
    raise SystemExit("bad key")
canonical = "\\n".join(comments[:1] + [keys[0]]) + "\\n"
print(hashlib.sha256(canonical.encode()).hexdigest())
PY
)"
[[ "$ACTUAL_KEY_SHA" == "$PINNED_KEY_SHA256" ]] || fail "downloaded public-key fingerprint mismatch"
PUBKEY_VALUE="$(python3 - "$WORKDIR/connexin-release.pub" <<'PY'
import sys
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if line and not line.startswith("untrusted comment:"):
        print(line)
        break
PY
)"
minisign -Vm "$WORKDIR/release-index.json" -x "$WORKDIR/release-index.json.minisig" -P "$PUBKEY_VALUE" >/dev/null || fail "release index signature verification failed"
pass "release index signature verified"

download "$BOOT_DELIVERY_URL" "$WORKDIR/$BOOT_FILENAME" "$MAX_ARCHIVE_BYTES"
download "$BOOT_CHECKSUM_URL" "$WORKDIR/$BOOT_CHECKSUM_FILENAME" "$MAX_INDEX_BYTES"
download "$BOOT_SIGNATURE_URL" "$WORKDIR/$BOOT_SIGNATURE_FILENAME" "$MAX_INDEX_BYTES"
[[ "$(sha256sum "$WORKDIR/$BOOT_FILENAME" | awk '{{print $1}}')" == "$BOOT_SHA256" ]] || fail "delivery archive SHA-256 mismatch"
( cd "$WORKDIR" && sha256sum -c "$BOOT_CHECKSUM_FILENAME" --strict --ignore-missing >/dev/null ) || fail "delivery checksum file verification failed"
[[ "$(wc -c < "$WORKDIR/$BOOT_FILENAME")" -eq "$BOOT_SIZE_BYTES" ]] || fail "delivery archive size mismatch"
minisign -Vm "$WORKDIR/$BOOT_FILENAME" -x "$WORKDIR/$BOOT_SIGNATURE_FILENAME" -P "$PUBKEY_VALUE" >/dev/null || fail "delivery archive signature verification failed"
pass "delivery archive verified"

python3 - "$WORKDIR/$BOOT_FILENAME" <<'PY'
import sys, tarfile
with tarfile.open(sys.argv[1], "r:*") as tar:
    members = tar.getmembers()
    if len(members) > 64:
        raise SystemExit("too many archive members")
    total = 0
    for member in members:
        parts = member.name.split("/")
        if member.name.startswith("/") or ".." in parts or member.issym() or member.islnk():
            raise SystemExit("unsafe archive entry")
        total += max(member.size, 0)
        if total > 2 * 1024 * 1024 * 1024:
            raise SystemExit("archive extraction too large")
PY
mkdir "$WORKDIR/extracted"
tar --no-same-owner --no-same-permissions -xzf "$WORKDIR/$BOOT_FILENAME" -C "$WORKDIR/extracted"
KIT_DIR="$(find "$WORKDIR/extracted" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
[[ -n "$KIT_DIR" && -x "$KIT_DIR/install-connexin" ]] || fail "extracted installer missing"

( cd "$KIT_DIR" && ./install-connexin --expected-key-sha256 "$PINNED_KEY_SHA256" --install-release --start )
command -v connexin >/dev/null 2>&1 || export PATH="${{XDG_BIN_HOME:-$HOME/.local/bin}}:$PATH"
connexin verify
pass "Connexin online bootstrap completed"
connexin version
printf '\\nBasic commands:\\n  connexin status\\n  connexin verify\\n  connexin stop\\n'
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Connexin online bootstrap publish files")
    parser.add_argument("--version", default="0.3.2")
    parser.add_argument("--channel", choices=["stable"], default="stable")
    parser.add_argument("--edition", choices=["runtime"], default="runtime")
    parser.add_argument("--architecture", default="x86_64")
    parser.add_argument("--delivery-kit", default="distribution/delivery_kits/connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz")
    parser.add_argument("--public-key", default="distribution/delivery_kits/connexin-delivery-kit-0.3.2-stable-runtime-x86_64/connexin-release.pub")
    parser.add_argument("--base-url", required=True, help="HTTPS URL that will host /connexin files")
    parser.add_argument("--output-dir", default="distribution/publish/connexin")
    parser.add_argument("--allow-http-test", action="store_true")
    parser.add_argument("--sign", action="store_true")
    parser.add_argument("--minisign-secret-key")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()

    version = validate_version(args.version)
    channel = validate_segment("channel", args.channel, {"stable"})
    edition = validate_segment("edition", args.edition, {"runtime"})
    arch = validate_segment("architecture", args.architecture, {"x86_64"})
    base_url = validate_url(args.base_url, allow_http_test=args.allow_http_test)
    delivery = ROOT / args.delivery_kit
    checksum = delivery.with_suffix(delivery.suffix + ".sha256")
    signature = delivery.with_suffix(delivery.suffix + ".minisig")
    public_key = ROOT / args.public_key
    for label, path in (
        ("delivery archive", delivery),
        ("delivery checksum", checksum),
        ("delivery signature", signature),
        ("public key", public_key),
    ):
        reject_unsafe(path, label)
    expected_name = f"connexin-delivery-kit-{version}-{channel}-{edition}-{arch}.tar.gz"
    require(delivery.name == expected_name, "delivery archive filename matches release metadata")
    require(sha256_file(delivery) == checksum.read_text(encoding="utf-8").split()[0], "delivery checksum file matches archive")
    require(sha256_file(public_key) == FINGERPRINT, "public key fingerprint matches pinned value")

    out_dir = ROOT / args.output_dir
    if out_dir.exists() and not args.replace:
        fail("output directory exists; use --replace for an intentional local rebuild")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, mode=0o755)

    for src in (delivery, checksum, signature, public_key):
        copy_public(src, out_dir / src.name)

    index = {
        "schema": "connexin.online-release-index.v1",
        "generated_by": "distribution/maintainer/build_online_bootstrap.py",
        "public_key_sha256": FINGERPRINT,
        "releases": [
            {
                "version": version,
                "channel": channel,
                "edition": edition,
                "architecture": arch,
                "filename": delivery.name,
                "delivery_url": f"{base_url}/{delivery.name}",
                "sha256": sha256_file(delivery),
                "size_bytes": delivery.stat().st_size,
                "checksum_filename": checksum.name,
                "checksum_url": f"{base_url}/{checksum.name}",
                "signature_filename": signature.name,
                "signature_url": f"{base_url}/{signature.name}",
                "public_key_filename": public_key.name,
                "public_key_url": f"{base_url}/{public_key.name}",
                "public_key_sha256": FINGERPRINT,
            }
        ],
    }
    index_path = out_dir / "release-index.json"
    index_path.write_text(json.dumps(index, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    index_path.chmod(0o644)
    install_path = out_dir / "install"
    install_path.write_text(installer_script(f"{base_url}/release-index.json", args.allow_http_test), encoding="utf-8")
    install_path.chmod(0o755)

    if args.sign:
        if not args.minisign_secret_key:
            fail("--sign requires --minisign-secret-key")
        sig_path = index_path.with_suffix(index_path.suffix + ".minisig")
        minisign_sign(index_path, Path(args.minisign_secret_key), sig_path)
        validate_signature_file(sig_path)
    else:
        out("INFO", "release index left unsigned; production publishing requires --sign")
    out("PASS", f"online bootstrap publish directory prepared: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
