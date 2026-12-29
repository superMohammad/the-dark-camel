#!/usr/bin/env bash
# Installs what is needed into .venv on first use, then opens the workspace on http://localhost:8765
set -euo pipefail
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/"; exit 1; }
command -v bwrap >/dev/null || { echo "bubblewrap is required: sudo apt install bubblewrap"; exit 1; }
exec uv run --no-dev qwen-harness "$@"
