#!/usr/bin/env bash
# Deploy gate: serving package only. Must pass without the relationship-quest-eval distribution.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff check .
uv run pytest -q
