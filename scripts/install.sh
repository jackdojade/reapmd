#!/usr/bin/env bash
# Required Notice: Copyright 2026 Viktar Hryhoryeu
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$REPO_DIR/scripts/install.py"
