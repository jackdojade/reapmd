# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""CLI entrypoint for reapmd — offline, LLM-optimized PDF-to-Markdown converter."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    _src_dir = Path(__file__).resolve().parent.parent
    if str(_src_dir) not in sys.path:
        sys.path.insert(0, str(_src_dir))

from reapmd import __version__
from reapmd.runtime import (
    check_models_complete,
    detect_repo_root,
    find_docling_models,
    find_docling_python,
    find_proprietary_fonts,
)
from reapmd.setup_env import add_setup_arguments, run_setup


def _ensure_docling_runtime(
    workspace_root: Path | None = None,
    launcher_script: Path | None = None,
) -> None:
    """Re-exec under a discovered Docling Python interpreter if needed."""
    if importlib.util.find_spec("docling") is not None:
        return
    if os.environ.get("REAPMD_REEXEC") == "1":
        print(
            "ERROR: Docling is not available in the active Python environment.\n"
            "Run `reapmd setup --prefetch-models` (or `python3 src/reapmd/cli.py setup --prefetch-models` from a source checkout), or set DOCLING_PYTHON.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    docling_py = find_docling_python(workspace_root=workspace_root)
    if docling_py is None:
        print(
            "ERROR: Could not locate a Python interpreter with `docling` installed.\n"
            "Run `reapmd setup --prefetch-models` (or `python3 src/reapmd/cli.py setup --prefetch-models` from a source checkout), or set DOCLING_PYTHON.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    env = dict(os.environ)
    env["REAPMD_REEXEC"] = "1"
    env.setdefault("HF_HUB_OFFLINE", "1")
    env.setdefault("TRANSFORMERS_OFFLINE", "1")
    if launcher_script is not None and launcher_script.is_file():
        cmd = [str(docling_py), str(launcher_script), *sys.argv[1:]]
    else:
        cmd = [str(docling_py), "-m", "reapmd.cli", *sys.argv[1:]]
    if os.name == "nt":
        raise SystemExit(subprocess.call(cmd, env=env))
    os.execve(str(docling_py), cmd, env)


def _discover_pairs(input_path: Path, output_path: Path | None) -> list[tuple[Path, Path]]:
    input_path = input_path.resolve()
    resolved_output = output_path.resolve() if output_path is not None else None
    if input_path.is_file():
        if input_path.suffix.lower() != ".pdf":
            raise ValueError(f"Input file is not a PDF: {input_path}")
        if resolved_output is None:
            out_md = input_path.with_suffix(".md")
        else:
            out_md = (
                resolved_output
                if resolved_output.suffix.lower() == ".md"
                else (resolved_output / f"{input_path.stem}.md")
            )
        return [(input_path, out_md)]
    if not input_path.is_dir():
        raise FileNotFoundError(f"Input path does not exist: {input_path}")
    effective_output = resolved_output if resolved_output is not None else input_path
    pairs: list[tuple[Path, Path]] = []
    for pdf in sorted(input_path.rglob("*.pdf")):
        if pdf.name.startswith("."):
            continue
        rel = pdf.relative_to(input_path)
        pairs.append((pdf, (effective_output / rel).with_suffix(".md")))
    return pairs


def _resolve_input_arg(args: argparse.Namespace) -> Path:
    if args.input:
        return Path(args.input)
    raise SystemExit("ERROR: --input is required (specify a PDF file or directory).")


def _cmd_check_offline(
    args: argparse.Namespace,
    workspace_root: Path | None = None,
    launcher_script: Path | None = None,
) -> int:
    _ = launcher_script
    docling_py = find_docling_python(workspace_root=workspace_root)
    models_dir = Path(args.models).expanduser() if args.models else find_docling_models(workspace_root=workspace_root)
    models_ok, missing = check_models_complete(models_dir, py_exe=docling_py)
    proprietary_fonts = find_proprietary_fonts(models_dir)
    compliance_clean = len(proprietary_fonts) == 0
    status = {
        "offline_ready": bool(docling_py and models_ok and compliance_clean),
        "docling_python": str(docling_py) if docling_py else None,
        "models_dir": str(models_dir) if models_dir else None,
        "models_complete": models_ok,
        "missing_models": missing,
        "compliance_clean": compliance_clean,
        "proprietary_fonts_detected": proprietary_fonts,
    }
    print(json.dumps(status, indent=2))
    return 0 if status["offline_ready"] else 1


def _cmd_convert(
    args: argparse.Namespace,
    workspace_root: Path | None = None,
    launcher_script: Path | None = None,
) -> int:
    input_arg = _resolve_input_arg(args)
    _ensure_docling_runtime(workspace_root=workspace_root, launcher_script=launcher_script)
    from reapmd.converter import convert_batch

    models_dir = Path(args.models).expanduser() if args.models else find_docling_models(workspace_root=workspace_root)
    models_ok, missing = check_models_complete(models_dir, py_exe=Path(sys.executable))
    if not models_ok or models_dir is None:
        print(
            f"ERROR: Offline Docling models incomplete at {models_dir}. Missing: {missing}\n"
            "Run `reapmd setup --prefetch-models` while online or import an offline model bundle.",
            file=sys.stderr,
        )
        return 2

    output_arg = Path(args.output) if args.output else None
    pairs = _discover_pairs(input_arg, output_arg)
    if not pairs:
        print(f"No PDF files found in {input_arg}", file=sys.stderr)
        return 0

    if args.dry_run:
        for pdf, md in pairs:
            print(f"PLAN {pdf} -> {md}")
        print(f"Total: {len(pairs)} PDF(s)")
        return 0

    t0 = time.time()
    results = convert_batch(
        pairs=pairs,
        models_dir=models_dir,
        dpi=args.dpi,
        chunk_size=args.chunk_size,
        image_format=args.image_format,
        workers=args.workers,
        force=args.force,
        device=args.device,
        batch_size=args.batch_size,
    )
    elapsed = round(time.time() - t0, 2)

    ok_count = sum(1 for r in results if r.get("ok"))
    fail_count = len(results) - ok_count
    skip_count = sum(1 for r in results if r.get("skipped"))
    total_pages = sum(r.get("pages", 0) for r in results if r.get("ok") and not r.get("skipped"))
    total_bytes = sum(r.get("bytes_written", 0) for r in results)
    total_ops = sum(r.get("write_ops", 0) for r in results)

    summary = {
        "total_pdfs": len(results),
        "converted": ok_count - skip_count,
        "skipped_unchanged": skip_count,
        "failed": fail_count,
        "pages_converted": total_pages,
        "wall_seconds": elapsed,
        "pages_per_sec": round(total_pages / elapsed, 2) if elapsed > 0 and total_pages > 0 else 0.0,
        "total_bytes_written": total_bytes,
        "total_write_ops": total_ops,
        "results": results,
    }
    if args.report_json:
        Path(args.report_json).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    return 0 if fail_count == 0 else 1


def _cmd_benchmark(
    args: argparse.Namespace,
    workspace_root: Path | None = None,
    launcher_script: Path | None = None,
) -> int:
    input_arg = _resolve_input_arg(args)
    _ensure_docling_runtime(workspace_root=workspace_root, launcher_script=launcher_script)
    from reapmd.converter import convert_batch

    models_dir = Path(args.models).expanduser() if args.models else find_docling_models(workspace_root=workspace_root)
    models_ok, missing = check_models_complete(models_dir, py_exe=Path(sys.executable))
    if not models_ok or models_dir is None:
        print(f"ERROR: Offline Docling models incomplete at {models_dir}. Missing: {missing}", file=sys.stderr)
        return 2

    output_arg = Path(args.output) if args.output else None
    pairs = _discover_pairs(input_arg, output_arg)
    if not pairs:
        print(f"No PDF files found in {input_arg}", file=sys.stderr)
        return 1

    # Pass 1: full conversion benchmark
    t0 = time.time()
    pass1 = convert_batch(
        pairs=pairs,
        models_dir=models_dir,
        dpi=args.dpi,
        chunk_size=args.chunk_size,
        image_format=args.image_format,
        workers=args.workers,
        force=args.force,
        device=args.device,
        batch_size=args.batch_size,
    )
    pass1_sec = round(time.time() - t0, 2)

    # Pass 2: idempotency / zero-write SSD-wear verification
    t1 = time.time()
    pass2 = convert_batch(
        pairs=pairs,
        models_dir=models_dir,
        dpi=args.dpi,
        chunk_size=args.chunk_size,
        image_format=args.image_format,
        workers=args.workers,
        force=False,
        device=args.device,
        batch_size=args.batch_size,
    )
    pass2_sec = round(time.time() - t1, 3)

    ok1 = [r for r in pass1 if r.get("ok")]
    total_pages = sum(r.get("pages", 0) for r in ok1)
    total_tables = sum(r.get("tables", 0) for r in ok1)
    total_formulas = sum(r.get("formulas", 0) for r in ok1)
    total_figures = sum(r.get("figures", 0) for r in ok1)
    total_hf = sum(r.get("header_footer_lines_removed", 0) for r in ok1)
    total_logos = sum(r.get("logos_omitted", 0) for r in ok1)
    total_boilerplate = sum(r.get("boilerplate_images_omitted", 0) for r in ok1)
    total_dedup = sum(r.get("images_deduplicated", 0) for r in ok1)
    total_bytes1 = sum(r.get("bytes_written", 0) for r in pass1)
    total_ops1 = sum(r.get("write_ops", 0) for r in pass1)
    total_bytes2 = sum(r.get("bytes_written", 0) for r in pass2)
    total_ops2 = sum(r.get("write_ops", 0) for r in pass2)

    report = {
        "pass1": {
            "pdfs": len(pass1),
            "succeeded": len(ok1),
            "failed": len(pass1) - len(ok1),
            "pages": total_pages,
            "tables": total_tables,
            "formulas": total_formulas,
            "figures": total_figures,
            "header_footer_lines_removed": total_hf,
            "repeated_logos_omitted": total_logos,
            "boilerplate_images_omitted": total_boilerplate,
            "images_deduplicated": total_dedup,
            "wall_seconds": pass1_sec,
            "pages_per_sec": round(total_pages / pass1_sec, 2) if pass1_sec > 0 else 0.0,
            "bytes_written": total_bytes1,
            "write_ops": total_ops1,
        },
        "pass2_idempotency": {
            "skipped_unchanged": sum(1 for r in pass2 if r.get("skipped")),
            "wall_seconds": pass2_sec,
            "bytes_written": total_bytes2,
            "write_ops": total_ops2,
        },
        "files": pass1,
    }
    if args.report_json:
        Path(args.report_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "files"}, indent=2))
    return 0 if len(ok1) == len(pass1) and total_bytes2 == 0 else 1


