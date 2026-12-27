# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Thin compatibility shim re-exporting reapmd.converter."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from reapmd.converter import *  # noqa: E402,F401,F403
from reapmd.converter import CONVERTER_VERSION, convert_batch  # noqa: E402,F401
