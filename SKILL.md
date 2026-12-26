---
name: reapmd
description: >-
  Change PDF files to Markdown for LLM data input offline.
  When the user wants offline PDF-to-Markdown output, use this skill.
---

# reapmd Offline PDF-to-Markdown Tool

Use this tool to change PDF files into clean Markdown for LLM input. Operate all steps locally on macOS, Linux, or Windows without internet access.

## Workspace Folders (Development Only)

The `./input` and `./output` folders are only for development and tests in this skill repository. When you use this tool in a different project, output files stay in the input PDF directory. Use `--output` to select a different folder.

- `./input`: Development source PDF files.
- `./output`: Development output Markdown files and asset folders.
- `./scripts`: Tool, setup, install, and release scripts.
- `./references`: Deployment instructions and offline license texts.
- `./release`: Portable source-only release archives.

## Procedure

### 1. Make Sure That Offline Mode Is Prepared

The Docling runtime uses Python 3.10 or newer. Thin launcher scripts stay compatible with macOS system Python 3.9. Operate the offline test before you start:

```bash
python3 scripts/reapmd.py check-offline
```

Make sure that the JSON status shows no missing models and no proprietary fonts. When the test fails, operate `python3 scripts/setup.py --prefetch-models` on a machine with internet access. You can also import a clean model bundle.

### 2. Change PDF Files to Markdown

By default, output Markdown files and `<stem>_assets/` folders stay in the same directory as each input PDF:

```bash
python3 scripts/reapmd.py export --input /path/to/docs
```

To change one PDF file, set `--input` to that file path:

```bash
python3 scripts/reapmd.py export --input /path/to/example.pdf
```

Set `--output` to keep output files in a different directory:

```bash
python3 scripts/reapmd.py export --input ./input --output ./output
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
python3 scripts/reapmd.py benchmark --input /path/to/docs
```

Step 1 changes all PDF files and records bytes written. Step 2 makes sure that unchanged files write zero bytes.

### 4. Examine the Output Quality

Examine each output Markdown file adjacent to its source PDF (or in the `--output` folder):

1. Read the YAML frontmatter for page, table, formula, and figure counts.
2. Make sure that `toc` line ranges agree with section headings.
3. Make sure that repeatable page headers, footers, and boilerplate images do not show in body text.
4. Make sure that all embedded images, graphs, and equations show in the Markdown or in `<stem>_assets/`.

## License and Related Documents

Required Notice: Copyright 2026 Viktar Hryhoryeu

`reapmd` project files use the PolyForm Noncommercial License 1.0.0:
https://polyformproject.org/licenses/noncommercial/1.0.0

- [Deployment Guide](./references/deployment.md)
- [LICENSE](./LICENSE) and [NOTICE](./NOTICE)
