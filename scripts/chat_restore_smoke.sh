#!/usr/bin/env bash
set -Eeuo pipefail

command -v docker >/dev/null
command -v curl >/dev/null
command -v python3 >/dev/null
command -v uv >/dev/null

free_local_port() {
  python3 - <<'PY'
import socket

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
}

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

export RQC_CHAT_IMAGE="relationship-quest-chat:restore-smoke-${$}"
export RQC_PLATFORM_CHAT_NETWORK="${RQC_RESTORE_PROJECT}-network"
export RQC_LOCAL_API_PORT="$(free_local_port)"
export RQC_LOCAL_DB_PORT="$(free_local_port)"
while [[ "$RQC_LOCAL_DB_PORT" == "$RQC_LOCAL_API_PORT" ]]; do
  export RQC_LOCAL_DB_PORT="$(free_local_port)"
done
export RQC_INTERNAL_AUTH_TOKEN="local-restore-token-${$}"
export RQC_CONTENT_ARTIFACT_HOST_PATH=/tmp
export RQC_DATABASE_URL="postgresql+psycopg://rqc_runtime:dokilabs-local@postgres:5432/chat_svc"
export RQC_MIGRATION_DATABASE_URL="postgresql+psycopg://dokilabs:dokilabs-local@postgres:5432/chat_svc"
export RQC_CONTENT_DATABASE_URL="postgresql+psycopg://rqc_content:dokilabs-local@postgres:5432/chat_svc"
export RQC_ADMIN_DATABASE_URL="postgresql+psycopg://rqc_admin:dokilabs-local@postgres:5432/chat_svc"
export RQC_ENV=development
export GENERATION_EXECUTION_MODE=inline
export GEMINI_API_KEY=local-not-used-by-restore-smoke

RQC_RESTORE_COMPOSE=(
  docker compose --project-name "$RQC_RESTORE_PROJECT"
  --env-file compose.inline.env
  -f compose.yaml -f compose.local.yaml
)
cleanup() {
  "${RQC_RESTORE_COMPOSE[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker image rm "$RQC_CHAT_IMAGE" >/dev/null 2>&1 || true
  if [[ -d "$RQC_RESTORE_TEMP" && "$RQC_RESTORE_TEMP" == "${TMPDIR:-/tmp}"/rqc-chat-restore.* ]]; then
    rm -rf -- "$RQC_RESTORE_TEMP"
  fi
}
trap cleanup EXIT INT TERM

docker build -f docker/chat-svc.Dockerfile -t "$RQC_CHAT_IMAGE" .
"${RQC_RESTORE_COMPOSE[@]}" up -d chat_svc-api

RQC_RESTORE_CONTENT_URL="postgresql+psycopg://rqc_content:dokilabs-local@127.0.0.1:${RQC_LOCAL_DB_PORT}/chat_svc"
RQC_CONTENT_DATABASE_URL="$RQC_RESTORE_CONTENT_URL" \
  uv run python -m scripts.db_ops.content_release publish
RQC_CONTENT_DATABASE_URL="$RQC_RESTORE_CONTENT_URL" \
  uv run python -m scripts.db_ops.content_release verify

RQC_RESTORE_BASE_URL="http://127.0.0.1:${RQC_LOCAL_API_PORT}"
for _ in $(seq 1 60); do
  if curl --fail --silent --max-time 3 "$RQC_RESTORE_BASE_URL/ready" >/dev/null; then
    break
  fi
  sleep 1
done
curl --fail --silent --max-time 3 "$RQC_RESTORE_BASE_URL/ready" >/dev/null

