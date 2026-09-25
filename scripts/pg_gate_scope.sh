#!/usr/bin/env bash
# CI postgres 작업의 게이트 범위를 고른다. 출력은 GITHUB_OUTPUT 형식의 "scope=full|release" 한 줄.
#
# - PR이 아니면(main push 등) 언제나 full이다. publish는 main의 full 결과를 조건으로 삼는다.
# - PR에서 DB에 닿는 파일이 하나라도 바뀌면 full, 아니면 release(마이그레이션·콘텐츠 발행·검증만).
#
# 로컬 확인: GITHUB_EVENT_NAME=pull_request scripts/pg_gate_scope.sh <base> <head>
set -Eeuo pipefail
cd "$(dirname "$0")/.."

if [[ "${GITHUB_EVENT_NAME:-push}" != "pull_request" ]]; then
  echo "scope=full"
  exit 0
fi

base="${1:-HEAD^1}"
head="${2:-HEAD}"
if ! changed="$(git diff --name-only "$base" "$head")"; then
  # 비교 기준을 못 읽으면 좁히지 않는다.
  echo "scope=full"
  exit 0
fi

db_paths='^(alembic/|alembic\.ini$|pyproject\.toml$|uv\.lock$|\.github/workflows/'
db_paths+='|src/relationship_quest_chat/(adapters/(storage|content|draft_stream)/|adapters/http/readiness\.py$|content_cli/|operations/|assessment_worker/|ports/|config\.py$)'
db_paths+='|scripts/(db_ops/|postgres_gate\.py$|gate_postgres\.sh$|pg_gate_scope\.sh$)'
db_paths+='|tests/(conftest\.py$|support/|fixtures/postgres-schema\.sql$))'

if grep -Eq "$db_paths" <<<"$changed"; then
  echo "scope=full"
  exit 0
fi

# DB 표시(pg marker)가 붙은 테스트 파일을 고친 PR도 full이다.
while IFS= read -r path; do
  if [[ "$path" == tests/*.py && -f "$path" ]] && grep -q "mark\.pg" "$path"; then
    echo "scope=full"
    exit 0
  fi
done <<<"$changed"

echo "scope=release"
