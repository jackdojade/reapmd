---
name: reapmd
description: >-
  Change PDF files to Markdown for LLM data input offline.
  When the user wants offline PDF-to-Markdown output, use this skill.
---

# reapmd Offline PDF-to-Markdown Tool

Use this tool to change PDF files into clean Markdown for LLM input. Operate all steps locally on macOS, Linux, or Windows without internet access.

## Workspace Folders (Development Only)

The `./input` and `./output` folders are only for development and testing inside this skill repository. When invoked on user files in another project, generated `.md` files and `<stem>_assets/` folders are stored in the same directory as each input PDF unless `--output` is specified.

- `./input`: Development source PDF files.
- `./output`: Development output Markdown files and asset folders.
- `./scripts`: Tool, setup, install, and release scripts.
- `./release`: Portable deployment archives.

## Procedure

### 1. Make Sure That Offline Mode Is Prepared

Operate the offline test before you start:

```bash
python3 scripts/reapmd.py check-offline
```

When the offline test fails, operate the setup script on a machine with internet access, or import cached models.

### 2. Change PDF Files to Markdown

By default, generated Markdown files and `<stem>_assets/` folders are saved in the same directory as each input PDF:

```bash
python3 scripts/reapmd.py export --input /path/to/docs
```

To change one PDF file, set `--input` to that file path (writes `/path/to/example.md` and `/path/to/example_assets/`):

```bash
python3 scripts/reapmd.py export --input /path/to/example.pdf
```

Pass `--output` to store generated files in a different location (for example, `./input` and `./output` during development in this repository):

```bash
python3 scripts/reapmd.py export --input ./input --output ./output
```

Use `--dry-run` to show planned files without disk writes. Use `--force` to change unchanged files again. Use `--device auto` for GPU acceleration (CUDA, MPS, or CPU fallback).

#### Worker and Device Tuning

Keep the default `--workers 0` (auto) for usual operation. Auto selection selects the worker count from the device, system RAM, VRAM, and page count.

- **Single GPU (Apple Silicon MPS or one CUDA GPU, 16 GB or more RAM)**: Auto uses a maximum of 2 workers. More than 2 workers causes GPU queue contention, more RAM use, and slower operation.
- **8 GB RAM systems or small batches (16 pages or fewer)**: Auto uses 1 worker to prevent memory disk-paging and more model load time.
- **Multi-core CPU-only systems (`--device cpu`, 16 or more cores, 32 GB or more RAM)**: Auto uses a maximum of 4 workers when RAM is sufficient.
- **Large PDFs (32 pages or more with default `--chunk-size 24`)**: Pages divide into balanced chunks across active workers. A single large PDF gets parallel speedup.

### 3. Operate the Benchmark

Operate the two-pass benchmark to measure speed, output counts, and zero-write idempotency:

```bash
python3 scripts/reapmd.py benchmark --input /path/to/docs
```

Pass 1 changes all PDF files and records bytes written. Pass 2 makes sure that unchanged files write zero bytes.

### 4. Examine the Output Quality

Examine each output Markdown file next to its source PDF (or in the explicit `--output` folder):

1. Read the YAML frontmatter for page, table, formula, and figure counts.
2. Make sure that `toc` line ranges agree with section headings.
3. Make sure that repeatable page headers, footers, and boilerplate images do not show in body text.
4. Make sure that all embedded images, graphs, and equations show in the Markdown or in `<stem>_assets/`.

## Related Documents

- [Deployment Guide](./references/deployment.md)
- [LICENSE](./LICENSE) and [NOTICE](./NOTICE)
