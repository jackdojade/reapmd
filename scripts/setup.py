#!/usr/bin/env python3
# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Thin compatibility launcher for reapmd.setup_env."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = ROOT / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from reapmd.setup_env import (  # noqa: E402,F401
    export_models_archive,
    export_third_party_licenses,
    import_models_archive,
    init_dirs,
    install_deps,
    main as _setup_main,
    prefetch_models,
)


def main() -> int:
    return _setup_main(default_root=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
