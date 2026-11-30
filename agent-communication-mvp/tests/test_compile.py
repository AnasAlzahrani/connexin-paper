from __future__ import annotations

import compileall
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CompileTests(unittest.TestCase):
    def test_python_syntax_compilation(self) -> None:
        paths = ["agentcom_peer", "agents", "connectors", "platform", "router", "sdk", "shared", "tests"]
        self.assertTrue(compileall.compile_dir(str(ROOT), quiet=1, rx=None, maxlevels=10))
        for path in paths:
            self.assertTrue((ROOT / path).exists())


if __name__ == "__main__":
    unittest.main()
