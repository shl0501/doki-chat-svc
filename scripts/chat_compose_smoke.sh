#!/usr/bin/env bash
set -Eeuo pipefail

command -v docker >/dev/null
command -v curl >/dev/null
command -v python3 >/dev/null

RQC_SMOKE_PROJECT="rqc-chat-smoke-${$}"
case "$RQC_SMOKE_PROJECT" in
  rqc-chat-smoke-[0-9]*) ;;
  *) echo "unsafe Compose project name" >&2; exit 2 ;;
esac

export RQC_CHAT_IMAGE="${RQC_CHAT_IMAGE:-relationship-quest-chat:smoke}"
export RQC_PLATFORM_CHAT_NETWORK="${RQC_SMOKE_PROJECT}-network"
export RQC_LOCAL_API_PORT="${RQC_LOCAL_API_PORT:-18010}"
export RQC_LOCAL_DB_PORT="${RQC_LOCAL_DB_PORT:-55429}"
export RQC_INTERNAL_AUTH_TOKEN="${RQC_INTERNAL_AUTH_TOKEN:-local-chat-token}"
export RQC_CONTENT_ARTIFACT_HOST_PATH="${RQC_CONTENT_ARTIFACT_HOST_PATH:-/tmp}"
export RQC_DATABASE_URL="${RQC_DATABASE_URL:-postgresql+psycopg://rqc-runtime:rqc-runtime-local-only@postgres:5432/rqc}"
export RQC_MIGRATION_DATABASE_URL="${RQC_MIGRATION_DATABASE_URL:-postgresql+psycopg://rqc-migration:rqc-migration-local-only@postgres:5432/rqc}"
export RQC_CONTENT_DATABASE_URL="${RQC_CONTENT_DATABASE_URL:-postgresql+psycopg://rqc-content:rqc-content-local-only@postgres:5432/rqc}"
export RQC_ADMIN_DATABASE_URL="${RQC_ADMIN_DATABASE_URL:-postgresql+psycopg://rqc-admin:rqc-local-admin-only@postgres:5432/rqc}"
export RQC_ENV=development

RQC_SMOKE_FILES=(-f compose.yaml -f compose.local.yaml)
RQC_SMOKE_COMPOSE=(docker compose --project-name "$RQC_SMOKE_PROJECT" "${RQC_SMOKE_FILES[@]}")

