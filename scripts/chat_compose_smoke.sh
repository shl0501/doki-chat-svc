#!/usr/bin/env bash
set -Eeuo pipefail

command -v docker >/dev/null
command -v curl >/dev/null
command -v python3 >/dev/null
command -v uv >/dev/null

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
export RQC_DATABASE_URL="${RQC_DATABASE_URL:-postgresql+psycopg://rqc-runtime:rqc-runtime-local-only@postgres:5432/chat_svc}"
export RQC_MIGRATION_DATABASE_URL="${RQC_MIGRATION_DATABASE_URL:-postgresql+psycopg://rqc-migration:rqc-migration-local-only@postgres:5432/chat_svc}"
export RQC_CONTENT_DATABASE_URL="${RQC_CONTENT_DATABASE_URL:-postgresql+psycopg://rqc-content:rqc-content-local-only@postgres:5432/chat_svc}"
export RQC_ADMIN_DATABASE_URL="${RQC_ADMIN_DATABASE_URL:-postgresql+psycopg://rqc-admin:rqc-local-admin-only@postgres:5432/chat_svc}"
export RQC_ENV=development
export GENERATION_EXECUTION_MODE=inline

RQC_SMOKE_FILES=(-f compose.yaml -f compose.local.yaml)
RQC_SMOKE_COMPOSE=(
  docker compose --project-name "$RQC_SMOKE_PROJECT"
  --env-file compose.inline.env
  "${RQC_SMOKE_FILES[@]}"
)

cleanup() {
  "${RQC_SMOKE_COMPOSE[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

docker compose --env-file compose.inline.env -f compose.yaml config --quiet
"${RQC_SMOKE_COMPOSE[@]}" config --quiet

docker build \
  --build-arg "VCS_REF=$(git rev-parse --verify HEAD 2>/dev/null || echo unknown)" \
  -f docker/chat-svc.Dockerfile \
  -t "$RQC_CHAT_IMAGE" \
  .

"${RQC_SMOKE_COMPOSE[@]}" up -d chat_svc-api chat-worker

RQC_SMOKE_CONTENT_URL="postgresql+psycopg://rqc_content:dokilabs-local@127.0.0.1:${RQC_LOCAL_DB_PORT}/chat_svc"
RQC_CONTENT_DATABASE_URL="$RQC_SMOKE_CONTENT_URL" \
  uv run python -m scripts.db_ops.content_release publish
RQC_CONTENT_DATABASE_URL="$RQC_SMOKE_CONTENT_URL" \
  uv run python -m scripts.db_ops.content_release verify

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
RQC_SMOKE_CATALOG="$(curl --fail --silent "${RQC_SMOKE_HEADERS[@]}" "$RQC_SMOKE_BASE_URL/v1/characters?limit=20")"
RQC_SMOKE_CHARACTER="$(
  python3 -c 'import json,sys; print(json.load(sys.stdin)["items"][0]["characterUid"])' \
    <<<"$RQC_SMOKE_CATALOG"
)"
RQC_SMOKE_CHARACTER_DETAIL="$(
  curl --fail --silent "${RQC_SMOKE_HEADERS[@]}" \
    "$RQC_SMOKE_BASE_URL/v1/characters/$RQC_SMOKE_CHARACTER"
)"
RQC_SMOKE_CHAPTER="$(
  python3 -c 'import json,sys; print(json.load(sys.stdin)["chapters"][0]["chapterUid"])' \
    <<<"$RQC_SMOKE_CHARACTER_DETAIL"
)"

RQC_SMOKE_SESSION_URL="$RQC_SMOKE_BASE_URL/v1/me/characters/$RQC_SMOKE_CHARACTER/chapters/$RQC_SMOKE_CHAPTER/session"
RQC_SMOKE_SESSION_ONE="$(curl --fail --silent \
  "${RQC_SMOKE_HEADERS[@]}" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: compose-smoke-session-1' \
  --data '{"meetingContext":"CHANCE_ENCOUNTER"}' \
  "$RQC_SMOKE_SESSION_URL")"
RQC_SMOKE_RUN_ID="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["runId"])' <<<"$RQC_SMOKE_SESSION_ONE")"

# turn 0 — 활성 ch1 은 저작 첫 마디를 가진다. create 가 그것을 pin 하고, opening:stream 은
# 생성 시도 없이(accepted 없이) 준비된 output_ready 한 프레임을 돌려준다. provider 비용 0.
RQC_SMOKE_OPENING_STREAM="$(curl --fail --silent --show-error \
  --request POST \
  "${RQC_SMOKE_HEADERS[@]}" \
  -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' \
  --data '{"clientMessageId":"compose-smoke-opening-1"}' \
  "$RQC_SMOKE_BASE_URL/v1/runs/$RQC_SMOKE_RUN_ID/opening:stream")"
