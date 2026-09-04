#!/usr/bin/env bash
# Deploy gate: serving code only. Character-content evaluation remains a manual lane.
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/gate_serving.sh
