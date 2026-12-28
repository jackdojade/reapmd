# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Cross-platform offline runtime and Docling model cache discovery."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

FIGURE_CLASSIFIER_PREFIX = "docling-project--DocumentFigureClassifier-"
DEFAULT_FIGURE_CLASSIFIER_DIRNAME = "docling-project--DocumentFigureClassifier-v2.5"

REQUIRED_MODEL_SUBDIRS = (
    "docling-project--docling-layout-heron",
    "docling-project--docling-models",
    "docling-project--CodeFormulaV2",
    DEFAULT_FIGURE_CLASSIFIER_DIRNAME,
    "RapidOcr",
)

PROPRIETARY_FONT_EXTS = (".ttf", ".ttc", ".otf")

_REQUIRED_STATIC_MODEL_FILES = (
    ("docling-project--docling-layout-heron/model.safetensors",),
    (
        "docling-project--docling-models/model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
        "docling-project--docling-models/model_artifacts/tableformer/accurate/tableformer_accurate.pt",
    ),
    ("docling-project--CodeFormulaV2/model.safetensors",),
)


def _figure_classifier_version_key(dirname: str) -> tuple[tuple[int, ...], str]:
    """Return a sortable key preferring higher semantic versions (e.g. v2.5 > v2.0)."""
    suffix = dirname[len(FIGURE_CLASSIFIER_PREFIX) :]
    nums = tuple(int(part) for part in re.findall(r"\d+", suffix))
    return (nums, dirname)


def find_figure_classifier_dir(models_dir: Path | None) -> Path | None:
    """Locate the highest-version cached DocumentFigureClassifier-* directory with weights."""
    if models_dir is None or not models_dir.is_dir():
        return None
    candidates: list[Path] = []
    for entry in models_dir.iterdir():
        if not entry.is_dir() or not entry.name.startswith(FIGURE_CLASSIFIER_PREFIX):
            continue
        if any(
            (entry / weight_name).is_file() and (entry / weight_name).stat().st_size > 0
            for weight_name in ("model.safetensors", "pytorch_model.bin")
        ):
            candidates.append(entry)
    if not candidates:
        return None
    candidates.sort(key=lambda p: _figure_classifier_version_key(p.name), reverse=True)
    return candidates[0]


def resolve_required_model_subdirs(models_dir: Path | None) -> list[str]:
    """Return the 5 required model subdirs, matching the cached DocumentFigureClassifier version."""
    fig_dir = find_figure_classifier_dir(models_dir)
    fig_name = fig_dir.name if fig_dir is not None else DEFAULT_FIGURE_CLASSIFIER_DIRNAME
    return [
        fig_name if name.startswith(FIGURE_CLASSIFIER_PREFIX) else name
        for name in REQUIRED_MODEL_SUBDIRS
    ]


def detect_repo_root(start: Path | None = None) -> Path | None:
    """Return the reapmd source checkout root if running from a repository, else None."""
    probe = (start or Path(__file__).resolve()).resolve()
    candidates = [probe, *probe.parents]
    for candidate in candidates:
        if (
            (candidate / "pyproject.toml").is_file()
            and (candidate / "SKILL.md").is_file()
            and (candidate / "src" / "reapmd").is_dir()
        ):
            return candidate
    return None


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

    root = workspace_root or detect_repo_root()
    if root is not None:
        local_venv_candidates = [
            root / ".venv" / "bin" / "python",
            root / ".venv" / "bin" / "python3",
            root / ".venv" / "Scripts" / "python.exe",
        ]
        for candidate in local_venv_candidates:
            if _can_import_in_python(candidate, module_name):
                return candidate

    seen: set[Path] = set()
    tool_hints = (uv_tool_hint,) if uv_tool_hint != "docling" else ("reapmd", "docling")
    for hint in tool_hints:
        for candidate in _uv_tool_python_candidates(hint):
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

    root = workspace_root or detect_repo_root()
    candidates: list[Path] = []
    if root is not None:
        candidates.append(root / ".models" / "docling")
    candidates.append(Path.home() / ".cache" / "docling" / "models")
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


