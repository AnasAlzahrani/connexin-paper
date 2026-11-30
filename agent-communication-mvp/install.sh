#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf 'agentcom-install: %s\n' "$*" >&2
  exit 1
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || fail "required command not found: $1"
}

case "$(uname -s)" in
  Linux) ;;
  *) fail "Linux host required" ;;
esac

require_cmd python3
require_cmd sha256sum
require_cmd tar

: "${AGENTCOM_RELEASE_URL:?set AGENTCOM_RELEASE_URL to a pinned AgentCom release archive URL}"
: "${AGENTCOM_RELEASE_SHA256:?set AGENTCOM_RELEASE_SHA256 to the pinned release SHA-256}"

if ! [[ "$AGENTCOM_RELEASE_SHA256" =~ ^[0-9a-fA-F]{64}$ ]]; then
  fail "AGENTCOM_RELEASE_SHA256 must be exactly 64 hex characters"
fi

work_dir="$(mktemp -d "${TMPDIR:-/tmp}/agentcom-install.XXXXXX")"
cleanup() {
  python3 -c 'import shutil, sys; shutil.rmtree(sys.argv[1], ignore_errors=True)' "$work_dir"
}
trap cleanup EXIT

archive="$work_dir/agentcom-release.tar.gz"
extract_dir="$work_dir/release"
mkdir -p "$extract_dir"

case "$AGENTCOM_RELEASE_URL" in
  file://*)
    cp "${AGENTCOM_RELEASE_URL#file://}" "$archive"
    ;;
  http://*|https://*)
    require_cmd curl
    curl -fsSL "$AGENTCOM_RELEASE_URL" -o "$archive"
    ;;
  *)
    fail "AGENTCOM_RELEASE_URL must use file://, http://, or https://"
    ;;
esac

actual_sha="$(sha256sum "$archive" | awk '{print $1}')"
if [ "$actual_sha" != "$(printf '%s' "$AGENTCOM_RELEASE_SHA256" | tr 'A-F' 'a-f')" ]; then
  fail "release checksum mismatch"
fi

tar -tzf "$archive" >/dev/null
tar -xzf "$archive" -C "$extract_dir"

release_root=""
for entry in "$extract_dir"/*; do
  [ -e "$entry" ] || continue
  if [ -n "$release_root" ] || [ ! -d "$entry" ]; then
    fail "verified release archive has unexpected top-level layout"
  fi
  release_root="$entry"
done
[ -n "$release_root" ] || fail "verified release archive is empty"

installer="$release_root/agentcom_installer.py"
[ -f "$installer" ] || fail "verified release does not contain agentcom_installer.py"

installer_args=(python3 "$installer" --release-archive "$archive" --release-sha256 "$AGENTCOM_RELEASE_SHA256")
if [ "${AGENTCOM_RELEASE_ID:-}" ]; then
  installer_args+=(--release-id "$AGENTCOM_RELEASE_ID")
fi
if [ "${AGENTCOM_UPDATE_MANIFEST_URL:-}" ]; then
  installer_args+=(--update-manifest-url "$AGENTCOM_UPDATE_MANIFEST_URL")
fi
if [ "${AGENTCOM_PAIRING_URL:-}" ]; then
  installer_args+=(--pairing-url "$AGENTCOM_PAIRING_URL")
fi
if [ "${AGENTCOM_PAIRING_CA_SHA256:-}" ]; then
  installer_args+=(--pairing-ca-sha256 "$AGENTCOM_PAIRING_CA_SHA256")
fi
if [ "${AGENTCOM_PAIRING_TIMEOUT:-}" ]; then
  installer_args+=(--pairing-timeout "$AGENTCOM_PAIRING_TIMEOUT")
fi
installer_args+=("$@")
if [ -r /dev/tty ] && { : < /dev/tty; } 2>/dev/null; then
  exec "${installer_args[@]}" < /dev/tty
fi
exec "${installer_args[@]}"
