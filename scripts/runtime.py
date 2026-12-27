# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Thin compatibility shim re-exporting reapmd.runtime."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from reapmd.runtime import (  # noqa: E402,F401
    PROPRIETARY_FONT_EXTS,
    REQUIRED_MODEL_SUBDIRS,
    check_models_complete,
    detect_repo_root,
    find_docling_models,
    find_docling_python,
    find_proprietary_fonts,
    find_python_with_module,
)