RQC_RESTORE_HEADERS=(
  -H "X-User-Id: restore-smoke-user"
  -H "X-RQC-Internal-Token: ${RQC_INTERNAL_AUTH_TOKEN}"
)
RQC_RESTORE_CATALOG="$(curl --fail --silent "${RQC_RESTORE_HEADERS[@]}" "$RQC_RESTORE_BASE_URL/v1/characters")"
RQC_RESTORE_CHARACTER="$(
  python3 -c 'import json,sys; print(json.load(sys.stdin)["items"][0]["characterUid"])' \
    <<<"$RQC_RESTORE_CATALOG"
)"
RQC_RESTORE_DETAIL="$(
  curl --fail --silent "${RQC_RESTORE_HEADERS[@]}" \
    "$RQC_RESTORE_BASE_URL/v1/characters/$RQC_RESTORE_CHARACTER"
)"
RQC_RESTORE_CHAPTER="$(
  python3 -c 'import json,sys; print(json.load(sys.stdin)["chapters"][0]["chapterUid"])' \
    <<<"$RQC_RESTORE_DETAIL"
)"
RQC_RESTORE_RUN_ID=""
for session_key in restore-smoke-session-1 restore-smoke-session-2; do
  RQC_RESTORE_SESSION="$(curl --fail --silent \
    "${RQC_RESTORE_HEADERS[@]}" \
    -H 'Content-Type: application/json' \
    -H "Idempotency-Key: $session_key" \
    --data '{}' \
    "$RQC_RESTORE_BASE_URL/v1/me/characters/$RQC_RESTORE_CHARACTER/chapters/$RQC_RESTORE_CHAPTER/session")"
  RQC_RESTORE_SESSION_RUN_ID="$(
    python3 -c 'import json,sys; print(json.load(sys.stdin)["runId"])' <<<"$RQC_RESTORE_SESSION"
  )"
  if [[ -n "$RQC_RESTORE_RUN_ID" && "$RQC_RESTORE_SESSION_RUN_ID" != "$RQC_RESTORE_RUN_ID" ]]; then
    echo "second session key did not resume the smoke test's run" >&2
    exit 1
  fi
  RQC_RESTORE_RUN_ID="$RQC_RESTORE_SESSION_RUN_ID"
done

RQC_RESTORE_BACKUP="$RQC_RESTORE_TEMP/chat.dump"
"${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
  pg_dump -U dokilabs -d chat_svc --format=custom --no-owner --no-privileges >"$RQC_RESTORE_BACKUP"
test -s "$RQC_RESTORE_BACKUP"

"${RQC_RESTORE_COMPOSE[@]}" exec -T postgres createdb -U dokilabs chat_svc_restore
"${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
  pg_restore -U dokilabs -d chat_svc_restore --exit-on-error --no-owner --no-privileges \
  <"$RQC_RESTORE_BACKUP"

snapshot() {
  local database="$1"
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U dokilabs -d "$database" -At <<'SQL'
SELECT 'alembic=' || version_num FROM alembic_version;
SELECT 'release=' || release_id FROM content.content_release_head WHERE singleton = 1;
SELECT 'runs=' || count(*) FROM runtime.chapter_runs;
SELECT 'session_aliases=' || count(*) FROM runtime.session_run_aliases;
SELECT 'open_run_snapshots=' || count(*)
FROM runtime.run_content_snapshots s
JOIN runtime.chapter_runs r ON r.id = s.run_id
WHERE r.status IN ('ACTIVE','RESOLVING');
SELECT 'open_runs_without_snapshot=' || count(*)
FROM runtime.chapter_runs r
LEFT JOIN runtime.run_content_snapshots s ON s.run_id = r.id
WHERE r.status IN ('ACTIVE','RESOLVING') AND s.run_id IS NULL;
SELECT 'turns=' || count(*) FROM runtime.dialogue_turns;
SELECT 'jobs=' || count(*) FROM runtime.assessment_jobs;
SELECT 'settlements=' || count(*) FROM runtime.settlements;
SQL
}

snapshot_fingerprint() {
  local database="$1"
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U dokilabs -d "$database" -At <<'SQL' \
    | python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
SELECT json_build_array(
  s.run_id,
  s.release_id,
  s.character_uid,
  s.chapter_uid,
  s.character_version_id,
  s.chapter_version_id,
  s.generation_profile_version_id
)::text
FROM runtime.run_content_snapshots s
ORDER BY s.run_id;
SQL
}

alias_fingerprint() {
  local database="$1"
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U dokilabs -d "$database" -At <<'SQL' \
    | python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
SELECT json_build_array(requested_run_id, run_id, created_at AT TIME ZONE 'UTC')::text
FROM runtime.session_run_aliases
ORDER BY requested_run_id;
SQL
}

RQC_RESTORE_SOURCE_SNAPSHOT="$(snapshot chat_svc)"
RQC_RESTORE_TARGET_SNAPSHOT="$(snapshot chat_svc_restore)"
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
  || "$RQC_RESTORE_EXPECTED_ALEMBIC_HEAD" != "0022_deferred_lifecycle_capacity" \
  || "$RQC_RESTORE_TARGET_ALEMBIC_HEAD" != "$RQC_RESTORE_EXPECTED_ALEMBIC_HEAD" ]]; then
  echo "restored DB is not at the image Alembic head" >&2
  exit 1
fi

