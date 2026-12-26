---
name: reapmd
description: >-
  Change PDF files to Markdown for LLM data input offline.
  When the user wants offline PDF-to-Markdown output, use this skill.
---

# reapmd Offline PDF-to-Markdown Tool

Use this tool to change PDF files into clean Markdown for LLM input. Operate all steps locally on macOS, Linux, or Windows without internet access.

## Workspace Folders

- `./input`: Source PDF files.
- `./output`: Output Markdown files and asset folders.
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

Put source PDF files in `./input`. Then operate the tool:

```bash
python3 scripts/reapmd.py export --input ./input --output ./output
```

To change one PDF file, set `--input` to that file path:

```bash
python3 scripts/reapmd.py export --input ./input/example.pdf --output ./output/example.md
```

Use `--dry-run` to show planned files without disk writes. Use `--force` to change unchanged files again. Use `--device auto` for GPU acceleration (CUDA, MPS, or CPU fallback).

### 3. Operate the Benchmark

Operate the two-pass benchmark to measure speed, output counts, and zero-write idempotency:

```bash
python3 scripts/reapmd.py benchmark --input ./input --output ./output
```

Pass 1 changes all PDF files and records bytes written. Pass 2 makes sure that unchanged files write zero bytes.

### 4. Examine the Output Quality

Examine each output Markdown file in `./output`:

1. Read the YAML frontmatter for page, table, formula, and figure counts.
2. Make sure that `toc` line ranges agree with section headings.
3. Make sure that repeatable page headers, footers, and boilerplate images do not show in body text.
4. Make sure that all embedded images, graphs, and equations show in the Markdown or in `<stem>_assets/`.

## Related Documents

- [Deployment Guide](./references/deployment.md)
- [LICENSE](./LICENSE) and [NOTICE](./NOTICE)
