<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jackdojade/reapmd/main/assets/logo-horizontal-transparent-light-text.svg" />
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/jackdojade/reapmd/main/assets/logo-horizontal-transparent-dark-text.svg" />
    <img alt="reapmd logo" src="https://raw.githubusercontent.com/jackdojade/reapmd/main/assets/logo-horizontal-transparent-dark-text.svg" width="240" />
  </picture>
</p>

# reapmd

> Turn heavy PDFs into crisp, LLM-ready Markdown — completely offline.

`reapmd` is an offline PDF-to-Markdown tool for LLM data input. It operates locally on macOS, Linux, and Windows without internet access.

> Free for noncommercial use ([LICENSE](./LICENSE)). A commercial license is necessary for commercial use ([LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md)).

## Key Features

- **LLM-optimized Markdown**: YAML frontmatter gives page, table, formula, and figure counts, and a line-indexed `toc` for fast section jumps.
- **GPU acceleration**: Automatic CUDA, MPS, and XPU operation speeds up layout analysis, tables, and `CodeFormulaV2`. CPU fallback stays available.

- **Figure and equation preservation**: `pypdfium2` crops diagrams and graphs at 250 DPI in RAM, and `CodeFormulaV2` exports LaTeX equations.
- **Boilerplate removal**: Cross-page spatial analysis removes repeatable headers, footers, and page numbers. `DocumentFigureClassifier` removes logos, QR codes, barcodes, and legal-section icons.
- **Minimal disk writes**: In-memory image work, a SHA-256 content-hash cache, image deduplication, and write-if-changed logic decrease SSD and HDD wear.
- **100% offline operation**: Local model caches and `HF_HUB_OFFLINE=1` prevent all network traffic.

## Example Output

The Markdown output includes YAML frontmatter, a line-indexed `toc`, LaTeX equations, and relative figure links.

```markdown
---
source_pdf: "example.pdf"
source_sha256: "e3b0c442..."
converter: "reapmd/1.2.4"
title: "Filter Design Note"
pages: 12
tables: 3
formulas: 4
figures: 2
header_footer_lines_removed: 24
boilerplate_images_omitted: 11
ocr_used: false
render_dpi: 250
image_format: "png"
toc:
  - { level: 1, title: "1. Transfer Function", page: 1, lines: "L18-L64" }
  - { level: 2, title: "2. Step Response", page: 4, lines: "L65-L120" }
---

## 1. Transfer Function

$$H(s) = \frac{1}{1 + sRC}$$

![Figure 1: Step response](./example_assets/fig_01.png)
```

## Worker and Device Behavior

The default `--workers 0` alternative selects the worker count automatically from the device type, RAM, VRAM, and page count.

- On 8 GB RAM systems or small batches (16 pages or fewer), auto selection uses 1 worker to prevent memory disk-paging.
- On single-GPU systems (Apple Silicon MPS or one CUDA GPU with 16 GB RAM or more), auto selection uses a maximum of 2 workers to prevent GPU queue contention.
- On CPU-only systems (`--device cpu` with 16 or more cores and 32 GB RAM or more), auto selection uses a maximum of 4 workers.
- For large PDFs (32 pages or more with default `--chunk-size 24`), pages divide into balanced chunks across active workers.
- Queue sequence starts with high page counts first (file bytes break equal counts) so long files complete earlier.

## Repository Layout

### Core Files

- `README.md`: Project documentation in ASD-STE100 Issue 9.
- `SKILL.md`: Agent skill instructions.
- `pyproject.toml`: Python package metadata with PEP 639 license declarations.

### Legal and Contribution Files

- `LICENSE`: Full text of the PolyForm Noncommercial License 1.0.0.
- `LICENSE-COMMERCIAL.md`: Standard terms and contact information for a commercial license.
- `NOTICE`: Official notice of copyright, license boundaries, and third-party attributions.
- `CONTRIBUTING.md`: Policy for issues, bug reports, and pull requests.

### Folders

- `.claude-plugin/`: Plugin and marketplace manifests (`plugin.json` and `marketplace.json`).
- `.github/`: GitHub Actions workflow for validation, GitHub Releases, and PyPI publishing.
- `assets/`: Project logo files in SVG format with the `Plus Jakarta Sans` font.
- `src/`: Python package (`src/reapmd/`: `converter.py`, `cli.py`, `runtime.py`, and `setup_env.py`) plus repository utilities (`src/install.py` and `src/package_release.py`).
- `references/`: Deployment guide ([Deployment Instructions](./references/deployment.md)) and offline license texts (`references/licenses/`).

## Quick Start

### Install from PyPI

Install the `reapmd` package and CLI with `pip` or `uv`:

```bash
pip install reapmd
```

```bash
uv tool install reapmd
```

Prepare the offline model cache one time while online. Then test and change a PDF file:

