# reapmd Deployment Instructions

Deploy `reapmd` on macOS, Linux, or Windows for offline PDF-to-Markdown output.

## Requirements

- Python 3.10 or newer for the Docling runtime (the source launcher stays compatible with macOS system Python 3.9).
- 4 GB of free disk space for Python packages and offline models.
- 8 GB of RAM minimum (16 GB recommended for parallel workers).

## Worker and Memory Sizing

Keep `--workers 0` (auto) for usual operation. Auto selection calculates the worker count from the device, RAM, VRAM, and page count.

| System Profile | Auto Workers | Reason |
| :--- | :--- | :--- |
| 8 GB RAM (any device) | 1 | Prevents memory disk-paging and more model load time. |
| Small workload (16 pages or fewer) | 1 | More worker startup takes more time than it saves. |
| 16 GB+ RAM, single GPU (MPS or one CUDA GPU) | 2 maximum | Overlaps CPU and GPU steps without GPU queue contention. |
| 32 GB+ RAM, CPU-only (`--device cpu`, 16+ cores) | 4 maximum | Scales across CPU cores when RAM permits. |

One worker uses 1.2 GB to 2.5 GB of RAM. For PDFs of 32 pages or more with default `--chunk-size 24`, pages divide into balanced chunks across active workers.

## Online Machine Setup (One-Time Preparation)

You can install `reapmd` from PyPI or from the repository:

1. For PyPI, operate `pip install reapmd` or `uv tool install reapmd`.
2. For offline model setup after a PyPI install, operate `reapmd setup --prefetch-models` and then `reapmd check-offline`.

For the repository or skill package:

