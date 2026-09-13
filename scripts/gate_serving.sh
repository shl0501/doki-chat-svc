#!/usr/bin/env bash
# Deploy gate: serving package only. Must pass without the relationship-quest-eval distribution.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff check .
# Canary coverage is deterministic and in-process. Never invoke either live script here.
uv run pytest tests/operations/test_chat_canaries.py -q
# PostgreSQL contracts execute once in the isolated database gate.
uv run pytest -q -m 'not pg and not capacity_probe' --ignore=tests/operations/test_chat_canaries.py --durations=20
