#!/usr/bin/env python3
# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""OS-agnostic installer that links or copies the reapmd skill into agent skill directories."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_NAME = "reapmd"
REPO_DIR = Path(__file__).resolve().parent.parent

TARGET_ROOTS = (
    Path.home() / ".agents" / "skills",
    Path.home() / ".gemini" / "config" / "skills",
    Path.home() / ".codex" / "skills",
    Path.home() / ".claude" / "skills",
)

ALLOW_FILES = (
    "LICENSE",
    "LICENSE-COMMERCIAL.md",
    "CONTRIBUTING.md",
    "NOTICE",
    "README.md",
    "SKILL.md",
    "pyproject.toml",
    ".gitignore",
    "assets/logo.svg",
    "assets/logo-horizontal-transparent-dark-text.svg",
    "assets/logo-horizontal-transparent-light-text.svg",
)
ALLOW_DIRS = ("scripts", "references")
EXCLUDE_PARTS = {"__pycache__", ".DS_Store", ".pytest_cache", "ste_glossary.txt"}


def _copy_allowlist(src: Path, dst: Path) -> None:
    """Copy only clean skill files (never private/, .models/, .venv/, or .git/)."""
    dst.mkdir(parents=True, exist_ok=True)
    for rel in ALLOW_FILES:
        src_file = src / rel
        if src_file.is_file():
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
    for dir_name in ALLOW_DIRS:
        src_dir = src / dir_name
        if not src_dir.is_dir():
            continue
        for item in sorted(src_dir.rglob("*")):
            if not item.is_file():
                continue
            if any(part in EXCLUDE_PARTS for part in item.parts) or item.suffix in {".pyc", ".pyo"}:
                continue
            rel_item = item.relative_to(src)
            dst_item = dst / rel_item
            dst_item.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst_item)
    for required in ("LICENSE", "LICENSE-COMMERCIAL.md", "NOTICE"):
        if not (dst / required).is_file():
            raise FileNotFoundError(f"Mandatory license file missing after copy install: {dst / required}")


def _remove_existing(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
        return
    if not path.exists():
        return
    if os.name == "nt":
        is_junc = getattr(path, "is_junction", None)
        if callable(is_junc) and is_junc():
            os.rmdir(path)
            return
        try:
            os.rmdir(path)
            return
        except OSError:
            pass
    shutil.rmtree(path)


def _install_link_or_copy(src: Path, dst: Path) -> str:
    if os.name != "nt":
        os.symlink(src, dst)
        return "symlink"

    try:
        os.symlink(src, dst, target_is_directory=True)
        return "symlink"
    except OSError:
        pass

    try:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(dst), str(src)],
            check=True,
            capture_output=True,
            text=True,
        )
        return "junction"
    except (OSError, subprocess.CalledProcessError):
        pass

    _copy_allowlist(src, dst)
    return "copy"


def main() -> int:
    for root in TARGET_ROOTS:
        root.mkdir(parents=True, exist_ok=True)
        link = root / SKILL_NAME
        _remove_existing(link)
        mode = _install_link_or_copy(REPO_DIR, link)
        print(f"Installed ({mode}): {link} -> {REPO_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
