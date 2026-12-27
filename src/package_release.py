#!/usr/bin/env python3
# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Build clean, portable deployment deliverables in ./private/release/."""

from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VERSION = "1.2.3"

INCLUDE_FILES = (
    "LICENSE",
    "LICENSE-COMMERCIAL.md",
    "CONTRIBUTING.md",
    "NOTICE",
    "README.md",
    "SKILL.md",
    "pyproject.toml",
    ".gitignore",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    "assets/logo-horizontal-transparent-dark-text.svg",
    "assets/logo-horizontal-transparent-light-text.svg",
)
MANDATORY_FILES = ("LICENSE", "LICENSE-COMMERCIAL.md", "NOTICE")
MANDATORY_LICENSE_REFS = (
    "references/licenses/Apache-2.0.txt",
    "references/licenses/CDLA-Permissive-2.0.txt",
    "references/licenses/MODEL_NOTICES.md",
    "references/licenses/OFL-1.1.txt",
    "references/licenses/RAPIDOCR_MODEL_LICENSES.md",
)
INCLUDE_DIRS = ("src", "references")
EXCLUDE_PARTS = {"__pycache__", ".DS_Store", ".pytest_cache", "ste_glossary.txt"}


def _validate_release_inputs(root: Path) -> None:
    for rel in MANDATORY_FILES:
        path = root / rel
        if not path.is_file():
            raise FileNotFoundError(f"Mandatory release file is missing: {path}")
    notice_text = (root / "NOTICE").read_text(encoding="utf-8")
    if "Required Notice:" not in notice_text:
        raise ValueError("NOTICE must include a plain-text line starting with 'Required Notice:'.")
    for rel in MANDATORY_LICENSE_REFS:
        path = root / rel
        if not path.is_file():
            raise FileNotFoundError(f"Mandatory license reference file is missing: {path}")


def build_release_zip(version: str = DEFAULT_VERSION) -> Path:
    _validate_release_inputs(ROOT)
    release_dir = ROOT / "private" / "release"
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


def build_pypi_distributions(release_dir: Path) -> None:
    release_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(release_dir)],
        cwd=ROOT,
        check=True,
    )
    print(f"Built PyPI sdist and wheel in {release_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build portable reapmd release deliverables in ./private/release/."
    )
    parser.add_argument("--version", default=DEFAULT_VERSION, help=f"Release version string (default: {DEFAULT_VERSION})")
    parser.add_argument(
        "--with-pypi",
        action="store_true",
        help="Also build PyPI sdist and wheel directly into ./private/release/ (no ./dist/).",
    )
    args = parser.parse_args()
    zip_path = build_release_zip(version=args.version)
    if args.with_pypi:
        build_pypi_distributions(zip_path.parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
