---
name: reapmd
description: >-
  Convert PDF files to clean, LLM-ready Markdown 100% offline, with tables,
  LaTeX equations, figures, OCR, and automatic boilerplate removal.
  Use when the user wants offline PDF-to-Markdown conversion or local PDF
  extraction for LLM input.
license: PolyForm-Noncommercial-1.0.0
compatibility: >-
  Python 3.10+ (thin launchers Python 3.9+) and 4 GB free disk space
  for offline models. Works on macOS, Linux, and Windows.
metadata:
  author: Viktar Hryhoryeu
  version: "1.2.4"
  homepage: https://reapmd.jackdojade.top
  repository: https://github.com/jackdojade/reapmd
---

# reapmd Offline PDF-to-Markdown Tool

Use this tool to change PDF files into clean Markdown for LLM input. Operate all steps locally on macOS, Linux, or Windows without internet access.

## Project Folders

By default, output Markdown files and `<stem>_assets/` folders stay in the same directory as each input PDF. Use `--output` to select a different folder.

- `./assets`: Project logo files in SVG format.
- `./src/reapmd`: Python package (`cli.py`, `converter.py`, `runtime.py`, and `setup_env.py`).
- `./src`: Skill install (`install.py`) and release (`package_release.py`) utilities.
- `./references`: Deployment instructions and offline license texts.

## Procedure

Use the installed `reapmd` package commands when possible. From a source checkout without installation, use `python3 src/reapmd/cli.py` as an alternative to `reapmd`.

### 1. Make Sure That Offline Mode Is Prepared

The Docling runtime uses Python 3.10 or newer. The source launcher stays compatible with macOS system Python 3.9. Operate the offline test before you start:

```bash
reapmd check-offline
```

Make sure that the JSON status shows no missing models and no proprietary fonts. When the test fails, operate `reapmd setup --prefetch-models` on a machine with internet access. You can also import a clean model bundle.

From a source checkout without installation, operate `python3 src/reapmd/cli.py check-offline`.

### 2. Change PDF Files to Markdown

By default, output Markdown files and `<stem>_assets/` folders stay in the same directory as each input PDF:

```bash
reapmd export --input /path/to/docs
```

To change one PDF file, set `--input` to that file path:

```bash
reapmd export --input /path/to/example.pdf
```

Set `--output` to keep output files in a different directory:

```bash
reapmd export --input /path/to/docs --output /path/to/markdown
```

Use `--dry-run` to show planned files without disk writes. Use `--force` to change unchanged files again. Use `--device auto` for GPU acceleration (CUDA, MPS, or CPU fallback).

#### Worker and Device Tuning

Keep the default `--workers 0` (auto) for usual operation. Auto selection calculates the worker count from the device, RAM, VRAM, and page count.

- **Single GPU (Apple Silicon MPS or one CUDA GPU, 16 GB or more RAM)**: Auto uses a maximum of 2 workers. More than 2 workers causes GPU queue contention, more RAM use, and slower operation.
- **8 GB RAM systems or small batches (16 pages or fewer)**: Auto uses 1 worker to prevent memory disk-paging and more model load time.
- **Multi-core CPU-only systems (`--device cpu`, 16 or more cores, 32 GB or more RAM)**: Auto uses a maximum of 4 workers when RAM is sufficient.
- **Large PDFs (32 pages or more with default `--chunk-size 24`)**: Pages divide into balanced chunks across active workers.

### 3. Operate the Benchmark

Operate the two-pass benchmark to measure speed, output counts, and zero-write idempotency:

```bash
reapmd benchmark --input /path/to/docs
```

Step 1 changes all PDF files and records bytes written. Step 2 makes sure that unchanged files write zero bytes.

### 4. Examine the Output Quality

Examine each output Markdown file adjacent to its source PDF (or in the `--output` folder):

1. Read the YAML frontmatter for page, table, formula, and figure counts.
2. Make sure that `toc` line ranges agree with section headings.
3. Make sure that repeatable page headers, footers, and boilerplate images do not show in body text.
4. Make sure that all embedded images, graphs, and equations show in the Markdown or in `<stem>_assets/`.

## License and Related Documents

Required Notice: Copyright 2027 Viktar Hryhoryeu

`reapmd` project files use the PolyForm Noncommercial License 1.0.0:
https://polyformproject.org/licenses/noncommercial/1.0.0

A different commercial license is necessary for commercial use (see `LICENSE-COMMERCIAL.md`, `contact@jackdojade.top`, https://reapmd.jackdojade.top).

The `Plus Jakarta Sans` font for the `reapmd` logo uses the SIL Open Font License 1.1 (`OFL-1.1`, see `references/licenses/OFL-1.1.txt`).

- [Deployment Guide](./references/deployment.md)
- [LICENSE](./LICENSE), [LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md), and [NOTICE](./NOTICE)
- [CONTRIBUTING.md](./CONTRIBUTING.md)
