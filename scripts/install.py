#!/usr/bin/env python3
# Required Notice: Copyright 2026 Viktar Hryhoryeu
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

COPY_IGNORE = shutil.ignore_patterns(
    ".venv",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".DS_Store",
    "release",
    "*.pyc",
    "*.pyo",
)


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

    shutil.copytree(src, dst, ignore=COPY_IGNORE)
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
