# Security Policy

## Supported Versions

Security fixes are released for the current minor release line only:

| Version | Supported |
| ------- | --------- |
| 1.2.x   | Yes       |
| < 1.2.0 | No        |

Users running older versions should upgrade to the latest `1.2.x` release.

## Reporting a Vulnerability

Do **not** open a public GitHub issue for security vulnerabilities.

Send vulnerability reports by email to **`contact@jackdojade.top`** with the subject line:

`[reapmd security] <short summary>`

Include as much of the following as you can:

- Affected `reapmd` version and install channel (PyPI, `uv`, Scope A zip, or Git commit)
- Operating system, Python version, and runtime device (`cpu`, `mps`, `cuda`, or `xpu`)
- Clear reproduction steps or a minimal proof of concept
- Expected impact and any suggested mitigation

### Response Timeline

| Milestone | Target |
| --------- | ------ |
| Initial acknowledgment | Within 3 business days |
| Triage and severity assessment | Within 7 business days |
| Fix and coordinated disclosure | Target 30 days for High/Critical issues (may vary by upstream dependency fixes) |

If a report affects an upstream dependency (`docling-slim`, `pypdfium2`, `pillow`, `rapidocr`, `torch`, `transformers`, etc.), it will be triaged promptly and coordinated with the upstream project where appropriate.

## Offline-First Security Architecture

`reapmd` is designed to process sensitive documents locally with zero cloud exposure:

- **No cloud uploads or telemetry**: Conversion never transmits PDF contents, extracted text, images, or usage analytics over the network.
- **Hard offline guards**: The runtime enforces `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `HF_DATASETS_OFFLINE=1`, and `DO_NOT_TRACK=1` before loading Hugging Face or Docling stacks, and loads local model checkpoints with `local_files_only=True`.
- **Network access boundary**: Internet access is only used when a user explicitly runs `reapmd setup --prefetch-models` (one-time model download) or installs packages from PyPI / upstream repositories. Air-gapped deployments can stage verified model bundles offline.
- **Local archive safety**: Importing offline model bundles (`reapmd setup --import-models`) validates tar archive members against path traversal, symlinks, hardlinks, and special device nodes before extraction.
- **No non-free bundled fonts**: Compliance checks (`reapmd check-offline`) flag proprietary font artifacts and missing model checkpoints before conversion.
- **Minimal disk persistence**: Crops are processed in memory, unchanged PDFs are skipped via SHA-256 content hash, and outputs are written only when bytes change.
- **Static & dependency hygiene**: CI runs Python 3.9 launcher grammar checks, Python 3.10 compilation, stdlib unit/smoke tests, Bandit SAST scanning (`-ll`), and advisory dependency vulnerability checks (`pip-audit`). Weekly Dependabot updates track `pip` and `github-actions` dependencies.

## Release Verification, Rollback, and Disaster Recovery

### Verifying Release Artifacts

- **GitHub Releases (Scope A zip)**: Every tagged release (`v*.*.*`) publishes `reapmd-v<version>.zip` alongside `reapmd-v<version>.zip.sha256`. Verify the checksum before extracting:
  - macOS / Linux: `sha256sum -c reapmd-v<version>.zip.sha256` (or `shasum -a 256 -c reapmd-v<version>.zip.sha256`)
  - Windows (PowerShell): `Get-FileHash reapmd-v<version>.zip -Algorithm SHA256`
- **PyPI (`reapmd`)**: Packages are published directly from GitHub Actions via Trusted Publishing (OIDC) only after the CI validation job succeeds.

### Rollback and Recovery Procedures

- **GitHub Releases / source checkout**: If a release introduces a security or correctness regression, pin to the previous verified `v<version>` tag and checksummed Scope A archive while a patch release (`v<x.y.z+1>`) is prepared. Do not move or overwrite previously published release tags.
- **PyPI package**: PyPI releases are immutable. In the event of a broken or vulnerable release, the affected version is **yanked** on PyPI (preventing new installs while keeping lockfile reproducibility intact), followed by a forward patch release built from a new `v*.*.*` tag.
- **Documentation & landing page (Cloudflare Workers)**: The `reapmd-landing` Worker can be rolled back immediately to the previous deployment via Cloudflare Dashboard (**Workers & Pages → `reapmd-landing` → Deployments**) or `wrangler rollback` from the deployment workspace. Static assets are self-hosted and rebuildable from source.

## License Note

Security fixes and disclosures do not change repository licensing. Noncommercial use is governed by [LICENSE](./LICENSE); commercial use requires a separate license ([LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md)).