def find_proprietary_fonts(models_dir: Path | None) -> list[str]:
    """Return sorted relative POSIX paths of any font files inside RapidOcr/."""
    if models_dir is None or not models_dir.is_dir():
        return []
    rapid_dir = models_dir / "RapidOcr"
    if not rapid_dir.is_dir():
        return []
    found: list[str] = []
    for item in sorted(rapid_dir.rglob("*")):
        if item.is_file() and item.suffix.lower() in PROPRIETARY_FONT_EXTS:
            found.append(item.relative_to(models_dir).as_posix())
    return found


def _fallback_check_rapidocr_files(rapid_dir: Path) -> list[str]:
    """Fallback check verifying non-empty det, cls, and rec checkpoint files exist."""
    if not rapid_dir.is_dir():
        return ["RapidOcr"]
    files = [
        p
        for p in rapid_dir.rglob("*")
        if p.is_file()
        and p.suffix.lower() in (".onnx", ".pth", ".pt", ".pdiparams", ".pdmodel")
        and p.stat().st_size > 0
    ]
    missing: list[str] = []
    for token in ("det", "cls", "rec"):
        if not any(token in p.name.lower() for p in files):
            missing.append(f"RapidOcr/*{token}*")
    return missing


def _check_rapidocr_artifacts(models_dir: Path, py_exe: Path | None) -> list[str]:
    """Validate RapidOCR checkpoints version-accurately against the Docling runtime."""
    rapid_dir = models_dir / "RapidOcr"
    if not rapid_dir.is_dir():
        return ["RapidOcr"]
    if py_exe is None or not py_exe.is_file():
        return _fallback_check_rapidocr_files(rapid_dir)

    probe_code = (
        "import importlib.util, json, sys\n"
        "from pathlib import Path\n"
        "rapid_dir = Path(sys.argv[1])\n"
        "try:\n"
        "    import docling.models.stages.ocr.rapid_ocr_model as rm\n"
        "except Exception:\n"
        "    print(json.dumps({'mode': 'fallback'}))\n"
        "    raise SystemExit(0)\n"
        "if not hasattr(rm, '_rapidocr_artifacts'):\n"
        "    print(json.dumps({'mode': 'fallback'}))\n"
        "    raise SystemExit(0)\n"
        "backend = 'onnxruntime' if importlib.util.find_spec('onnxruntime') else 'torch'\n"
        "resolved = rm._resolve_rapidocr(rm._RAPIDOCR_DEFAULT_LANGUAGE, backend)\n"
        "engine = rm._backend_to_engine_type(backend)\n"
        "artifacts = rm._rapidocr_artifacts(\n"
        "    rapid_dir, engine, resolved.ppocr_version, resolved.rapidocr_code,\n"
        "    model_size=rm._RAPIDOCR_MODEL_TYPE,\n"
        ")\n"
        "missing = []\n"
        "for art in artifacts.values():\n"
        "    for dest in art.files:\n"
        "        if not dest.is_file() or dest.stat().st_size == 0:\n"
        "            missing.append(str(dest.relative_to(rapid_dir.parent)))\n"
        "print(json.dumps({'mode': 'exact', 'backend': backend, 'missing': missing}))\n"
    )
    try:
        res = subprocess.run(
            [str(py_exe), "-c", probe_code, str(rapid_dir)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if res.returncode == 0 and res.stdout.strip():
            payload = json.loads(res.stdout.strip().splitlines()[-1])
            if payload.get("mode") == "exact":
                return list(payload.get("missing", []))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return _fallback_check_rapidocr_files(rapid_dir)


def check_models_complete(
    models_dir: Path | None,
    py_exe: Path | None = None,
) -> tuple[bool, list[str]]:
    """Verify concrete offline Docling and RapidOCR model checkpoint files exist."""
    if models_dir is None or not models_dir.is_dir():
        return False, list(REQUIRED_MODEL_SUBDIRS)

    missing: list[str] = []
    for alternatives in _REQUIRED_STATIC_MODEL_FILES:
        if not any((models_dir / rel).is_file() and (models_dir / rel).stat().st_size > 0 for rel in alternatives):
            missing.append(alternatives[0])

    if find_figure_classifier_dir(models_dir) is None:
        missing.append(f"{DEFAULT_FIGURE_CLASSIFIER_DIRNAME}/model.safetensors")

    missing.extend(_check_rapidocr_artifacts(models_dir, py_exe))
    return len(missing) == 0, missing