RQC_SMOKE_STREAM_PAYLOAD="$RQC_SMOKE_OPENING_STREAM" \
RQC_SMOKE_SESSION_PAYLOAD="$RQC_SMOKE_SESSION_ONE" \
RQC_SMOKE_EXPECTED_RUN_ID="$RQC_SMOKE_RUN_ID" \
python3 - <<'PY'
import json
import os

raw = os.environ["RQC_SMOKE_STREAM_PAYLOAD"].replace("\r\n", "\n")
frames = []
for block in raw.strip().split("\n\n"):
    fields = {}
    data = []
    for line in block.splitlines():
        if line.startswith(":") or not line:
            continue
        name, separator, value = line.partition(":")
        assert separator, f"malformed SSE line: {line!r}"
        value = value.lstrip()
        if name == "data":
            data.append(value)
        else:
            fields[name] = value
    if "event" in fields:
        frames.append((fields, json.loads("\n".join(data))))

assert [fields["event"] for fields, _ in frames] == ["output_ready"], (
    f"authored opening must be one ready frame without accepted: {frames}"
)
fields, ready = frames[0]
assert fields.get("id", "").isdigit()
assert ready["runId"] == os.environ["RQC_SMOKE_EXPECTED_RUN_ID"]
assert ready["turnNo"] == 0 and ready["attempt"] == 1
assert ready["source"] == "pinned"
assert ready["executionMode"] in {"inline", "worker"}
assert "audioRef" in ready
session = json.loads(os.environ["RQC_SMOKE_SESSION_PAYLOAD"])
opening = session["messages"][0]
assert opening["turnNo"] == 0 and opening["role"] == "character"
assert ready["segments"] and all(
    segment["text"] and segment["text"] in opening["text"] for segment in ready["segments"]
)
PY

RQC_SMOKE_MESSAGE_STREAM="$(curl --fail --silent --show-error \
  --request POST \
  "${RQC_SMOKE_HEADERS[@]}" \
  -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' \
  --data '{"userMessage":"compose smoke message","clientMessageId":"compose-smoke-message-1"}' \
  "$RQC_SMOKE_BASE_URL/v1/runs/$RQC_SMOKE_RUN_ID/messages:stream")"
RQC_SMOKE_STREAM_PAYLOAD="$RQC_SMOKE_MESSAGE_STREAM" \
RQC_SMOKE_EXPECTED_RUN_ID="$RQC_SMOKE_RUN_ID" \
python3 - <<'PY'
import json
import os

raw = os.environ["RQC_SMOKE_STREAM_PAYLOAD"].replace("\r\n", "\n")
frames = []
for block in raw.strip().split("\n\n"):
    fields = {}
    data = []
    for line in block.splitlines():
        if line.startswith(":") or not line:
            continue
        name, separator, value = line.partition(":")
        assert separator, f"malformed SSE line: {line!r}"
        value = value.lstrip()
        if name == "data":
            data.append(value)
        else:
            assert name not in fields, f"duplicate SSE field: {name}"
            fields[name] = value
    if "event" in fields:
        assert data, "SSE event is missing data"
        frames.append((fields, json.loads("\n".join(data))))

terminals = [(fields, data) for fields, data in frames if fields["event"] in {"output_ready", "failed"}]
assert len(terminals) == 1, "stream must contain exactly one terminal event"
fields, terminal = terminals[0]
assert fields["event"] == "output_ready", f"inline smoke failed: {terminal}"
assert fields.get("id", "").isdigit(), "terminal event must have a durable numeric SSE id"
assert terminal["generationJobId"].startswith("gen_")
assert terminal["runId"] == os.environ["RQC_SMOKE_EXPECTED_RUN_ID"]
assert terminal["turnNo"] == 1
assert terminal["attempt"] >= 1
assert terminal["segments"]
PY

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

RQC_SMOKE_HEAD="$("${RQC_SMOKE_COMPOSE[@]}" exec -T postgres psql -U dokilabs -d chat_svc -Atc 'SELECT version_num FROM alembic_version')"
RQC_SMOKE_EXPECTED_HEAD="$(docker run --rm "$RQC_CHAT_IMAGE" alembic heads | awk '{print $1}')"
test "$RQC_SMOKE_HEAD" = "$RQC_SMOKE_EXPECTED_HEAD"

echo "chat Compose smoke passed: run=$RQC_SMOKE_RUN_ID revision=$RQC_SMOKE_HEAD"