def _int_range(min_value: int | None = None, max_value: int | None = None):
    def _parse(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"invalid int value: {raw!r}") from exc
        if min_value is not None and max_value is not None:
            if value < min_value or value > max_value:
                raise argparse.ArgumentTypeError(f"must be between {min_value} and {max_value} (got {value})")
        elif min_value is not None and value < min_value:
            raise argparse.ArgumentTypeError(f"must be >= {min_value} (got {value})")
        elif max_value is not None and value > max_value:
            raise argparse.ArgumentTypeError(f"must be <= {max_value} (got {value})")
        return value

    return _parse


def build_parser(workspace_root: Path | None = None) -> argparse.ArgumentParser:
    root = workspace_root if workspace_root is not None else detect_repo_root()
    default_input: str | None = None
    if root is not None and (root / "private" / "input").is_dir():
        default_input = str(root / "private" / "input")

    parser = argparse.ArgumentParser(
        prog="reapmd",
        description="Offline PDF-to-Markdown tool for LLMs with table, LaTeX equation, and figure preservation and automatic boilerplate removal.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_chk = sub.add_parser("check-offline", help="Verify offline Python runtime and cached models.")
    p_chk.add_argument("--models", type=str, default=None, help="Override local Docling models directory.")
    p_chk.set_defaults(func=_cmd_check_offline)

    p_setup = sub.add_parser("setup", help="Prepare offline models and export model or license bundles.")
    add_setup_arguments(p_setup, default_root=root)
    p_setup.set_defaults(func=lambda a, **_kw: run_setup(a))

    for name, aliases, help_text, handler in (
        ("convert", ["export"], "Convert one PDF or a directory tree of PDFs to Markdown.", _cmd_convert),
        ("benchmark", [], "Benchmark conversion and verify zero-write idempotency.", _cmd_benchmark),
    ):
        p = sub.add_parser(name, aliases=aliases, help=help_text)
        p.add_argument(
            "--input",
            type=str,
            default=default_input,
            help="Input PDF file or directory"
            + (" (default: ./private/input)" if default_input else " (required)"),
        )
        p.add_argument("--output", type=str, default=None, help="Output Markdown file or directory (default: same directory as each input PDF)")
        p.add_argument("--models", type=str, default=None, help="Override local Docling models directory")
        p.add_argument("--dpi", type=_int_range(min_value=72, max_value=600), default=250, help="Render DPI for cropped figures/graphs (72-600, default: 250)")
        p.add_argument("--image-format", choices=("png", "webp"), default="png", help="Asset image format (default: png)")
        p.add_argument("--chunk-size", type=_int_range(min_value=1), default=24, help="Max pages per Docling convert() call (>= 1, default: 24)")
        p.add_argument("--device", choices=("auto", "cpu", "cuda", "mps"), default="auto", help="Compute device (default: auto)")
        p.add_argument("--batch-size", type=_int_range(min_value=1), default=16, help="Layout/table/OCR/classifier batch size (>= 1, default: 16)")
        p.add_argument("--workers", type=_int_range(min_value=0), default=0, help="Parallel worker processes (0 = auto by device, RAM, and workload)")
        p.add_argument("--force", action="store_true", help="Reconvert even when input SHA-256 is unchanged")
        p.add_argument("--dry-run", action="store_true", help="List planned conversions without writing files")
        p.add_argument("--report-json", type=str, default=None, help="Optional path to save JSON metrics report")
        p.set_defaults(func=handler)

    return parser


def main(
    workspace_root: Path | None = None,
    launcher_script: Path | None = None,
) -> int:
    root = workspace_root if workspace_root is not None else detect_repo_root()
    parser = build_parser(workspace_root=root)
    args = parser.parse_args()
    return int(args.func(args, workspace_root=root, launcher_script=launcher_script))


if __name__ == "__main__":
    _direct = Path(__file__).resolve() if __package__ in (None, "") else None
    raise SystemExit(main(launcher_script=_direct))
