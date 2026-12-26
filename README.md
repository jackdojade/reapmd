# reapmd

`reapmd` is an offline PDF-to-Markdown tool for LLM data input. It operates locally on macOS, Linux, and Windows without internet access.

## Key Features

- **LLM-optimized Markdown**: YAML frontmatter includes page, table, formula, and figure counts, plus a line-indexed `toc` for fast section jumps.
- **No omitted images, graphs, or equations**: `pypdfium2` crops all diagrams and graphs at 250 DPI in RAM, and `CodeFormulaV2` exports LaTeX equations.
- **Automatic header and footer omission**: Cross-page spatial analysis removes repeatable header lines, footer lines, page numbers, and duplicate header logos.
- **Minimal disk writes**: In-memory image work, SHA-256 content-hash skip cache, image deduplication, and write-if-changed logic decrease SSD and HDD wear.
- **100% offline**: Local model caches and `HF_HUB_OFFLINE=1` prevent all network traffic.

## Repository Layout

### Core Files

- `LICENSE`: Full text of the PolyForm Noncommercial License 1.0.0.
- `NOTICE`: Official notice of copyright and third-party attributions.
- `README.md`: Project documentation in ASD-STE100 Issue 9.
- `SKILL.md`: Agent skill instructions.
- `pyproject.toml`: Python package metadata.

### Workspace Folders

- `input/`: Source PDF files (not stored in Git).
- `output/`: Output Markdown files and asset folders (not stored in Git).
- `scripts/`: Converter (`converter.py`), CLI (`reapmd.py`), runtime (`runtime.py`), setup (`setup.py`), release packager (`package_release.py`), and skill installer (`install.sh`).
- `release/`: Portable deployment archives.
- [Deployment Instructions](./references/deployment.md): Online and air-gapped deployment guide.

## Quick Start

1. Prepare the Python environment and cache models one time while online:

```bash
python3 scripts/setup.py --prefetch-models
```

2. Make sure that offline mode is prepared:

```bash
python3 scripts/reapmd.py check-offline
```

3. Put PDF files in `./input` and operate the tool:

```bash
python3 scripts/reapmd.py export --input ./input --output ./output
```

4. Install the skill symlinks for Antigravity, Codex, and Claude Code:

```bash
./scripts/install.sh
```

For air-gapped machines without internet access, read [Deployment Instructions](./references/deployment.md).

## Open-Source Alternatives and License Analysis

PolyForm Noncommercial License 1.0.0 restricts commercial use. Strong copyleft licenses (GPL-3.0 and AGPL-3.0) forbid more commercial restrictions and are not compatible with this license. Permissive licenses (MIT, Apache-2.0, and BSD) are compatible when initial notices stay included.

| Solution | License | Compatible with PolyForm NC 1.0.0 | Technical Notes |
| :--- | :--- | :--- | :--- |
| **Docling** (+ pypdfium2, Pillow, RapidOCR) | MIT / Apache-2.0 / BSD | Yes | Strong layout, accurate tables, LaTeX equations, offline OCR, CPU support. |
| **MarkItDown** | MIT | Yes | Fast text output, but no OCR, no equations, and weak table layout. |
| **MinerU** | GPL-3.0 | No (copyleft conflict) | Strong math output, but GPL-3.0 conflicts with PolyForm NC 1.0.0. |
| **Marker** | GPL-3.0 + RAIL-M | No (copyleft conflict) | High GPU speed, but GPL-3.0 conflicts with PolyForm NC 1.0.0. |
| **PyMuPDF4LLM** | AGPL-3.0 | No (copyleft conflict) | Fast digital PDF text output, but AGPL-3.0 conflicts with PolyForm NC 1.0.0. |

## Lessons From the Reference Implementation

Analysis of the prior `schematic-analysis` tool gave these design improvements:

- **Kept strengths**: `HF_HUB_OFFLINE=1`, `TableFormerMode.ACCURATE`, `CodeFormulaV2` loop guard, `RapidOCR` fallback, chunked operation, and compact GFM tables.
- **Generic headers and footers**: Replaced vendor-specific regex rules with automatic cross-page header and footer detection.
- **Full figure preservation**: Lowered the minimum crop filter from 100x70 pt to 12x12 pt so small graphs and diagrams stay in the output.
- **Clean glyph symbols**: Added `/Cxxxx` and HTML entity normalization so no raw glyph codes stay in the output.
- **Lower disk wear**: Added SHA-256 skip cache, in-RAM PNG optimization, image deduplication, and write-if-changed logic.

## Benchmark Results (23 Technical PDFs, 675 Pages)

Benchmark platform: Apple M1 Pro (16 GB RAM, CPU-only, 2 workers, 250 DPI PNG).

| Metric | Reference Tool (`schematic-analysis`) | `reapmd` (This Repo) |
| :--- | :--- | :--- |
| PDFs succeeded | 23 / 23 | 23 / 23 |
| Tables extracted | N/A | 477 compact GFM tables |
| Equations extracted | N/A | 37 LaTeX equations |
| Figures preserved | 496 PNGs (small figures omitted) | 1,092 figure links (919 unique PNGs) |
| Asset disk footprint | 95.14 MB | 63.19 MB (-33.6% disk writes) |
| Raw `/Cxxxx` glyph codes | 138 | 0 |
| Repeatable header/footer lines removed | Vendor regex only | 1,339 lines removed automatically |
| Second-pass unchanged re-run | Rewrites all files | 0 bytes written, 0 write ops (0.018 s) |

## License and Third-Party Attributions

Copyright 2026 Viktar Hryhoryeu. Read [NOTICE](./NOTICE) for the official notice of copyright.

`reapmd` uses the **PolyForm Noncommercial License 1.0.0** ([LICENSE](./LICENSE), https://polyformproject.org/licenses/noncommercial/1.0.0).

`reapmd` uses these permissive open-source packages (full notices in [NOTICE](./NOTICE)):

- **Docling** (`docling`, `docling-core`, `docling-parse`, `docling-ibm-models`): MIT License
- **pypdfium2**: Apache-2.0 / BSD-3-Clause
- **Pillow**: MIT-CMU License
- **RapidOCR**: Apache-2.0 License
- **PyTorch**: BSD-3-Clause / Apache-2.0
- **Transformers**: Apache-2.0 License