RQC_RESTORE_TARGET_RELEASE="$(sed -n 's/^release=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT")"
if [[ -z "$RQC_RESTORE_TARGET_RELEASE" ]]; then
  echo "restored DB has no content release head" >&2
  exit 1
fi

RQC_RESTORE_OPEN_RUN_SNAPSHOTS="$(
  sed -n 's/^open_run_snapshots=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT"
)"
if [[ ! "$RQC_RESTORE_OPEN_RUN_SNAPSHOTS" =~ ^[1-9][0-9]*$ ]]; then
  echo "restored DB has no snapshot for the smoke test's open run" >&2
  exit 1
fi

RQC_RESTORE_OPEN_RUNS_WITHOUT_SNAPSHOT="$(
  sed -n 's/^open_runs_without_snapshot=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT"
)"
if [[ "$RQC_RESTORE_OPEN_RUNS_WITHOUT_SNAPSHOT" != "0" ]]; then
  echo "restored DB has an open run without a content snapshot: $RQC_RESTORE_OPEN_RUNS_WITHOUT_SNAPSHOT" >&2
  exit 1
fi

RQC_RESTORE_SESSION_ALIASES="$(sed -n 's/^session_aliases=//p' <<<"$RQC_RESTORE_TARGET_SNAPSHOT")"
if [[ ! "$RQC_RESTORE_SESSION_ALIASES" =~ ^[1-9][0-9]*$ ]]; then
  echo "restored DB has no durable session alias for the smoke test's resumed run" >&2
  exit 1
fi

RQC_RESTORE_UNRESOLVED_SNAPSHOTS="$(
  "${RQC_RESTORE_COMPOSE[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U dokilabs -d chat_svc_restore -At <<'SQL'
SELECT count(*)
FROM runtime.run_content_snapshots s
LEFT JOIN content.release_characters rc
  ON rc.release_id = s.release_id
 AND rc.character_uid = s.character_uid
 AND rc.character_version_id = s.character_version_id
LEFT JOIN content.release_chapters rch
  ON rch.release_id = s.release_id
 AND rch.character_uid = s.character_uid
 AND rch.chapter_uid = s.chapter_uid
 AND rch.chapter_version_id = s.chapter_version_id
 AND rch.generation_profile_version_id = s.generation_profile_version_id
WHERE rc.release_id IS NULL OR rch.release_id IS NULL;
SQL
)"
if [[ "$RQC_RESTORE_UNRESOLVED_SNAPSHOTS" != "0" ]]; then
  echo "restored DB has unresolved content snapshots: $RQC_RESTORE_UNRESOLVED_SNAPSHOTS" >&2
  exit 1
fi

RQC_CONTENT_DATABASE_URL="postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:${RQC_LOCAL_DB_PORT}/chat_svc_restore" \
  uv run python -m scripts.db_ops.content_release verify

RQC_RESTORE_SOURCE_SNAPSHOT_FINGERPRINT="$(snapshot_fingerprint chat_svc)"
RQC_RESTORE_TARGET_SNAPSHOT_FINGERPRINT="$(snapshot_fingerprint chat_svc_restore)"
if [[ "$RQC_RESTORE_SOURCE_SNAPSHOT_FINGERPRINT" != "$RQC_RESTORE_TARGET_SNAPSHOT_FINGERPRINT" ]]; then
  echo "restored DB run-snapshot fingerprint does not match source" >&2
  exit 1
fi

RQC_RESTORE_SOURCE_ALIAS_FINGERPRINT="$(alias_fingerprint chat_svc)"
RQC_RESTORE_TARGET_ALIAS_FINGERPRINT="$(alias_fingerprint chat_svc_restore)"
if [[ "$RQC_RESTORE_SOURCE_ALIAS_FINGERPRINT" != "$RQC_RESTORE_TARGET_ALIAS_FINGERPRINT" ]]; then
  echo "restored DB session-alias fingerprint does not match source" >&2
  exit 1
fi

echo "chat DB restore smoke passed"
printf '%s\n' "$RQC_RESTORE_TARGET_SNAPSHOT"
printf 'source_snapshot_fingerprint=%s\n' "$RQC_RESTORE_SOURCE_SNAPSHOT_FINGERPRINT"
printf 'restore_snapshot_fingerprint=%s\n' "$RQC_RESTORE_TARGET_SNAPSHOT_FINGERPRINT"
printf 'source_alias_fingerprint=%s\n' "$RQC_RESTORE_SOURCE_ALIAS_FINGERPRINT"
printf 'restore_alias_fingerprint=%s\n' "$RQC_RESTORE_TARGET_ALIAS_FINGERPRINT"
