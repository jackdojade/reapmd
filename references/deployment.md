# reapmd Deployment Instructions

Deploy `reapmd` on macOS, Linux, or Windows for offline PDF-to-Markdown output.

## Requirements

- Python 3.9 or newer.
- 4 GB of free disk space for Python packages and local Docling models.
- 8 GB of RAM minimum (16 GB recommended for parallel workers).

## Online Machine Setup (One-Time Preparation)

1. Decompress the release archive from `./release/reapmd-v1.1.0.zip`.
2. Open a terminal in the target folder.
3. Operate the setup script to install dependencies and cache models:

```bash
python3 scripts/setup.py --prefetch-models
```

4. Make sure that offline mode is prepared:

```bash
python3 scripts/reapmd.py check-offline
```

5. Install the skill on macOS, Linux, or Windows for Antigravity, Codex, and Claude Code:

```bash
python3 scripts/install.py
```

## Air-Gapped Machine Deployment

Use this procedure to deploy `reapmd` on a machine without internet access.

1. On a machine with cached models, export the model bundle:

```bash
python3 scripts/setup.py --export-models ./release/reapmd-models.tar.gz
```

2. Copy `./release/reapmd-v1.1.0.zip`, `./release/reapmd-models.tar.gz`, and the Python wheel cache to the target machine.
3. Decompress `reapmd-v1.1.0.zip` on the target machine.
4. Install Python dependencies from the local wheel cache into `.venv`.
5. Import the offline model bundle:

```bash
python3 scripts/setup.py --skip-install --import-models ./release/reapmd-models.tar.gz
```

6. Make sure that offline mode is prepared:

```bash
python3 scripts/reapmd.py check-offline
```

## Assemble a New Release Archive

Operate the release script from the repository root:

```bash
python3 scripts/package_release.py
```

The script writes a compact archive to `./release/reapmd-v1.1.0.zip`. The archive does not include `./input/`, `./output/`, or confidential files.
