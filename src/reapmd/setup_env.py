# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Cross-platform setup, offline model bundle, and third-party license manager for reapmd."""

from __future__ import annotations

import argparse
from importlib import resources
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import venv
from pathlib import Path

from reapmd.runtime import (
    PROPRIETARY_FONT_EXTS,
    check_models_complete,
    detect_repo_root,
    find_docling_models,
    find_docling_python,
    resolve_required_model_subdirs,
)

WORKSPACE_DIRS = ("private/input", "private/output", "src", "private/release")
PACKAGES = (
    "docling-slim[convert-core,format-pdf,models-local,feat-ocr-rapidocr]>=2.156.0",
    "pypdfium2>=4.0.0",
    "pillow>=10.0.0",
)

MODEL_LICENSE_FILES = (
    "Apache-2.0.txt",
    "CDLA-Permissive-2.0.txt",
    "MODEL_NOTICES.md",
    "RAPIDOCR_MODEL_LICENSES.md",
)
WHEEL_LICENSE_TEXTS = (
    "Apache-2.0.txt",
    "CDLA-Permissive-2.0.txt",
    "LGPL-2.1.txt",
    "GPL-2.0.txt",
    "LGPL-3.0.txt",
    "GPL-3.0.txt",
    "GCC-exception-3.1.txt",
    "MPL-2.0.txt",
    "FTL.txt",
)


