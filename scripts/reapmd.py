#!/usr/bin/env python3
# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Thin compatibility launcher for reapmd.cli."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = ROOT / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from reapmd.cli import main as _cli_main  # noqa: E402


def main() -> int:
    return _cli_main(workspace_root=ROOT, launcher_script=Path(__file__).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
