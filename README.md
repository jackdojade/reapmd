# reapmd

`reapmd` is an offline PDF-to-Markdown tool for LLM data input. It operates locally on macOS, Linux, and Windows without internet access.

## Key Features

- **LLM-optimized Markdown**: YAML frontmatter gives page, table, formula, and figure counts, and a line-indexed `toc` for fast section jumps.
- **GPU and parallel acceleration**: Automatic CUDA, MPS, and XPU function speeds up layout analysis, tables, and `CodeFormulaV2` (`float16` or `bfloat16`) with CPU fallback.
- **Figure and equation preservation**: `pypdfium2` crops diagrams and graphs at 250 DPI in RAM, and `CodeFormulaV2` exports LaTeX equations.
- **Boilerplate removal**: Cross-page spatial analysis and `DocumentFigureClassifier` remove repeatable headers, footers, page numbers, vendor logos, QR codes, barcodes, and legal-section icons.
- **Minimal disk writes**: In-memory image work, a SHA-256 content-hash cache, image deduplication, and write-if-changed logic decrease SSD and HDD wear.
- **100% offline operation**: Local model caches and `HF_HUB_OFFLINE=1` prevent all network traffic.

## Worker and Device Behavior

The default `--workers 0` alternative selects the worker count automatically from the device type, RAM, VRAM, and page count.

- On 8 GB RAM systems or small batches (16 pages or fewer), auto selection uses 1 worker to prevent memory disk-paging.
- On single-GPU systems (Apple Silicon MPS or one CUDA GPU with 16 GB RAM or more), auto selection uses a maximum of 2 workers to prevent GPU queue contention.
- On CPU-only systems (`--device cpu` with 16 or more cores and 32 GB RAM or more), auto selection uses a maximum of 4 workers.
- For large PDFs (32 pages or more with default `--chunk-size 24`), pages divide into balanced chunks across active workers.
- Queue sequence starts with high page counts first (file bytes break equal counts) so long files finish earlier.

## Repository Layout

### Core Files

- `LICENSE`: Full text of the PolyForm Noncommercial License 1.0.0.
- `NOTICE`: Official notice of copyright, license boundaries, and third-party attributions.
- `README.md`: Project documentation in ASD-STE100 Issue 9.
- `SKILL.md`: Agent skill instructions.
- `pyproject.toml`: Python package metadata with PEP 639 license declarations.

### Folders

- `input/`: Development source PDF files only (not included in Git).
- `output/`: Development output Markdown files and asset folders only (not included in Git).
- `scripts/`: Converter (`converter.py`), CLI (`reapmd.py`), runtime discovery (`runtime.py`), setup (`setup.py`), release packager (`package_release.py`), and installer (`install.py`).
- `references/`: Deployment guide ([Deployment Instructions](./references/deployment.md)) and offline license texts (`references/licenses/`).
- `release/`: Portable source-only release archives (not included in Git).

## Quick Start

1. Install Python 3.10 or newer (or `uv`). Thin launcher scripts stay compatible with macOS system Python 3.9 when a Python 3.10+ runtime is available.
2. Prepare the Python environment and cache offline models one time while online:

```bash
python3 scripts/setup.py --prefetch-models
```

3. Make sure that offline mode and model compliance are prepared:

```bash
python3 scripts/reapmd.py check-offline
```

4. Change a PDF file or folder to Markdown. By default, output files stay in the same directory as each input PDF. Pass `--output` to select a different folder:

```bash
python3 scripts/reapmd.py export --input /path/to/example.pdf
```

5. Install the skill for Antigravity, Codex, and Claude Code on macOS, Linux, or Windows:

```bash
python3 scripts/install.py
```

For air-gapped machines and wheel supply rules, read [Deployment Instructions](./references/deployment.md).

## Open-Source Alternatives and License Compatibility

PolyForm Noncommercial License 1.0.0 restricts commercial use. Strong copyleft licenses (GPL-3.0 and AGPL-3.0) forbid more commercial restrictions and do not agree with this license. Permissive and file-level weak-copyleft licenses are compatible when initial notices stay included.

| Solution | License | Compatible with PolyForm NC 1.0.0 | Technical Notes |
| :--- | :--- | :--- | :--- |
| **Docling** (`docling-slim`) | MIT / Apache-2.0 / BSD | Yes | Accurate layout, accurate tables, LaTeX equations, offline OCR, and CPU or GPU function. |
| **MarkItDown** | MIT | Yes | Fast text output, but no OCR, no equations, and weak table layout. |
| **MinerU** | GPL-3.0 | No (copyleft mismatch) | Strong math output, but GPL-3.0 does not agree with PolyForm NC 1.0.0. |
| **Marker** | GPL-3.0 + RAIL-M | No (copyleft mismatch) | Fast GPU output, but GPL-3.0 does not agree with PolyForm NC 1.0.0. |
| **PyMuPDF4LLM** | AGPL-3.0 | No (copyleft mismatch) | Fast digital PDF text output, but AGPL-3.0 does not agree with PolyForm NC 1.0.0. |

## License and Third-Party Attributions

Copyright 2026 Viktar Hryhoryeu. Read [NOTICE](./NOTICE) for the full copyright notice and license boundary statement.

`reapmd` project files use the **PolyForm Noncommercial License 1.0.0** ([LICENSE](./LICENSE), https://polyformproject.org/licenses/noncommercial/1.0.0). That license applies only to `reapmd` files. Third-party Python packages, native libraries, and offline model weights keep their own upstream licenses.

Source-only supply (Scope A) is the recommended external release method. Recipients install Python dependencies from PyPI and download model weights directly from upstream sources.

Key third-party components (complete list in [NOTICE](./NOTICE)):

- **Permissive packages**: `docling-slim`, `docling-core`, `docling-parse`, and `docling-ibm-models` (MIT), `pypdfium2` (Apache-2.0 / BSD-3-Clause), `Pillow` (MIT-CMU), `RapidOCR` (Apache-2.0), `PyTorch` (BSD-3-Clause with multi-license bundled dependencies), `Transformers` (Apache-2.0), `NumPy` (BSD-3-Clause with `GCC-exception-3.1`), and Windows `pywin32` (PSF-2.0).
- **Weak-copyleft packages (file-level)**: `certifi` (MPL-2.0) and `tqdm` (MIT and MPL-2.0).
- **Weak-copyleft native or vendored libraries**: `opencv-python-headless` (FFmpeg LGPL-2.1+), `shapely` (GEOS LGPL-2.1), `scipy` (`libquadmath` LGPL-2.1+ and `GCC-exception-3.1`), `lxml` (static `libiconv` LGPL-2.1 and two unlicensed `isoschematron` XSL files in official wheels), and `setuptools` (`autocommand` LGPL-3.0 and `validate-pyproject` MPL-2.0).
- **Offline ML models**: `docling-layout-heron` (Apache-2.0), `docling-models` / TableFormer (CDLA-Permissive-2.0), `CodeFormulaV2` (CDLA-Permissive-2.0), `DocumentFigureClassifier-v2.0` (Apache-2.0), and `RapidOCR` / `PaddleOCR` weights (Apache-2.0). Proprietary third-party fonts (`FZYTK.TTF`) are not included and are removed.