def _read_license_ref(filename: str, repo_root: Path | None = None) -> bytes:
    """Read a bundled license reference file from a repo checkout or installed wheel."""
    root = repo_root if repo_root is not None else detect_repo_root()
    if root is not None:
        candidate = root / "references" / "licenses" / filename
        if candidate.is_file():
            return candidate.read_bytes()
    try:
        pkg_file = resources.files("reapmd").joinpath("_licenses", filename)
        if pkg_file.is_file():
            return pkg_file.read_bytes()
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        pass
    raise FileNotFoundError(f"Mandatory license reference file is missing: {filename}")


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    print(f"  $ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(cwd) if cwd is not None else None, check=True)


def init_dirs(root: Path) -> list[str]:
    created: list[str] = []
    if detect_repo_root(root) is None:
        return created
    for rel in WORKSPACE_DIRS:
        p = root / rel
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            created.append(rel)
    return created


def install_deps(root: Path | None, use_pip: bool = False) -> Path:
    existing = find_docling_python(workspace_root=root)
    if existing is not None:
        print(f"[setup] Found existing Docling runtime: {existing}")
        return existing

    if root is None or detect_repo_root(root) is None:
        raise RuntimeError(
            "Docling is not installed in the active Python environment. "
            "Install reapmd via `pip install reapmd` or `uv tool install reapmd`, "
            "or run `python3 src/reapmd/cli.py setup` from a source checkout."
        )

    uv_bin = None if use_pip else shutil.which("uv")
    venv_dir = root / ".venv"
    if uv_bin and (root / "pyproject.toml").is_file():
        print("[setup] Installing dependencies via uv into .venv/...")
        _run([uv_bin, "sync"], cwd=root)
        py_exe = _venv_python(venv_dir)
        if py_exe.is_file():
            return py_exe

    if sys.version_info < (3, 10):
        raise RuntimeError(
            f"Python 3.10 or newer is required for reapmd dependencies (active: {platform.python_version()}). "
            "Install `uv` or run this script with python3.10+."
        )

    print("[setup] Creating virtual environment (.venv/) and installing via pip...")
    if not _venv_python(venv_dir).is_file():
        venv.create(venv_dir, with_pip=True)
    py_exe = _venv_python(venv_dir)
    _run([str(py_exe), "-m", "pip", "install", "--upgrade", "pip"], cwd=root)
    _run([str(py_exe), "-m", "pip", "install", *PACKAGES], cwd=root)
    return py_exe


def _purge_nonfree_model_assets(models_dir: Path) -> list[str]:
    """Remove non-free third-party visualization fonts under RapidOcr/."""
    removed: list[str] = []
    rapid_dir = models_dir / "RapidOcr"
    if not rapid_dir.is_dir():
        return removed

    fonts_dir = rapid_dir / "fonts"
    if fonts_dir.is_dir():
        for item in sorted(fonts_dir.rglob("*")):
            if item.is_file():
                removed.append(item.relative_to(models_dir).as_posix())
        shutil.rmtree(fonts_dir)

    for item in sorted(rapid_dir.rglob("*")):
        if item.is_file() and item.suffix.lower() in PROPRIETARY_FONT_EXTS:
            rel = item.relative_to(models_dir).as_posix()
            item.unlink()
            removed.append(rel)

    if removed:
        print(f"[setup] Purged non-free font asset(s): {', '.join(removed)}")
    return removed


def _read_installed_rapidocr_model_licenses(py_exe: Path | None) -> bytes | None:
    """Query installed rapidocr package's MODEL_LICENSES.md via subprocess in py_exe."""
    if py_exe is None or not py_exe.is_file():
        return None
    code = (
        "import importlib.metadata as md, json\n"
        "from pathlib import Path\n"
        "try:\n"
        "    dist = md.distribution('rapidocr')\n"
        "except md.PackageNotFoundError:\n"
        "    raise SystemExit(1)\n"
        "for f in dist.files or []:\n"
        "    if f.name == 'MODEL_LICENSES.md':\n"
        "        p = Path(dist.locate_file(f))\n"
        "        if p.is_file():\n"
        "            print(json.dumps({'path': str(p)}))\n"
        "            raise SystemExit(0)\n"
        "raise SystemExit(1)\n"
    )
    try:
        res = subprocess.run([str(py_exe), "-c", code], capture_output=True, text=True, timeout=20)
        if res.returncode == 0 and res.stdout.strip():
            path_str = json.loads(res.stdout.strip().splitlines()[-1]).get("path")
            if path_str and Path(path_str).is_file():
                return Path(path_str).read_bytes()
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return None


def _is_excluded_model_member(name: str) -> bool:
    norm = name.replace("\\", "/")
    parts = Path(norm).parts
    if any(p in (".cache", ".DS_Store") for p in parts):
        return True
    lower = norm.lower()
    if "rapidocr/fonts" in lower:
        return True
    if any(lower.endswith(ext) for ext in PROPRIETARY_FONT_EXTS):
        return True
    return False


def _model_tar_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    if _is_excluded_model_member(info.name):
        return None
    return info


def prefetch_models(py_exe: Path, target_dir: Path, cwd: Path | None = None) -> None:
    """Download Docling layout, table, formula, classifier, and OCR models once for offline use."""
    target_dir.mkdir(parents=True, exist_ok=True)
    print(f"[setup] Prefetching offline Docling models into {target_dir}...")
    code = (
        "import sys; "
        "from pathlib import Path; "
        "from docling.utils.model_downloader import download_models; "
        "download_models(output_dir=Path(sys.argv[1]), with_rapidocr=True, with_code_formula=True)"
    )
    _run([str(py_exe), "-c", code, str(target_dir)], cwd=cwd)
    _purge_nonfree_model_assets(target_dir)


def export_models_archive(
    models_dir: Path,
    archive_path: Path,
    py_exe: Path | None = None,
    repo_root: Path | None = None,
) -> None:
    """Export clean offline model weights with mandatory upstream licenses and zero non-free fonts."""
    license_blobs: dict[str, bytes] = {
        fname: _read_license_ref(fname, repo_root=repo_root) for fname in MODEL_LICENSE_FILES
    }

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[setup] Exporting offline models from {models_dir} to {archive_path}...")

    rapid_licenses_bytes = _read_installed_rapidocr_model_licenses(py_exe)
    if rapid_licenses_bytes is not None:
        license_blobs["RAPIDOCR_MODEL_LICENSES.md"] = rapid_licenses_bytes

    required_subdirs = resolve_required_model_subdirs(models_dir)

    with tarfile.open(archive_path, "w:gz") as tf:
        for subdir_name in required_subdirs:
            subdir = models_dir / subdir_name
            if not subdir.is_dir():
                raise FileNotFoundError(f"Mandatory model directory is missing: {subdir}")
            tf.add(subdir, arcname=f"models/{subdir_name}", filter=_model_tar_filter)
        for fname in MODEL_LICENSE_FILES:
            data = license_blobs[fname]
            info = tarfile.TarInfo(name=f"models/LICENSES/{fname}")
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))

    # Post-export compliance verification
    with tarfile.open(archive_path, "r:gz") as tf:
        names = tf.getnames()
    bad_entries = [n for n in names if _is_excluded_model_member(n)]
    allowed_top_dirs = set(required_subdirs) | {"LICENSES"}
    unexpected_top_dirs = sorted(
        {
            parts[1]
            for n in names
            for parts in (Path(n.replace("\\", "/")).parts,)
            if len(parts) >= 2 and parts[0] == "models" and parts[1] not in allowed_top_dirs
        }
    )
    expected_licenses = [f"models/LICENSES/{f}" for f in MODEL_LICENSE_FILES]
    missing_licenses = [p for p in expected_licenses if p not in names]
    if bad_entries or unexpected_top_dirs or missing_licenses:
        archive_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Exported model archive failed compliance checks: "
            f"excluded_present={bad_entries}, unexpected_top_dirs={unexpected_top_dirs}, "
            f"missing_licenses={missing_licenses}"
        )

    sz_mb = archive_path.stat().st_size / (1024 * 1024)
    print(f"[setup] Exported {archive_path} ({sz_mb:.1f} MB) with LICENSES/ and zero font assets.")