1. Get `reapmd` from Git (`https://github.com/jackdojade/reapmd`), [GitHub Releases](https://github.com/jackdojade/reapmd/releases) (`reapmd-v1.2.2.zip`), `npx skills add jackdojade/reapmd`, or Claude Code `/plugin`.
2. Open a terminal in the target folder.
3. Operate the setup command to install `docling-slim` dependencies and cache offline models (without installation, use `python3 src/reapmd/cli.py` as an alternative to `reapmd`):

```bash
reapmd setup --prefetch-models
```

For faster CPU-only OCR, optionally install `onnxruntime` through the `feat-ocr-rapidocr-onnx` component. When `onnxruntime` is installed, the converter selects it automatically.

4. Make sure that offline mode and model compliance are prepared:

```bash
reapmd check-offline
```

5. Install the skill for Antigravity, Codex, and Claude Code:

```bash
python3 src/install.py
```

## Release Scopes

When you supply `reapmd` or its dependencies, follow the correct scope.

### Scope A — Source-Only Supply (Standard External Release)

Scope A is the standard supply method for noncommercial and commercial releases.

1. Supply only the Git repository, `reapmd-v1.2.2.zip`, its `SHA-256` file from [GitHub Releases](https://github.com/jackdojade/reapmd/releases), the PyPI `reapmd` package, or agent skill channels.
2. Tell external recipients to install Python dependencies from PyPI and download model weights with `reapmd setup --prefetch-models` (or `python3 src/reapmd/cli.py setup --prefetch-models` from a source checkout).

Source-only supply prevents third-party binary supply and LGPL related-source obligations.

### Scope B1 — Internal Air-Gapped Deployment

Use this standard air-gapped procedure for commercial and personal offline machines in one legal entity. Prepare the Python wheel cache and model archive on an internal online machine, then copy them offline.

1. On a machine with cached models, export a clean model bundle (exports only the 5 necessary model folders, removes non-free fonts automatically, and adds `models/LICENSES/`):

```bash
reapmd setup --skip-install --export-models /path/to/reapmd-models.tar.gz
```

2. Copy `reapmd-v1.2.2.zip`, `reapmd-models.tar.gz`, and the Python wheel cache to the target machine.
3. Decompress `reapmd-v1.2.2.zip` on the target machine.
4. Install Python dependencies from the local wheel cache into `.venv`.
5. Import the clean offline model bundle:

```bash
reapmd setup --skip-install --import-models /path/to/reapmd-models.tar.gz
```

6. Make sure that offline mode and model compliance are prepared:

```bash
reapmd check-offline
```

### Scope B2 — External Third-Party Air-Gapped Wheel Supply

Standard `reapmd` releases do not supply third-party Python wheels externally. This scope applies only when a custom agreement or external distributor supplies prebuilt wheel caches offline. Complete all steps below:

1. Export the license and notice bundle from the correct Python runtime:

```bash
reapmd setup --skip-install --export-licenses /path/to/third-party-licenses
```

2. Include the exported `third-party-licenses` folder with the wheel cache. It contains 9 full license texts (`Apache-2.0`, `CDLA-Permissive-2.0`, `LGPL-2.1`, `GPL-2.0`, `LGPL-3.0`, `GPL-3.0`, `GCC-exception-3.1`, `MPL-2.0`, `FTL`), upstream package notices, and `WHEEL_COMPLIANCE_MANIFEST.md`.
3. Supply related source archives on the same storage media (or a binding 3-year written offer) for all LGPL components (`FFmpeg-LGPL`, `GEOS`, `libquadmath`, `setuptools/_vendor/autocommand`, and `lxml`/`libiconv`). Third-party URLs alone do not satisfy offline LGPL source supply.

Also complete these technical checks:

4. Supply MPL-2.0 source availability for `certifi`, `tqdm`, and `setuptools/config/_validate_pyproject`.
5. Keep LGPL libraries dynamically swappable. Do not freeze the tool into a single-file static executable without LGPL relinking materials.
6. If you include `lxml` wheels externally, assemble `lxml` dynamically against system `libiconv`. Remove `lxml/isoschematron/resources/xsl/RNG2Schtrn.xsl` and `XSD2Schtrn.xsl`.

For x86 or x86_64 `opencv-python-headless` wheels:

7. Assemble OpenCV from source with `-DWITH_IPP=OFF` (and `-DWITH_FFMPEG=OFF` if optional). This removes the Intel IPP ICV restriction and FFmpeg LGPL obligation.

## Assemble a Release Archive

Operate the release script from the repository root:

```bash
python3 src/package_release.py
```

The script checks `LICENSE`, `NOTICE` (with the `Required Notice:` line), and `references/licenses/`. It writes a clean `reapmd-v1.2.2.zip` archive in `./private/release/`.

## PyPI Trusted Publishing

The GitHub Actions workflow publishes pure-Python `reapmd` source and wheel artifacts to PyPI when you push a `v*.*.*` tag. It uses OpenID Connect (OIDC) Trusted Publishing without stored API tokens.

Complete this one-time setup on PyPI and GitHub:

1. In PyPI, open **Account Settings** > **Publishing** and add a pending publisher.
2. Set the PyPI project name to `reapmd`, owner to `jackdojade`, repository to `reapmd`, workflow to `ci.yml`, and environment to `pypi`.
3. In GitHub, open **Settings** > **Environments** and make the `pypi` environment.
4. Make sure that the tag version agrees with `pyproject.toml`, `src/reapmd/__init__.py`, `src/reapmd/converter.py`, `src/package_release.py`, `SKILL.md`, and `.claude-plugin/` manifests.
5. Push the `v*.*.*` tag to start validation, GitHub Release assembly, and PyPI publication.

To assemble and test PyPI artifacts locally before you push a tag:

```bash
uv build
```

## SkillsMP Listing

[SkillsMP](https://skillsmp.com) automatically finds `SKILL.md` files in public GitHub repositories. It has no manual submission page. Continuous integration checks the `SKILL.md` frontmatter on each push.

1. Keep the repository public with `SKILL.md` and `LICENSE` at the repository root.
2. Keep the `skillsmp` topic on the GitHub repository for discovery.
3. To manage or refresh the repository on `skillsmp.com`, sign in with GitHub and open **Menu** > **My repositories**.

Personal repositories connect automatically when you sign in with GitHub. Each repository receives one free manual refresh each UTC day. Public repositories and topics do not guarantee inclusion or a fixed update schedule.
