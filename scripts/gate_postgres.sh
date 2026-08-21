#!/usr/bin/env bash
# Isolated PostgreSQL migration, content, and contract-test lane.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
: "${RQC_PG_TEST_ADMIN_URL:?set RQC_PG_TEST_ADMIN_URL to a disposable-test admin DSN}"
uv run python scripts/postgres_gate.py