def _validate_archive_member(member: tarfile.TarInfo, extract_root: Path) -> Path:
    """Validate a tar member against Tar Slip, links, devices, FIFOs, and Windows path tricks."""
    raw_name = member.name
    if not raw_name or "\x00" in raw_name:
        raise ValueError(f"Unsafe archive member path: {raw_name!r}")
    if "\\" in raw_name:
        raise ValueError(f"Unsafe archive member path (backslash): {raw_name!r}")
    if raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
        raise ValueError(f"Unsafe archive member path (absolute/drive): {raw_name!r}")
    if ".." in raw_name.split("/"):
        raise ValueError(f"Unsafe archive member path (traversal): {raw_name!r}")
    if member.issym() or member.islnk():
        raise ValueError(f"Unsafe archive member (link): {raw_name!r}")
    if member.isdev() or member.isfifo():
        raise ValueError(f"Unsafe archive member (special file): {raw_name!r}")
    if not (member.isfile() or member.isdir()):
        raise ValueError(f"Unsupported archive member type: {raw_name!r}")
    dest = (extract_root / raw_name).resolve()
    if dest == extract_root or not dest.is_relative_to(extract_root):
        raise ValueError(f"Unsafe archive member destination outside target: {raw_name!r}")
    return dest


def _safe_extract_tar_member(tf: tarfile.TarFile, member: tarfile.TarInfo, dest: Path) -> None:
    """Safely extract one pre-validated directory or regular file without calling extractall."""
    if member.isdir():
        dest.mkdir(parents=True, exist_ok=True)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = tf.extractfile(member)
    if src is None:
        raise ValueError(f"Could not read archive member: {member.name!r}")
    with src, dest.open("wb") as out:
        shutil.copyfileobj(src, out)


def import_models_archive(archive_path: Path, target_dir: Path) -> None:
    extract_root = target_dir.parent.resolve()
    extract_root.mkdir(parents=True, exist_ok=True)
    print(f"[setup] Importing offline models from {archive_path} into {target_dir}...")
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        validated: list[tuple[tarfile.TarInfo, Path]] = [
            (m, _validate_archive_member(m, extract_root)) for m in members
        ]
        if hasattr(tarfile, "data_filter"):
            tf.extractall(path=extract_root, members=members, filter="data")
        else:
            for member, dest in validated:
                _safe_extract_tar_member(tf, member, dest)
    extracted = extract_root / "models"
    resolved_target = target_dir.resolve()
    if extracted != resolved_target and extracted.is_dir():
        if resolved_target.exists():
            shutil.rmtree(resolved_target)
        extracted.rename(resolved_target)
    _purge_nonfree_model_assets(resolved_target)
    print(f"[setup] Imported models to {target_dir}")


