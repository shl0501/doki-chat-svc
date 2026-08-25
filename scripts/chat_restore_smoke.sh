#!/usr/bin/env bash
set -Eeuo pipefail

command -v docker >/dev/null
command -v curl >/dev/null
command -v python3 >/dev/null

RQC_RESTORE_PROJECT="rqc-chat-restore-${$}"
case "$RQC_RESTORE_PROJECT" in
  rqc-chat-restore-[0-9]*) ;;
  *) echo "unsafe Compose project name" >&2; exit 2 ;;
esac

RQC_RESTORE_TEMP="$(mktemp -d "${TMPDIR:-/tmp}/rqc-chat-restore.XXXXXX")"
case "$RQC_RESTORE_TEMP" in
  "${TMPDIR:-/tmp}"/rqc-chat-restore.*) ;;
  *) echo "unsafe temporary directory" >&2; exit 2 ;;
esac

export RQC_CHAT_IMAGE="${RQC_CHAT_IMAGE:-relationship-quest-chat:restore-smoke}"
export RQC_PLATFORM_CHAT_NETWORK="${RQC_RESTORE_PROJECT}-network"
export RQC_LOCAL_API_PORT="${RQC_LOCAL_API_PORT:-18011}"
export RQC_LOCAL_DB_PORT="${RQC_LOCAL_DB_PORT:-55430}"
export RQC_INTERNAL_AUTH_TOKEN="${RQC_INTERNAL_AUTH_TOKEN:-local-chat-token}"
export RQC_CONTENT_ARTIFACT_HOST_PATH="${RQC_CONTENT_ARTIFACT_HOST_PATH:-/tmp}"
export RQC_DATABASE_URL="${RQC_DATABASE_URL:-postgresql+psycopg://rqc-runtime:rqc-runtime-local-only@postgres:5432/rqc}"
export RQC_MIGRATION_DATABASE_URL="${RQC_MIGRATION_DATABASE_URL:-postgresql+psycopg://rqc-migration:rqc-migration-local-only@postgres:5432/rqc}"
export RQC_CONTENT_DATABASE_URL="${RQC_CONTENT_DATABASE_URL:-postgresql+psycopg://rqc-content:rqc-content-local-only@postgres:5432/rqc}"
export RQC_ADMIN_DATABASE_URL="${RQC_ADMIN_DATABASE_URL:-postgresql+psycopg://rqc-admin:rqc-local-admin-only@postgres:5432/rqc}"
export RQC_ENV=development

RQC_RESTORE_COMPOSE=(docker compose --project-name "$RQC_RESTORE_PROJECT" -f compose.yaml -f compose.local.yaml)
cleanup() {
  "${RQC_RESTORE_COMPOSE[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
  if [[ -d "$RQC_RESTORE_TEMP" && "$RQC_RESTORE_TEMP" == "${TMPDIR:-/tmp}"/rqc-chat-restore.* ]]; then
    rm -rf -- "$RQC_RESTORE_TEMP"
  fi
}
trap cleanup EXIT INT TERM

docker build -f docker/chat-svc.Dockerfile -t "$RQC_CHAT_IMAGE" .
"${RQC_RESTORE_COMPOSE[@]}" up -d chat-api

RQC_RESTORE_BASE_URL="http://127.0.0.1:${RQC_LOCAL_API_PORT}"
for _ in $(seq 1 60); do
  if curl --fail --silent --max-time 3 "$RQC_RESTORE_BASE_URL/ready" >/dev/null; then
    break
  fi
  sleep 1
done

RQC_RESTORE_HEADERS=(
  -H "X-User-Id: restore-smoke-user"
  -H "X-RQC-Internal-Token: ${RQC_INTERNAL_AUTH_TOKEN}"
)
RQC_RESTORE_CATALOG="$(curl --fail --silent "${RQC_RESTORE_HEADERS[@]}" "$RQC_RESTORE_BASE_URL/v1/characters")"
read -r RQC_RESTORE_CHARACTER RQC_RESTORE_CHAPTER < <(
  python3 -c 'import json,sys; c=json.load(sys.stdin)[0]; print(c["characterId"], c["chapters"][0]["chapterId"])' <<<"$RQC_RESTORE_CATALOG"
)
curl --fail --silent \
  "${RQC_RESTORE_HEADERS[@]}" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: restore-smoke-session-1' \
  --data '{}' \
  "$RQC_RESTORE_BASE_URL/v1/me/characters/$RQC_RESTORE_CHARACTER/chapters/$RQC_RESTORE_CHAPTER/session" \
  >/dev/null

RQC_RESTORE_BACKUP="$RQC_RESTORE_TEMP/chat.dump"
"${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
  pg_dump -U rqc -d rqc --format=custom --no-owner --no-privileges >"$RQC_RESTORE_BACKUP"
test -s "$RQC_RESTORE_BACKUP"

"${RQC_RESTORE_COMPOSE[@]}" exec -T postgres createdb -U rqc rqc_restore
"${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
  pg_restore -U rqc -d rqc_restore --exit-on-error --no-owner --no-privileges \
  <"$RQC_RESTORE_BACKUP"

