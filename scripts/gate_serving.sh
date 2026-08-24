#!/usr/bin/env bash
# Deploy gate: serving package only. Must pass without the relationship-quest-eval distribution.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff check .
# Canary coverage is deterministic and in-process. Never invoke either live script here.
uv run pytest tests/test_chat_canaries.py -q
uv run pytest -q --ignore=tests/test_chat_canaries.py
