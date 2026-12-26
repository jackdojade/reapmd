#!/usr/bin/env python3
# Required Notice: Copyright 2026 Viktar Hryhoryeu
"""Build a clean, portable deployment archive in ./release/."""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VERSION = "1.0.0"

INCLUDE_FILES = (
    "LICENSE",
    "NOTICE",
    "README.md",
    "SKILL.md",
    "pyproject.toml",
    ".gitignore",
    "input/.gitkeep",
    "output/.gitkeep",
)
INCLUDE_DIRS = ("scripts", "references")
EXCLUDE_PARTS = {"__pycache__", ".DS_Store", ".pytest_cache"}


def build_release_zip(version: str = DEFAULT_VERSION) -> Path:
    release_dir = ROOT / "release"
    release_dir.mkdir(parents=True, exist_ok=True)
    zip_path = release_dir / f"reapmd-v{version}.zip"
    prefix = f"reapmd-v{version}"

    added = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in INCLUDE_FILES:
            src = ROOT / rel
            if src.is_file():
                zf.write(src, f"{prefix}/{rel}")
                added += 1
        for d in INCLUDE_DIRS:
            dir_path = ROOT / d
            if not dir_path.is_dir():
                continue
            for item in sorted(dir_path.rglob("*")):
                if not item.is_file():
                    continue
                if any(part in EXCLUDE_PARTS for part in item.parts) or item.suffix in {".pyc", ".pyo"}:
                    continue
                rel = item.relative_to(ROOT).as_posix()
                zf.write(item, f"{prefix}/{rel}")
                added += 1

    print(f"Built {zip_path} ({added} files, {zip_path.stat().st_size / 1024:.1f} KB)")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build portable reapmd deployment zip in ./release/.")
    parser.add_argument("--version", default=DEFAULT_VERSION, help="Release version string (default: 1.0.0)")
    args = parser.parse_args()
    build_release_zip(version=args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