def export_third_party_licenses(
    py_exe: Path | None,
    out_dir: Path,
    repo_root: Path | None = None,
) -> None:
    """Harvest all installed dist-info notices and verbatim copyleft/permissive license texts."""
    if py_exe is None or not py_exe.is_file():
        raise RuntimeError("Docling Python runtime not found; cannot export installed package licenses.")

    license_blobs: dict[str, bytes] = {
        fname: _read_license_ref(fname, repo_root=repo_root) for fname in WHEEL_LICENSE_TEXTS
    }

    out_dir = out_dir.resolve()
    licenses_out = out_dir / "licenses"
    packages_out = out_dir / "packages"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    licenses_out.mkdir(parents=True, exist_ok=True)
    packages_out.mkdir(parents=True, exist_ok=True)

    for fname in WHEEL_LICENSE_TEXTS:
        (licenses_out / fname).write_bytes(license_blobs[fname])

    harvester_code = r"""
import importlib.metadata as md
import json
import re
import shutil
import sys
from pathlib import Path

packages_out = Path(sys.argv[1])
manifest_path = Path(sys.argv[2])

NOTICE_PREFIXES = ("license", "licence", "notice", "copying", "authors")

def safe_dir(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)

def copy_dist_notices(dist_info_dir: Path, label: str) -> int:
    copied = 0
    target_root = packages_out / safe_dir(label)
    for item in sorted(dist_info_dir.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(dist_info_dir)
        rel_str = rel.as_posix().lower()
        name_lower = item.name.lower()
        is_notice = (
            name_lower.startswith(NOTICE_PREFIXES)
            or "licenses/" in rel_str
            or "build_licenses/" in rel_str
        )
        if not is_notice:
            continue
        dst = target_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dst)
        copied += 1
    return copied

SKIP_INTERNAL_EXTS = {".py", ".pyc", ".pyo", ".so", ".dylib", ".dll", ".pyd"}

def copy_pkg_internal_notices(dist, label: str) -> int:
    copied = 0
    target_root = packages_out / safe_dir(label) / "pkg_notices"
    for f in dist.files or []:
        rel_str = str(f).replace("\\", "/")
        if ".dist-info/" in rel_str or "_vendor/" in rel_str:
            continue
        p = Path(dist.locate_file(f))
        if not p.is_file():
            continue
        if p.suffix.lower() in SKIP_INTERNAL_EXTS:
            continue
        if not p.name.lower().startswith(NOTICE_PREFIXES):
            continue
        dst = target_root / rel_str
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
        copied += 1
    return copied

def get_license_label(dist_info_dir: Path) -> str:
    meta = dist_info_dir / "METADATA"
    if not meta.is_file():
        meta = dist_info_dir / "PKG-INFO"
    if not meta.is_file():
        return "UNKNOWN"
    text = meta.read_text(encoding="utf-8", errors="replace")
    expr = None
    lic = None
    classifiers = []
    for line in text.splitlines():
        if line == "":
            break
        if line.startswith("License-Expression:") and expr is None:
            expr = line.split(":", 1)[1].strip()
        elif line.startswith("License:") and lic is None:
            val = line.split(":", 1)[1].strip()
            if val and val.upper() != "UNKNOWN":
                lic = val[:120]
        elif line.startswith("Classifier: License ::"):
            classifiers.append(line.split("::", 1)[1].strip())
    if expr:
        return expr
    if lic:
        return lic
    if classifiers:
        return "; ".join(classifiers)
    return "See package notice files"

rows = []
seen = set()

for dist in sorted(md.distributions(), key=lambda d: (d.metadata.get("Name") or "").lower()):
    dist_path = Path(str(dist._path))
    if not dist_path.is_dir():
        continue
    name = dist.metadata.get("Name") or dist_path.name
    ver = dist.metadata.get("Version") or ""
    key = (name.lower(), ver)
    if key in seen:
        continue
    seen.add(key)
    lic = get_license_label(dist_path)
    label = f"{name}-{ver}"
    cnt = copy_dist_notices(dist_path, label) + copy_pkg_internal_notices(dist, label)
    rows.append((name, ver, lic, cnt, "site-packages"))

# Capture vendored packages inside setuptools/_vendor (e.g. autocommand LGPL-3.0)
for base in map(Path, sys.path):
    vendor_dir = base / "setuptools" / "_vendor"
    if not vendor_dir.is_dir():
        continue
    for di in sorted(vendor_dir.glob("*.dist-info")):
        if not di.is_dir():
            continue
        label = f"setuptools_vendor__{di.stem}"
        lic = get_license_label(di)
        cnt = copy_dist_notices(di, label)
        rows.append((f"setuptools/_vendor/{di.stem}", "", lic, cnt, "setuptools/_vendor"))

# Capture setuptools/config validate-pyproject MPL-2.0 NOTICE files (no .dist-info in setuptools 84+)
vp_copied = 0
vp_seen = set()
vp_target_root = packages_out / "setuptools_config__validate_pyproject"
for base in map(Path, sys.path):
    for rel_notice in (
        "setuptools/config/NOTICE",
        "setuptools/config/_validate_pyproject/NOTICE",
    ):
        src_notice = base / rel_notice
        if not src_notice.is_file():
            continue
        resolved = src_notice.resolve()
        if resolved in vp_seen:
            continue
        vp_seen.add(resolved)
        dst = vp_target_root / rel_notice
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_notice, dst)
        vp_copied += 1
if vp_copied > 0:
    rows.append(("setuptools/config/_validate_pyproject", "", "MPL-2.0", vp_copied, "setuptools/config"))

lines = [
    "# Third-Party Wheel Compliance Manifest",
    "",
    "> **IMPORTANT**: This manifest is **inventory and attribution only**.",
    "> It does **NOT** constitute corresponding source delivery under LGPL-2.1, LGPL-3.0, or MPL-2.0.",
    "",
    "## Distribution Scope Summary",
    "",
    "- **Scope A (Source-only `git` / `reapmd-v*.zip`)**: Recommended for all external distribution. Triggers no third-party binary or LGPL corresponding-source obligations.",
    "- **Scope B1 (Internal air-gapped deployment — same legal entity or personal offline machines)**: Not external conveying; keep clean model archives (no proprietary fonts) and `models/LICENSES/`.",
    "- **Scope B2 (External third-party air-gapped wheel-cache redistribution)**: Accompany wheels with:",
    "  1. This folder (all 9 verbatim license texts in `licenses/` and upstream notices in `packages/`, including `docling-parse` static C/C++ notices: `qpdf` Apache-2.0, `FreeType` FTL, `Blend2D` Zlib, `OpenJPEG` BSD-2-Clause, `libjpeg-turbo` IJG/BSD-3-Clause, and Adobe `cmap-resources` BSD-3-Clause).",
    "  2. **Actual corresponding source archives on the same medium OR a binding 3-year written offer** for all LGPL components (`FFmpeg-LGPL` in `opencv-python-headless`, `GEOS` in `shapely`, `libquadmath` in `scipy`, `autocommand` in `setuptools/_vendor`, and `libiconv`+`lxml` if shipped) plus MPL-2.0 source availability (`certifi`, `tqdm`, `setuptools/config/_validate_pyproject`). Third-party URLs alone do not satisfy offline LGPL source delivery.",
    "  3. Dynamically swappable library layout (do not freeze into a single-file static executable without LGPL relinking materials).",
    "  4. For `lxml` wheels shipped externally: rebuild dynamically against system `libiconv` and strip `lxml/isoschematron/resources/xsl/{RNG2Schtrn.xsl,XSD2Schtrn.xsl}` (marked unlicensed upstream).",
    "  5. For x86/x86_64 `opencv-python-headless` wheels shipped externally: official wheels statically link Intel IPP ICV under the Intel Simplified Software License (binary-only, prohibits reverse engineering, creating tension with LGPL-2.1 §6 alongside FFmpeg). Rebuild `opencv-python-headless` from source with `-DWITH_IPP=OFF` (and optionally `-DWITH_FFMPEG=OFF`, since `reapmd` processes static images only).",
    "",
    f"## Installed Package Inventory ({len(rows)} entries)",
    "",
    "| Package | Version | Declared License | Notice Files Copied | Source |",
    "| :--- | :--- | :--- | ---: | :--- |",
]
for name, ver, lic, cnt, src in rows:
    safe_lic = lic.replace("|", "\\|").replace("\n", " ")
    lines.append(f"| `{name}` | `{ver}` | {safe_lic} | {cnt} | `{src}` |")

manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(json.dumps({"entries": len(rows), "manifest": str(manifest_path)}))
"""
    manifest_path = out_dir / "WHEEL_COMPLIANCE_MANIFEST.md"
    print(f"[setup] Exporting third-party licenses via {py_exe} to {out_dir}...")
    res = subprocess.run(
        [str(py_exe), "-c", harvester_code, str(packages_out), str(manifest_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if res.returncode != 0:
        raise RuntimeError(f"License harvest failed (exit {res.returncode}):\n{res.stderr}")
    info = json.loads(res.stdout.strip().splitlines()[-1])
    print(
        f"[setup] Exported {len(WHEEL_LICENSE_TEXTS)} verbatim license texts and "
        f"{info['entries']} package notice records to {out_dir}."
    )


def add_setup_arguments(parser: argparse.ArgumentParser, default_root: Path | None = None) -> None:
    parser.add_argument(
        "--root",
        type=Path,
        default=default_root if default_root is not None else detect_repo_root(),
        help="Workspace root directory",
    )
    parser.add_argument("--use-pip", action="store_true", help="Force venv + pip instead of uv")
    parser.add_argument("--skip-install", action="store_true", help="Skip Python dependency installation")
    parser.add_argument("--prefetch-models", action="store_true", help="Download Docling models once for offline use")
    parser.add_argument("--export-models", type=Path, default=None, help="Export cached models to a .tar.gz bundle")
    parser.add_argument("--import-models", type=Path, default=None, help="Import an offline models .tar.gz bundle")
    parser.add_argument(
        "--export-licenses",
        type=Path,
        default=None,
        help="Export verbatim third-party licenses, dist-info notices, and compliance manifest to a directory",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=Path.home() / ".cache" / "docling" / "models",
        help="Target models cache directory",
    )


def run_setup(args: argparse.Namespace) -> int:
    root: Path | None = args.root.resolve() if args.root is not None else detect_repo_root()
    repo_root = root if (root is not None and detect_repo_root(root) is not None) else detect_repo_root()

    print(f"=== reapmd Setup ({platform.system()} {platform.machine()}, Python {platform.python_version()}) ===")
    if root is not None:
        created = init_dirs(root)
        if created:
            print(f"[setup] Created directories: {', '.join(created)}")

    py_exe: Path | None = None
    if not args.skip_install:
        py_exe = install_deps(root, use_pip=args.use_pip)
    else:
        py_exe = find_docling_python(workspace_root=root)

    if args.import_models:
        import_models_archive(args.import_models.resolve(), args.models_dir.expanduser())

    if args.prefetch_models:
        if py_exe is None:
            print("ERROR: Docling Python runtime not found for prefetching models.", file=sys.stderr)
            return 2
        prefetch_models(py_exe, args.models_dir.expanduser(), cwd=repo_root)

    if args.export_models:
        src_models = find_docling_models(workspace_root=root) or args.models_dir.expanduser()
        ok, missing = check_models_complete(src_models, py_exe=py_exe)
        if not ok:
            print(f"ERROR: Models incomplete at {src_models}; missing: {missing}", file=sys.stderr)
            return 2
        export_models_archive(src_models, args.export_models.resolve(), py_exe=py_exe, repo_root=repo_root)

    if args.export_licenses:
        if py_exe is None:
            print("ERROR: Docling Python runtime not found for exporting licenses.", file=sys.stderr)
            return 2
        export_third_party_licenses(py_exe, args.export_licenses.resolve(), repo_root=repo_root)

    models_dir = find_docling_models(workspace_root=root)
    ok, missing = check_models_complete(models_dir, py_exe=py_exe)
    print(f"[setup] Offline models ready: {ok} ({models_dir})")
    if not ok:
        print(f"[setup] Missing models: {missing}")
        print("[setup] Run `reapmd setup --prefetch-models` (or `python3 src/reapmd/cli.py setup --prefetch-models` from a source checkout) while online to cache them.")
    return 0


def main(default_root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Setup reapmd workspace, runtime, offline models, and license bundles.")
    add_setup_arguments(parser, default_root=default_root)
    args = parser.parse_args()
    return run_setup(args)


if __name__ == "__main__":
    raise SystemExit(main())
