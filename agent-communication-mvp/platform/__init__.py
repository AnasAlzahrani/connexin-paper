"""Compatibility wrapper for the local platform app package.

This project has a `platform/app` directory. Python also ships a standard
library module named `platform`, so this package re-exports stdlib platform
attributes before exposing local submodules.
"""

from __future__ import annotations

import importlib.util
import sysconfig
from pathlib import Path

_stdlib_platform = Path(sysconfig.get_path("stdlib")) / "platform.py"
_spec = importlib.util.spec_from_file_location("_stdlib_platform", _stdlib_platform)
if _spec and _spec.loader:
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    for _name in dir(_module):
        if _name not in globals():
            globals()[_name] = getattr(_module, _name)
