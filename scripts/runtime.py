# Required Notice: Copyright 2026 Viktar Hryhoryeu
"""Cross-platform offline runtime and Docling model cache discovery."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

REQUIRED_MODEL_SUBDIRS = (
    "docling-project--docling-layout-heron",
    "docling-project--docling-models",
    "docling-project--CodeFormulaV2",
)


def _can_import_in_python(py_exe: Path, module_name: str) -> bool:
    if not py_exe.is_file():
        return False
    try:
        res = subprocess.run(
            [str(py_exe), "-c", f"import {module_name}"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _uv_tool_python_candidates(tool_name: str) -> list[Path]:
    candidates: list[Path] = []
    tool_roots: list[Path] = []

    uv_tool_dir = os.environ.get("UV_TOOL_DIR")
    if uv_tool_dir:
        tool_roots.append(Path(uv_tool_dir) / tool_name)

    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        tool_roots.append(Path(xdg_data) / "uv" / "tools" / tool_name)

    tool_roots.append(Path.home() / ".local" / "share" / "uv" / "tools" / tool_name)

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        tool_roots.append(Path(local_app_data) / "uv" / "tools" / tool_name)

    for root in tool_roots:
        candidates.extend(
            [
                root / "bin" / "python",
                root / "bin" / "python3",
                root / "Scripts" / "python.exe",
            ]
        )

    cli_bin = shutil.which(tool_name)
    if cli_bin:
        bin_dir = Path(cli_bin).resolve().parent
        candidates.extend(
            [
                bin_dir / "python",
                bin_dir / "python3",
                bin_dir / "python.exe",
            ]
        )

    return candidates


def find_python_with_module(
    module_name: str,
    env_var: str | None = None,
    uv_tool_hint: str = "docling",
    workspace_root: Path | None = None,
) -> Path | None:
    """Locate a Python interpreter that can import *module_name*, cross-platform."""
    if env_var:
        env_val = os.environ.get(env_var)
        if env_val:
            p = Path(env_val).expanduser()
            if _can_import_in_python(p, module_name):
                return p

    if importlib.util.find_spec(module_name) is not None:
        return Path(sys.executable)

    root = workspace_root or Path(__file__).resolve().parent.parent
    local_venv_candidates = [
        root / ".venv" / "bin" / "python",
        root / ".venv" / "bin" / "python3",
        root / ".venv" / "Scripts" / "python.exe",
    ]
    for candidate in local_venv_candidates:
        if _can_import_in_python(candidate, module_name):
            return candidate

    seen: set[Path] = set()
    for candidate in _uv_tool_python_candidates(uv_tool_hint):
        resolved = candidate.expanduser()
        if resolved in seen:
            continue
        seen.add(resolved)
        if _can_import_in_python(resolved, module_name):
            return resolved

    return None


def find_docling_python(workspace_root: Path | None = None) -> Path | None:
    """Locate a Python interpreter with `docling` installed."""
    return find_python_with_module(
        "docling",
        env_var="DOCLING_PYTHON",
        uv_tool_hint="docling",
        workspace_root=workspace_root,
    )


def find_docling_models(workspace_root: Path | None = None) -> Path | None:
    """Locate the offline Docling model cache directory, cross-platform."""
    for env_var in ("DOCLING_MODELS", "DOCLING_ARTIFACTS_PATH"):
        val = os.environ.get(env_var)
        if val:
            p = Path(val).expanduser()
            if p.is_dir():
                return p

    root = workspace_root or Path(__file__).resolve().parent.parent
    candidates: list[Path] = [
        root / ".models" / "docling",
        Path.home() / ".cache" / "docling" / "models",
    ]
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        candidates.append(Path(xdg_cache) / "docling" / "models")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "docling" / "models")

    for candidate in candidates:
        if candidate.is_dir():
            return candidate

    return None


def check_models_complete(models_dir: Path | None) -> tuple[bool, list[str]]:
    """Verify that core offline Docling model directories exist."""
    if models_dir is None or not models_dir.is_dir():
        return False, list(REQUIRED_MODEL_SUBDIRS)
    missing = [sub for sub in REQUIRED_MODEL_SUBDIRS if not (models_dir / sub).is_dir()]
    return len(missing) == 0, missing