```bash
reapmd setup --prefetch-models
reapmd check-offline
```

```bash
reapmd export --input /path/to/example.pdf
```

### Install as an AI Agent Skill

Install the skill with `npx skills` (also indexed for [SkillsMP](https://skillsmp.com)):

```bash
npx skills add jackdojade/reapmd
```

For Claude Code plugins, add the marketplace and install the plugin from GitHub:

```text
/plugin marketplace add jackdojade/reapmd
/plugin install reapmd@reapmd
```

You can also get the `reapmd-v1.2.4.zip` archive and its `SHA-256` file from [GitHub Releases](https://github.com/jackdojade/reapmd/releases).

Use the installed `reapmd` package commands when possible. Without installation, use `python3 src/reapmd/cli.py` as an alternative to `reapmd`:

1. Install Python 3.10 or newer (or `uv`). The source launcher stays compatible with macOS system Python 3.9 when a Python 3.10+ runtime is available.
2. Prepare the Python environment and cache offline models one time while online:

```bash
reapmd setup --prefetch-models
```

3. Make sure that offline mode and model compliance are prepared:

```bash
reapmd check-offline
```

4. Change a PDF file or folder to Markdown. By default, output files stay in the same directory as each input PDF. Pass `--output` to select a different folder:

```bash
reapmd export --input /path/to/example.pdf
```

5. Install the skill for Antigravity, Codex, and Claude Code on macOS, Linux, or Windows:

```bash
python3 src/install.py
```

Note: Without installation, use `python3 src/reapmd/cli.py` with `setup --prefetch-models`, `check-offline`, or `export`.

For air-gapped machines, wheel supply rules, PyPI publishing, and SkillsMP listing, read [Deployment Instructions](./references/deployment.md).

## Contributions

You can open an issue to report a bug or a problem. This project does not accept pull requests (PRs) or external code changes. Read [CONTRIBUTING.md](./CONTRIBUTING.md) for more information.

## License and Third-Party Attributions

Copyright 2027 Viktar Hryhoryeu. Read [NOTICE](./NOTICE) for the full copyright notice and license boundary statement.

`reapmd` project files use the **PolyForm Noncommercial License 1.0.0** ([LICENSE](./LICENSE), https://polyformproject.org/licenses/noncommercial/1.0.0). That license applies only to `reapmd` files. Third-party Python packages, native libraries, offline model weights, and third-party fonts keep their own upstream licenses.

A different commercial license is necessary for commercial use. Read [LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md) for standard commercial terms. To get a commercial license, send an email to `contact@jackdojade.top` or go to https://reapmd.jackdojade.top.

Source-only supply (Scope A) is the standard release method for noncommercial and commercial users. Recipients install Python dependencies from PyPI and download model weights directly from upstream sources. Air-gapped deployments prepare an internal offline cache on an online machine in the same organization (Scope B1).

Key third-party components (complete list in [NOTICE](./NOTICE)):

- **Permissive packages (part 1)**: `docling-slim`, `docling-core`, `docling-parse`, `docling-ibm-models` (MIT), `doclang` (Apache-2.0), and `pypdfium2` (Apache-2.0 / BSD-3-Clause).
- **Permissive packages (part 2)**: `Pillow` (MIT-CMU), `RapidOCR` (Apache-2.0), `PyTorch` (BSD-3-Clause), `Transformers` (Apache-2.0), `NumPy` (BSD-3-Clause), and `pywin32` (PSF-2.0).
- **Weak-copyleft packages (file-level)**: `certifi` (MPL-2.0) and `tqdm` (MIT and MPL-2.0).
- **Weak-copyleft native or vendored libraries**: `opencv-python-headless` (FFmpeg LGPL-2.1+, plus Intel IPP ICV on x86/x86_64 wheels), `shapely` (GEOS LGPL-2.1), `scipy` (`libquadmath` LGPL-2.1+ and `GCC-exception-3.1`), `lxml` (static `libiconv` LGPL-2.1 and two unlicensed `isoschematron` XSL files in official wheels), and `setuptools` (`setuptools/_vendor/autocommand` LGPL-3.0 and `setuptools/config/_validate_pyproject` MPL-2.0).

- **Offline ML models**: `docling-layout-heron` (Apache-2.0), `docling-models` / TableFormer (CDLA-Permissive-2.0), `CodeFormulaV2` (CDLA-Permissive-2.0), `DocumentFigureClassifier-v2.5` (MIT, base Apache-2.0) / `v2.0` (Apache-2.0), and `RapidOCR` / `PaddleOCR` weights (Apache-2.0). Proprietary third-party fonts are not included.
- **Fonts**: `Plus Jakarta Sans` (SIL Open Font License 1.1, `OFL-1.1`, full text in [references/licenses/OFL-1.1.txt](./references/licenses/OFL-1.1.txt)) for the `reapmd` logo and visual materials.
