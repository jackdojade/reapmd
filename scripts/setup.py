#!/usr/bin/env python3
# Required Notice: Copyright 2026 Viktar Hryhoryeu
"""Cross-platform setup and offline model bundle manager for reapmd.

Usage:
    python3 scripts/setup.py
    python3 scripts/setup.py --prefetch-models
    python3 scripts/setup.py --export-models ./release/reapmd-models.tar.gz
    python3 scripts/setup.py --import-models ./release/reapmd-models.tar.gz
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.runtime import check_models_complete, find_docling_models, find_docling_python

WORKSPACE_DIRS = ("input", "output", "scripts", "release")
PACKAGES = ("docling>=2.0.0", "pypdfium2>=4.0.0", "pillow>=10.0.0")


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(f"  $ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def init_dirs(root: Path) -> list[str]:
    created: list[str] = []
    for rel in WORKSPACE_DIRS:
        p = root / rel
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            created.append(rel)
    return created


def install_deps(root: Path, use_pip: bool = False) -> Path:
    existing = find_docling_python(workspace_root=root)
    if existing is not None:
        print(f"[setup] Found existing Docling runtime: {existing}")
        return existing

    uv_bin = None if use_pip else shutil.which("uv")
    venv_dir = root / ".venv"
    if uv_bin and (root / "pyproject.toml").is_file():
        print("[setup] Installing dependencies via uv into .venv/...")
        _run([uv_bin, "sync"], cwd=root)
        py_exe = _venv_python(venv_dir)
        if py_exe.is_file():
            return py_exe

    print("[setup] Creating virtual environment (.venv/) and installing via pip...")
    if not _venv_python(venv_dir).is_file():
        venv.create(venv_dir, with_pip=True)
    py_exe = _venv_python(venv_dir)
    _run([str(py_exe), "-m", "pip", "install", "--upgrade", "pip"], cwd=root)
    _run([str(py_exe), "-m", "pip", "install", *PACKAGES], cwd=root)
    return py_exe


def prefetch_models(py_exe: Path, target_dir: Path) -> None:
    """Download Docling layout, table, formula, and OCR models once for offline use."""
    target_dir.mkdir(parents=True, exist_ok=True)
    print(f"[setup] Prefetching offline Docling models into {target_dir}...")
    code = (
        "from pathlib import Path; "
        "from docling.utils.model_downloader import download_models; "
        f"download_models(output_dir=Path({str(target_dir)!r}), with_rapidocr=True, with_code_formula=True)"
    )
    _run([str(py_exe), "-c", code], cwd=ROOT)


def export_models_archive(models_dir: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[setup] Exporting offline models from {models_dir} to {archive_path}...")
    with tarfile.open(archive_path, "w:gz") as tf:
        tf.add(models_dir, arcname="models")
    sz_mb = archive_path.stat().st_size / (1024 * 1024)
    print(f"[setup] Exported {archive_path} ({sz_mb:.1f} MB)")


def import_models_archive(archive_path: Path, target_dir: Path) -> None:
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    print(f"[setup] Importing offline models from {archive_path} into {target_dir}...")
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        for m in members:
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                raise ValueError(f"Unsafe archive member path: {m.name}")
        tf.extractall(path=target_dir.parent)
    extracted = target_dir.parent / "models"
    if extracted != target_dir and extracted.is_dir():
        if target_dir.exists():
            shutil.rmtree(target_dir)
        extracted.rename(target_dir)
    print(f"[setup] Imported models to {target_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Setup reapmd workspace, runtime, and offline models.")
    parser.add_argument("--root", type=Path, default=ROOT, help="Workspace root directory")
    parser.add_argument("--use-pip", action="store_true", help="Force venv + pip instead of uv")
    parser.add_argument("--skip-install", action="store_true", help="Skip Python dependency installation")
    parser.add_argument("--prefetch-models", action="store_true", help="Download Docling models once for offline use")
    parser.add_argument("--export-models", type=Path, default=None, help="Export cached models to a .tar.gz bundle")
    parser.add_argument("--import-models", type=Path, default=None, help="Import an offline models .tar.gz bundle")
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=Path.home() / ".cache" / "docling" / "models",
        help="Target models cache directory",
    )
    args = parser.parse_args()
    root = args.root.resolve()

    print(f"=== reapmd Setup ({platform.system()} {platform.machine()}, Python {platform.python_version()}) ===")
    created = init_dirs(root)
    if created:
        print(f"[setup] Created directories: {', '.join(created)}")

    py_exe: Path | None = None
    if not args.skip_install:
        py_exe = install_deps(root, use_pip=args.use_pip)

    if args.import_models:
        import_models_archive(args.import_models.resolve(), args.models_dir.expanduser())

    if args.prefetch_models:
        if py_exe is None:
            py_exe = find_docling_python(workspace_root=root)
        if py_exe is None:
            print("ERROR: Docling Python runtime not found for prefetching models.", file=sys.stderr)
            return 2
        prefetch_models(py_exe, args.models_dir.expanduser())

    if args.export_models:
        src_models = find_docling_models(workspace_root=root) or args.models_dir.expanduser()
        ok, missing = check_models_complete(src_models)
        if not ok:
            print(f"ERROR: Models incomplete at {src_models}; missing: {missing}", file=sys.stderr)
            return 2
        export_models_archive(src_models, args.export_models.resolve())

    models_dir = find_docling_models(workspace_root=root)
    ok, missing = check_models_complete(models_dir)
    print(f"[setup] Offline models ready: {ok} ({models_dir})")
    if not ok:
        print(f"[setup] Missing models: {missing}")
        print("[setup] Run `python3 scripts/setup.py --prefetch-models` while online to cache them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