cleanup() {
  "${RQC_SMOKE_COMPOSE[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

docker compose -f compose.yaml config --quiet
"${RQC_SMOKE_COMPOSE[@]}" config --quiet

docker build \
  --build-arg "VCS_REF=$(git rev-parse --verify HEAD 2>/dev/null || echo unknown)" \
  -f docker/chat-svc.Dockerfile \
  -t "$RQC_CHAT_IMAGE" \
  .

"${RQC_SMOKE_COMPOSE[@]}" up -d chat-api chat-worker chat-generation-worker chat-presentation-worker chat-terminal-delivery-worker

RQC_SMOKE_BASE_URL="http://127.0.0.1:${RQC_LOCAL_API_PORT}"
for _ in $(seq 1 60); do
  if curl --fail --silent --max-time 3 "$RQC_SMOKE_BASE_URL/ready" >/dev/null; then
    break
  fi
  sleep 1
done
curl --fail --silent --max-time 3 "$RQC_SMOKE_BASE_URL/live" >/dev/null
curl --fail --silent --max-time 3 "$RQC_SMOKE_BASE_URL/ready" >/dev/null

RQC_SMOKE_HEADERS=(
  -H "X-User-Id: compose-smoke-user"
  -H "X-RQC-Internal-Token: ${RQC_INTERNAL_AUTH_TOKEN}"
  -H "X-Request-Id: compose-smoke-request"
)
RQC_SMOKE_CATALOG="$(curl --fail --silent "${RQC_SMOKE_HEADERS[@]}" "$RQC_SMOKE_BASE_URL/v1/characters")"
read -r RQC_SMOKE_CHARACTER RQC_SMOKE_CHAPTER < <(
  python3 -c 'import json,sys; c=json.load(sys.stdin)[0]; print(c["characterId"], c["chapters"][0]["chapterId"])' <<<"$RQC_SMOKE_CATALOG"
)

RQC_SMOKE_SESSION_URL="$RQC_SMOKE_BASE_URL/v1/me/characters/$RQC_SMOKE_CHARACTER/chapters/$RQC_SMOKE_CHAPTER/session"
RQC_SMOKE_SESSION_ONE="$(curl --fail --silent \
  "${RQC_SMOKE_HEADERS[@]}" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: compose-smoke-session-1' \
  --data '{"meetingContext":"CHANCE_ENCOUNTER"}' \
  "$RQC_SMOKE_SESSION_URL")"
RQC_SMOKE_RUN_ID="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["runId"])' <<<"$RQC_SMOKE_SESSION_ONE")"

RQC_SMOKE_MESSAGE="$(curl --fail --silent \
  "${RQC_SMOKE_HEADERS[@]}" \
  -H 'Content-Type: application/json' \
  --data '{"userMessage":"compose smoke message","clientMessageId":"compose-smoke-message-1"}' \
  "$RQC_SMOKE_BASE_URL/v1/runs/$RQC_SMOKE_RUN_ID/messages")"
python3 -c 'import json,sys; payload=json.load(sys.stdin); assert payload["status"] == "GENERATING"; assert payload["generationJobId"].startswith("gen_")' \
  <<<"$RQC_SMOKE_MESSAGE"

RQC_SMOKE_EVENTS_URL="$RQC_SMOKE_BASE_URL/v1/runs/$RQC_SMOKE_RUN_ID/events"
RQC_SMOKE_EVENTS=""
for _ in $(seq 1 60); do
  RQC_SMOKE_EVENTS="$(curl --fail --silent --max-time 3 "${RQC_SMOKE_HEADERS[@]}" "$RQC_SMOKE_EVENTS_URL")"
  if grep -q '^event: output_ready$' <<<"$RQC_SMOKE_EVENTS"; then
    break
  fi
  sleep 1
done
grep -q '^event: output_ready$' <<<"$RQC_SMOKE_EVENTS"

"${RQC_SMOKE_COMPOSE[@]}" restart chat-api >/dev/null
for _ in $(seq 1 60); do
  if curl --fail --silent --max-time 3 "$RQC_SMOKE_BASE_URL/ready" >/dev/null; then
    break
  fi
  sleep 1
done

RQC_SMOKE_RESTORED="$(curl --fail --silent "${RQC_SMOKE_HEADERS[@]}" \
  "$RQC_SMOKE_BASE_URL/v1/runs/$RQC_SMOKE_RUN_ID")"
RQC_SMOKE_RECONNECTED_EVENTS="$(curl --fail --silent --max-time 3 "${RQC_SMOKE_HEADERS[@]}" "$RQC_SMOKE_EVENTS_URL")"
RQC_SMOKE_SESSION_REPLAY="$(curl --fail --silent \
  "${RQC_SMOKE_HEADERS[@]}" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: compose-smoke-session-1' \
  --data '{"meetingContext":"CHANCE_ENCOUNTER"}' \
  "$RQC_SMOKE_SESSION_URL")"

python3 -c 'import json,sys; payload=json.loads(sys.argv[2]); assert payload["runId"] == sys.argv[1]; assert isinstance(payload["messages"], list)' \
  "$RQC_SMOKE_RUN_ID" "$RQC_SMOKE_RESTORED"
grep -q '^event: output_ready$' <<<"$RQC_SMOKE_RECONNECTED_EVENTS"
python3 -c 'import json,sys; assert json.loads(sys.argv[2])["runId"] == sys.argv[1]' \
  "$RQC_SMOKE_RUN_ID" "$RQC_SMOKE_SESSION_REPLAY"

RQC_SMOKE_HEAD="$("${RQC_SMOKE_COMPOSE[@]}" exec -T postgres psql -U rqc -d rqc -Atc 'SELECT version_num FROM alembic_version')"
RQC_SMOKE_EXPECTED_HEAD="$(docker run --rm "$RQC_CHAT_IMAGE" alembic heads | awk '{print $1}')"
test "$RQC_SMOKE_HEAD" = "$RQC_SMOKE_EXPECTED_HEAD"
"${RQC_SMOKE_COMPOSE[@]}" run --rm chat-content-publish >/dev/null

echo "chat Compose smoke passed: run=$RQC_SMOKE_RUN_ID revision=$RQC_SMOKE_HEAD"
