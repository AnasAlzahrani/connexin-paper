#!/usr/bin/env python3
import argparse
import shutil
import subprocess
from pathlib import Path

from portable_common import compose_args, compose_environment

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Stop only this Connexin portable Compose project.")
    parser.add_argument("--delete-data", action="store_true", help="delete deployment-local data and output directories")
    parser.add_argument("--delete-volumes", action="store_true", help="delete Compose named volumes, including the message bus ledger")
    args = parser.parse_args()
    down_args = ["down"]
    if args.delete_volumes:
        down_args.append("-v")
    result = subprocess.run(
        compose_args(*down_args),
        cwd=ROOT,
        env=compose_environment(require_secrets=False),
        shell=False,
        check=False,
    )
    if result.returncode != 0:
        return result.returncode
    if args.delete_data:
        for name in ("data", "output"):
            path = ROOT / name
            if path.exists():
                shutil.rmtree(path)
                print(f"DELETED: {name}")
    else:
        print("Persistent data and named volumes preserved. Use --delete-data and --delete-volumes for explicit destructive cleanup.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
