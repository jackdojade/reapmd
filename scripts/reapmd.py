#!/usr/bin/env python3
# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""CLI entrypoint for reapmd — offline, LLM-optimized PDF-to-Markdown converter.

Usage:
    python3 scripts/reapmd.py check-offline
    python3 scripts/reapmd.py convert --input /path/to/doc.pdf [--output /path/to/out.md]
    python3 scripts/reapmd.py benchmark --input /path/to/docs [--output /path/to/out]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.runtime import (
    check_models_complete,
    find_docling_models,
    find_docling_python,
    find_proprietary_fonts,
)


def _ensure_docling_runtime() -> None:
    """Re-exec this script under a discovered Docling Python interpreter if needed."""
    if importlib.util.find_spec("docling") is not None:
        return
    if os.environ.get("REAPMD_REEXEC") == "1":
        print(
            "ERROR: Docling is not available in the active Python environment.\n"
            "Run `python3 scripts/setup.py` first or set DOCLING_PYTHON.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    docling_py = find_docling_python(workspace_root=ROOT)
    if docling_py is None:
        print(
            "ERROR: Could not locate a Python interpreter with `docling` installed.\n"
            "Run `python3 scripts/setup.py` or set DOCLING_PYTHON.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    env = dict(os.environ)
    env["REAPMD_REEXEC"] = "1"
    env.setdefault("HF_HUB_OFFLINE", "1")
    env.setdefault("TRANSFORMERS_OFFLINE", "1")
    if os.name == "nt":
        raise SystemExit(
            subprocess.call(
                [str(docling_py), str(Path(__file__).resolve()), *sys.argv[1:]],
                env=env,
            )
        )
    os.execve(str(docling_py), [str(docling_py), str(Path(__file__).resolve()), *sys.argv[1:]], env)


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


def _cmd_check_offline(args: argparse.Namespace) -> int:
    docling_py = find_docling_python(workspace_root=ROOT)
    models_dir = Path(args.models).expanduser() if args.models else find_docling_models(workspace_root=ROOT)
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


def _cmd_convert(args: argparse.Namespace) -> int:
    _ensure_docling_runtime()
    from scripts.converter import convert_batch

    models_dir = Path(args.models).expanduser() if args.models else find_docling_models(workspace_root=ROOT)
    models_ok, missing = check_models_complete(models_dir, py_exe=Path(sys.executable))
    if not models_ok or models_dir is None:
        print(
            f"ERROR: Offline Docling models incomplete at {models_dir}. Missing: {missing}\n"
            "Run `python3 scripts/setup.py --prefetch-models` while online or import an offline model bundle.",
            file=sys.stderr,
        )
        return 2

    output_arg = Path(args.output) if args.output else None
    pairs = _discover_pairs(Path(args.input), output_arg)
    if not pairs:
        print(f"No PDF files found in {args.input}", file=sys.stderr)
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


def _cmd_benchmark(args: argparse.Namespace) -> int:
    _ensure_docling_runtime()
    from scripts.converter import convert_batch

    models_dir = Path(args.models).expanduser() if args.models else find_docling_models(workspace_root=ROOT)
    models_ok, missing = check_models_complete(models_dir, py_exe=Path(sys.executable))
    if not models_ok or models_dir is None:
        print(f"ERROR: Offline Docling models incomplete at {models_dir}. Missing: {missing}", file=sys.stderr)
        return 2

    output_arg = Path(args.output) if args.output else None
    pairs = _discover_pairs(Path(args.input), output_arg)
    if not pairs:
        print(f"No PDF files found in {args.input}", file=sys.stderr)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reapmd",
        description="Offline PDF-to-Markdown tool for LLMs with table, LaTeX equation, and figure preservation and automatic boilerplate removal.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_chk = sub.add_parser("check-offline", help="Verify offline Python runtime and cached models.")
    p_chk.add_argument("--models", type=str, default=None, help="Override local Docling models directory.")
    p_chk.set_defaults(func=_cmd_check_offline)

    for name, aliases, help_text, handler in (
        ("convert", ["export"], "Convert one PDF or a directory tree of PDFs to Markdown.", _cmd_convert),
        ("benchmark", [], "Benchmark conversion and verify zero-write idempotency.", _cmd_benchmark),
    ):
        p = sub.add_parser(name, aliases=aliases, help=help_text)
        p.add_argument("--input", type=str, default=str(ROOT / "private" / "input"), help="Input PDF file or directory (default: skill repo ./private/input)")
        p.add_argument("--output", type=str, default=None, help="Output Markdown file or directory (default: same directory as each input PDF)")
        p.add_argument("--models", type=str, default=None, help="Override local Docling models directory")
        p.add_argument("--dpi", type=int, default=250, help="Render DPI for cropped figures/graphs (default: 250)")
        p.add_argument("--image-format", choices=("png", "webp"), default="png", help="Asset image format (default: png)")
        p.add_argument("--chunk-size", type=int, default=24, help="Max pages per Docling convert() call (default: 24)")
        p.add_argument("--device", choices=("auto", "cpu", "cuda", "mps"), default="auto", help="Compute device (default: auto)")
        p.add_argument("--batch-size", type=int, default=16, help="Layout/table/OCR/classifier batch size (default: 16)")
        p.add_argument("--workers", type=int, default=0, help="Parallel worker processes (0 = auto by device, RAM, and workload)")
        p.add_argument("--force", action="store_true", help="Reconvert even when input SHA-256 is unchanged")
        p.add_argument("--dry-run", action="store_true", help="List planned conversions without writing files")
        p.add_argument("--report-json", type=str, default=None, help="Optional path to save JSON metrics report")
        p.set_defaults(func=handler)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
