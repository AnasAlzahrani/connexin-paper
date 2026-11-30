#!/usr/bin/env python3
import subprocess
from pathlib import Path

from portable_common import compose_args, compose_environment

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    return subprocess.run(
        compose_args("up", "-d", "--build"),
        cwd=ROOT,
        env=compose_environment(require_secrets=True),
        shell=False,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
