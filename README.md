# reapmd

`reapmd` is an offline PDF-to-Markdown tool for LLM data input. It operates locally on macOS, Linux, and Windows without internet access.

## Key Features

- **LLM-optimized Markdown**: YAML frontmatter includes page, table, formula, and figure counts, plus a line-indexed `toc` for fast section jumps.
- **GPU and parallel speed**: Automatic CUDA, MPS, and XPU acceleration speeds up layout, tables, and `CodeFormulaV2` (`float16` or `bfloat16`) with CPU fallback.
- **No omitted technical figures or equations**: `pypdfium2` crops diagrams and graphs at 250 DPI in RAM, and `CodeFormulaV2` exports LaTeX equations.
- **Boilerplate removal**: Cross-page spatial analysis and `DocumentFigureClassifier` remove repeatable headers, footers, page numbers, vendor logos, QR codes, barcodes, and legal-section icons.
- **Minimal disk writes**: In-memory image work, SHA-256 content-hash skip cache, image deduplication, and write-if-changed logic decrease SSD and HDD wear.
- **100% offline**: Local model caches and `HF_HUB_OFFLINE=1` prevent all network traffic.

Auto worker selection uses device type, RAM, VRAM, and page count. Page-count queue sequence and balanced chunk division decrease wall time for batches and single large PDFs.

## Repository Layout

### Core Files

- `LICENSE`: Full text of the PolyForm Noncommercial License 1.0.0.
- `NOTICE`: Official notice of copyright and third-party attributions.
- `README.md`: Project documentation in ASD-STE100 Issue 9.
- `SKILL.md`: Agent skill instructions.
- `pyproject.toml`: Python package metadata.

### Workspace Folders

- `input/`: Development source PDF files only (not stored in Git).
- `output/`: Development output Markdown files and asset folders only (not stored in Git).
- `scripts/`: Converter (`converter.py`), CLI (`reapmd.py`), runtime (`runtime.py`), setup (`setup.py`), release packager (`package_release.py`), and OS-agnostic skill installer (`install.py`).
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

3. Change a PDF file or folder to Markdown. By default, the tool writes Markdown and `<stem>_assets/` in the same directory as each input PDF. Pass `--output` to use a different directory, for example `./output` during repository development:

```bash
python3 scripts/reapmd.py export --input /path/to/example.pdf
```

4. Install the skill on macOS, Linux, or Windows for Antigravity, Codex, and Claude Code:

```bash
python3 scripts/install.py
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

## Benchmark Results

### 5-PDF Representative Batch (v1.0.0 vs v1.1.0)

Benchmark platform: Apple M1 Pro (16 GB RAM, MPS GPU, 2 workers, batch 16, 250 DPI PNG).

| Document Type (Pages) | v1.0.0 Time | v1.1.0 Time | Speedup | Boilerplate Images Omitted |
| :--- | :--- | :--- | :--- | :--- |
| Equation-heavy datasheet (48p, 10 eq) | 392.07 s | 90.45 s | 4.33x | 50 |
| Technical application note (69p, 12 eq) | 484.10 s | 107.18 s | 4.52x | 69 |
| Large component catalog (106p, 102 tbl) | 356.94 s | 323.10 s | 1.10x | 77 |
| Small-signal datasheet (14p, 40 fig) | 24.18 s | 24.51 s | 0.99x | 13 |
| Vector CAD drawing (7p, 156 hf lines) | 25.49 s | 26.20 s | 0.97x | 0 |
| **5-PDF Batch Total (242p)** | **1,282.78 s worker** | **571.44 s worker (328.29 s wall)** | **2.24x** | **209 omitted, 334 kept** |

Pass 2 unchanged re-run skipped all 5 PDFs in 0.021 s with 0 bytes written and 0 disk write operations.

### Worker Scaling Benchmark (8-PDF Batch and Single Large PDF)

Benchmark platform: Apple M1 Pro (10 cores, 16 GB RAM, MPS GPU, `--device auto`, batch 16, 250 DPI PNG).

The 8-PDF balanced batch (71 pages total) measured 1 to 5 workers:

| Workers | Wall Time | Throughput | Speedup vs 1 Worker | Sum of File Times | Contention Factor | Peak RSS |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | 110.39 s | 0.64 p/s | 1.00x | 107.79 s | 1.00x | 2.22 GB |
| 2 (auto) | 78.10 s | 0.91 p/s | 1.41x | 138.06 s | 1.28x | 3.43 GB |
| 3 | 81.68 s | 0.87 p/s | 1.35x | 203.46 s | 1.89x | 4.46 GB |
| 4 | 94.59 s | 0.75 p/s | 1.17x | 298.16 s | 2.77x | 5.79 GB |
| 5 | 90.66 s | 0.78 p/s | 1.22x | 332.91 s | 3.09x | 5.48 GB |

Two workers gave the shortest wall time (29.3% less than 1 worker) because CPU steps overlap with GPU steps. On Apple Silicon, Docling runs `TableFormer` and `pypdfium2` on the CPU while layout, `CodeFormulaV2`, and `DocumentFigureClassifier` run on MPS. Three or more workers caused shared-GPU contention (1.89x to 3.09x slower for each file), more model load time, and more RAM use.

Balanced chunk division also decreased wall time for a single large PDF (`tps745-q1.pdf`, 48 pages, 20 tables, 10 formulas, 46 figures):

| Mode | Wall Time | Throughput | Speedup | Output Parity |
| :--- | :--- | :--- | :--- | :--- |
| `--workers 1` (sequential chunks) | 63.73 s | 0.75 p/s | 1.00x | Baseline |
| `--workers 0` (auto 2 workers, 2 chunks) | 53.15 s | 0.90 p/s | 1.20x | Byte-for-byte identical Markdown and 46 PNGs |

Automatic selection of workers limits single-GPU systems to a maximum of 2 workers. It uses 1 worker for 8 GB RAM or 16 pages or fewer. On CPU-only systems with 32 GB RAM or more, it uses a maximum of 4 workers. Queue sequence uses page count first (file bytes break equal counts) so long low-byte PDFs start first.

### Full 23-PDF Corpus (675 Pages)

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