snapshot() {
  local database="$1"
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U rqc -d "$database" -At <<'SQL'
SELECT 'alembic=' || version_num FROM alembic_version;
SELECT 'release=' || release_id FROM content.content_release_head WHERE singleton = 1;
SELECT 'playthroughs=' || count(*) FROM runtime.quest_playthroughs;
SELECT 'runs=' || count(*) FROM runtime.chapter_runs;
SELECT 'open_run_pins=' || count(*)
FROM runtime.run_content_pins p
JOIN runtime.chapter_runs r ON r.id = p.run_id
WHERE r.status IN ('ACTIVE','RESOLVING');
SELECT 'turns=' || count(*) FROM runtime.dialogue_turns;
SELECT 'jobs=' || count(*) FROM runtime.assessment_jobs;
SELECT 'settlements=' || count(*) FROM runtime.settlements;
SQL
}

pin_fingerprint() {
  local database="$1"
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U rqc -d "$database" -At <<'SQL' \
    | python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
SELECT json_build_array(p.run_id, p.slot, p.kind, p.revision)::text
FROM runtime.run_content_pins p
ORDER BY p.run_id, p.slot, p.kind, p.revision;
SQL
}

RQC_RESTORE_SOURCE_SNAPSHOT="$(snapshot rqc)"
RQC_RESTORE_TARGET_SNAPSHOT="$(snapshot rqc_restore)"
if [[ "$RQC_RESTORE_SOURCE_SNAPSHOT" != "$RQC_RESTORE_TARGET_SNAPSHOT" ]]; then
  echo "restored DB does not match source counters" >&2
  diff <(printf '%s\n' "$RQC_RESTORE_SOURCE_SNAPSHOT") <(printf '%s\n' "$RQC_RESTORE_TARGET_SNAPSHOT") || true
  exit 1
fi

RQC_RESTORE_EXPECTED_ALEMBIC_HEAD="$(
  "${RQC_RESTORE_COMPOSE[@]}" exec -T chat-api alembic heads | awk 'NF { print $1 }'
)"
RQC_RESTORE_TARGET_ALEMBIC_HEAD="$(
  sed -n 's/^alembic=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT"
)"
if [[ -z "$RQC_RESTORE_EXPECTED_ALEMBIC_HEAD" \
  || "$RQC_RESTORE_EXPECTED_ALEMBIC_HEAD" == *$'\n'* \
  || "$RQC_RESTORE_TARGET_ALEMBIC_HEAD" != "$RQC_RESTORE_EXPECTED_ALEMBIC_HEAD" ]]; then
  echo "restored DB is not at the image Alembic head" >&2
  exit 1
fi

RQC_RESTORE_TARGET_RELEASE="$(sed -n 's/^release=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT")"
if [[ -z "$RQC_RESTORE_TARGET_RELEASE" ]]; then
  echo "restored DB has no content release head" >&2
  exit 1
fi

RQC_RESTORE_OPEN_RUN_PINS="$(sed -n 's/^open_run_pins=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT")"
if [[ ! "$RQC_RESTORE_OPEN_RUN_PINS" =~ ^[1-9][0-9]*$ ]]; then
  echo "restored DB has no pins for the smoke test's open run" >&2
  exit 1
fi

RQC_RESTORE_UNRESOLVED_PINS="$(
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U rqc -d rqc_restore -At <<'SQL'
SELECT count(*)
FROM runtime.run_content_pins p
LEFT JOIN content.content_release_definitions d
  ON d.release_id = p.release_id
 AND d.kind = p.kind
 AND d.revision = p.revision
WHERE d.release_id IS NULL;
SQL
)"
if [[ "$RQC_RESTORE_UNRESOLVED_PINS" != "0" ]]; then
  echo "restored DB has unresolved content pins: $RQC_RESTORE_UNRESOLVED_PINS" >&2
  exit 1
fi

"${RQC_RESTORE_COMPOSE[@]}" exec -T \
  -e RQC_CONTENT_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@postgres:5432/rqc_restore \
  chat-api relationship-quest-content verify

RQC_RESTORE_SOURCE_PIN_FINGERPRINT="$(pin_fingerprint rqc)"
RQC_RESTORE_TARGET_PIN_FINGERPRINT="$(pin_fingerprint rqc_restore)"
if [[ "$RQC_RESTORE_SOURCE_PIN_FINGERPRINT" != "$RQC_RESTORE_TARGET_PIN_FINGERPRINT" ]]; then
  echo "restored DB run-pin fingerprint does not match source" >&2
  exit 1
fi

echo "chat DB restore smoke passed"
printf '%s\n' "$RQC_RESTORE_TARGET_SNAPSHOT"
printf 'source_pin_fingerprint=%s\n' "$RQC_RESTORE_SOURCE_PIN_FINGERPRINT"
printf 'restore_pin_fingerprint=%s\n' "$RQC_RESTORE_TARGET_PIN_FINGERPRINT"
