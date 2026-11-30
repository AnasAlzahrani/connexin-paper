#!/usr/bin/env sh
set -eu

usage() {
  echo "Usage: install.sh --artifact PATH --sha256 PATH [--signature PATH --public-key KEY] [--remove-cli]"
}

BIN_HOME="${XDG_BIN_HOME:-"$HOME/.local/bin"}"
ARTIFACT=""
CHECKSUM=""
SIGNATURE=""
PUBLIC_KEY=""
REMOVE=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --artifact) ARTIFACT="$2"; shift 2 ;;
    --sha256) CHECKSUM="$2"; shift 2 ;;
    --remove-cli) REMOVE=1; shift ;;
    --signature) SIGNATURE="$2"; shift 2 ;;
    --public-key) PUBLIC_KEY="$2"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) usage; exit 2 ;;
  esac
done

if [ "$REMOVE" -eq 1 ]; then
  rm -f "$BIN_HOME/connexin"
  echo "PASS: removed CLI only; deployment data preserved"
  exit 0
fi

[ -n "$ARTIFACT" ] && [ -n "$CHECKSUM" ] || { usage; exit 2; }
[ -f "$ARTIFACT" ] && [ -f "$CHECKSUM" ] || { echo "FAIL: artifact or checksum missing"; exit 1; }

case "$(stat -c %a "$BIN_HOME" 2>/dev/null || echo missing)" in
  missing) mkdir -p "$BIN_HOME"; chmod 700 "$BIN_HOME" ;;
  *2|*3|*6|*7) echo "FAIL: install target is group/world writable"; exit 1 ;;
esac

(cd "$(dirname "$ARTIFACT")" && sha256sum -c "$(realpath "$CHECKSUM")" >/dev/null) || {
  echo "FAIL: checksum verification failed"
  exit 1
}

if [ -n "$SIGNATURE" ] || [ -n "$PUBLIC_KEY" ]; then
  [ -n "$SIGNATURE" ] && [ -n "$PUBLIC_KEY" ] || { echo "FAIL: both --signature and --public-key are required"; exit 1; }
  command -v minisign >/dev/null 2>&1 || { echo "FAIL: Minisign is required for signature verification"; exit 1; }
  minisign -Vm "$ARTIFACT" -x "$SIGNATURE" -P "$(cat "$PUBLIC_KEY")" >/dev/null || {
    echo "FAIL: signature verification failed"
    exit 1
  }
fi

install -m 0755 "$ARTIFACT" "$BIN_HOME/connexin"
echo "PASS: installed connexin CLI to $BIN_HOME/connexin"
