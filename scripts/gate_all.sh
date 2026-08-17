#!/usr/bin/env bash
# Both lanes, serving first. Never mix the two pytest trees in one session.
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/gate_serving.sh
scripts/gate_evaluation.sh
