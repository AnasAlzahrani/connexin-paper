#!/usr/bin/env python3
import secrets
import stat
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ENV_EXAMPLE = ROOT / ".env.portable.example"
ENV_FILE = ROOT / ".env.portable"
SECRETS_DIR = ROOT / "secrets"
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"

def write_private(path: Path, value: str) -> None:
    if path.exists():
        print(f"SKIP: {path.relative_to(ROOT)} already exists")
        return
    path.write_text(value, encoding="utf-8")
    path.chmod(0o640)
    print(f"CREATED: {path.relative_to(ROOT)} mode 640")


def main() -> int:
    SECRETS_DIR.mkdir(mode=0o700, exist_ok=True)
    SECRETS_DIR.chmod(0o700)
    OUTPUT_DIR.mkdir(exist_ok=True)

    gateway_token = secrets.token_urlsafe(48)
    allowed_token = secrets.token_urlsafe(48)
    forbidden_token = secrets.token_urlsafe(48)

    if not ENV_FILE.exists():
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        ENV_FILE.write_text(text, encoding="utf-8")
        ENV_FILE.chmod(0o600)
        print("CREATED: .env.portable mode 600")
    else:
        mode = stat.S_IMODE(ENV_FILE.stat().st_mode)
        if mode != 0o600:
            ENV_FILE.chmod(0o600)
            print("FIXED: .env.portable mode 600")
        else:
            print("SKIP: .env.portable already exists")

    write_private(SECRETS_DIR / "connexin_gateway_token", gateway_token + "\n")
    write_private(SECRETS_DIR / "a2a_edge_allowed_token", allowed_token + "\n")
    write_private(SECRETS_DIR / "a2a_edge_forbidden_token", forbidden_token + "\n")
    print("Secrets were generated locally and were not printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
