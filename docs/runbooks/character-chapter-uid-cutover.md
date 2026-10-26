# 캐릭터·챕터 UID 콜드 전환 런북

> 이 런북은 2026-08-31 UID 콜드 전환의 절차 기록이다. 전환은 완료됐다
> (`docs/superpowers/specs/README.md`의 2026-08-31 항목). api-svc 단계의 Alembic revision
> (`039_voice_set` → `040_character_uid_runtime`)은 당시 값이고 api-svc head는 그 뒤로 전진했으므로
> 이 절차를 그대로 다시 실행하지 않는다.

이 런북은 chat-svc와 api-svc를 canonical `characterUid`·`chapterUid` 계약으로 함께 전환하는
유지보수 절차다. 기존 chat-svc 플레이스루, run, turn, 이벤트와 관계 상태는 이관하거나
복원하지 않는다. 회원, 미디어와 api-svc의 다른 제품 데이터는 삭제하지 않는다.

chat-svc 콘텐츠 저장은 api-svc 원장 UID → 불변 Aggregate version → release membership →
`runtime.run_content_snapshots` 흐름을 사용한다. 새 baseline은 `0001_initial_schema` 하나이며
runtime 배포 순서는 **migrate → serve**다. 콘텐츠는 backoffice review → promotion으로 전환한다. 기존 chat-svc DB는 upgrade 대상이 아니라 reset
대상이다. 네 model-config override는 publish 시 Generation Profile에 고정되며 runtime hot
override가 아니다.

실제 원격 서비스 중단, 데이터베이스 백업·migration, 콘텐츠 발행과 배포는 파괴적 운영
작업이다. 실행 직전에 대상 환경, 명령, 백업 위치와 배포 revision을 제시하고 별도 승인을
받는다. 아래 표의 결과와 증거가 채워지지 않으면 다음 단계로 진행하지 않는다.

## 불변 규칙

- 정체성은 UID뿐이다. character/chapter slug는 nullable·중복 가능한 표시 메타데이터이며
  정렬, 조회, 동기화, `chatReady`, 음성 선택 또는 롤백 판단에 사용하지 않는다.
- 실패 시 UID를 slug로 변환하거나 slug pointer, 구 API, 이중 읽기/쓰기 또는 호환 fallback으로
  재시도하지 않는다. 이 규칙은 롤백에도 예외가 없다.
- TTS의 `character_uid`는 추적 필드다. 실제 음성 선택은 run에 pin된 `voice_id`가 계속 소유한다.
- 교차 저장소 alignment 검사는 두 저장소가 함께 checkout된 release 작업공간에서만 실행한다.
  chat-svc 단독 CI와 `scripts/gate_serving.sh`에 api-svc 저장소 의존성을 추가하지 않는다.
- maintenance가 시작된 뒤 신규 session·대화와 콘텐츠 promotion은 전체 검증과 승인 전까지
  재개하지 않는다.

## 실행 기록

| 항목 | 기록 |
|---|---|
| 환경 / change ticket | |
| 운영 승인자 / 승인 시각 | |
| chat-svc image / Git SHA | |
| api-svc image / Git SHA | |
| Aggregate release ID | |
| 실제 smoke 회원 ID (`X-User-Id`) | |
| 시작 시각 / 종료 시각 | |
| 실행 담당자 / 검증 담당자 | |

## 0. release 작업공간 사전 gate

`RQC_RELEASE_WORKTREE`와 `BACKEND_UID_WORKTREE`는 각각 검토된 chat-svc와 api-svc release
worktree의 절대 경로여야 한다. branch 이름은 판정에 사용하지 않는다. coordinator가 승인한
두 full commit SHA를 `APPROVED_RQC_SHA`, `APPROVED_BACKEND_SHA`로 별도 주입하고, 두 worktree의
`git rev-parse HEAD`가 해당 값과 정확히 같고 worktree가 clean일 때만 alignment gate를 실행한다.
기본 checkout이나 운영 DB를 암묵적으로 읽지 않는다.

```bash
set -euo pipefail
: "${RQC_RELEASE_WORKTREE:?set the reviewed chat-svc release worktree path}"
: "${BACKEND_UID_WORKTREE:?set the reviewed api-svc UID worktree path}"
: "${APPROVED_RQC_SHA:?set the approved full chat-svc commit SHA}"
: "${APPROVED_BACKEND_SHA:?set the approved full api-svc commit SHA}"

test "$(git -C "$RQC_RELEASE_WORKTREE" rev-parse HEAD)" = "$APPROVED_RQC_SHA" || {
  printf >&2 'chat-svc worktree HEAD does not equal APPROVED_RQC_SHA\n'
  exit 1
}
test "$(git -C "$BACKEND_UID_WORKTREE" rev-parse HEAD)" = "$APPROVED_BACKEND_SHA" || {
  printf >&2 'api-svc worktree HEAD does not equal APPROVED_BACKEND_SHA\n'
  exit 1
}
test -z "$(git -C "$RQC_RELEASE_WORKTREE" status --porcelain=v1 --untracked-files=all)" || {
  printf >&2 'chat-svc release worktree is not clean\n'
  exit 1
}
test -z "$(git -C "$BACKEND_UID_WORKTREE" status --porcelain=v1 --untracked-files=all)" || {
  printf >&2 'api-svc release worktree is not clean\n'
  exit 1
}

cd "$RQC_RELEASE_WORKTREE"
uv run python scripts/verify_platform_uid_alignment.py \
  --pointer-manifest data/pointers/content-pointers-v1.json \
  --quest-dir data/quests \
  --platform-seed "$BACKEND_UID_WORKTREE/data/seed/content.json"
```

성공 조건은 exit 0, `aligned characters: 5`, `aligned chapters: 15`다. `ledger-only` 캐릭터는
허용하지만 `not chat-ready`이며 sync·smoke 대상에 넣지 않는다. 실패 코드는 다음처럼 판정한다.

| 코드 | 의미 / 조치 |
|---|---|
| `MISSING_CHARACTER_UID` | ACTIVE Quest 캐릭터가 api-svc 원장에 없다. release를 중단하고 원장을 수정한다. |
| `MISSING_CHAPTER_UID` | Quest chapter UID가 원장 슬롯에 없다. release를 중단한다. |
| `EXTRA_CHAPTER_UID` | chat-ready 대상 원장에 Quest에 없는 chapter UID가 있다. release를 중단한다. |
| `REORDERED_CHAPTER_UID` | 세 UID 집합은 같지만 원장 `number` 순서와 Quest 순서가 다르다. release를 중단한다. |
| `ACTIVE_QUEST_NOT_V4` | ACTIVE pointer가 Quest v4가 아니다. v4 release를 다시 준비한다. |
| `ACTIVE_QUEST_CHAPTER_COUNT` | ACTIVE Quest의 chapter가 정확히 3개가 아니다. release를 중단한다. |
| `SLUG_KEY_ACTIVE_POINTER` | ACTIVE Quest pointer key가 UUID가 아니다. slug pointer를 활성화하지 않는다. |

| 검증 | 기대 결과 | 실제 결과 / 증거 | 승인 |
|---|---|---|---|
| chat-svc commit | `git rev-parse HEAD == APPROVED_RQC_SHA`, clean | | |
| api-svc commit | `git rev-parse HEAD == APPROVED_BACKEND_SHA`, clean | | |
| UID alignment | 5 characters / 15 chapters / exit 0 | | |
| ledger-only 분류 | 허용, 전부 not chat-ready | | |

## 1. 쓰기와 promotion 중단

배포 플랫폼의 승인된 명령으로 다음 세 경로를 모두 pause한다.

```text
<pause new chat session creation>
<pause new messages/dialogue, including workers accepting new generation jobs>
<pause chat content draft promotion/publish>
```

기존 요청이 drain될 때까지 기다린 뒤 api-svc와 chat-svc에서 신규 session/run/message 수가 더
증가하지 않는지 확인한다. 부분 pause 상태에서는 migration을 시작하지 않는다.

| 검증 | 기대 결과 | 실제 결과 / 증거 | 승인 |
|---|---|---|---|
| 신규 session/run | 증가 없음 | | |
| 신규 message/generation job | 증가 없음, worker drain 완료 | | |
| 콘텐츠 promotion | 잠김 | | |

## 2. 두 데이터베이스 백업 지점 기록

chat-svc는 승인된 `RQC_DATABASE_URL`을 사용한다. api-svc Alembic은 별도 URL 환경변수 대신
backend settings의 `POSTGRES_HOST`, `POSTGRES_PORT`,
`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`를 읽는다. 승인된 secret 주입이 끝난
같은 shell에서 아래 preflight를 실행한다. xtrace를 끄고 password는 출력하지 않는다.
api-svc Alembic과 SQLAlchemy preflight는 backend `app.config.Settings().database_url_sync`를
사용하고, libpq 도구의 `PG*` 값은 같은 다섯 값에서만 만든다. 두 경로가 실제 접속한
database, role, server address, server port의 동일 tuple을 반환해야 한다. Unix socket 연결에서
`inet_server_addr()`와 `inet_server_port()`가 NULL이면 두 경로 모두 `unix-socket`으로 정규화한다.

```bash
set +x
set -euo pipefail

: "${BACKEND_UID_WORKTREE:?set the reviewed api-svc UID worktree path}"
: "${APPROVED_BACKUP_DIR:?set an approved backup directory}"
: "${RQC_DATABASE_URL:?inject the approved chat-svc database URL}"
for required in POSTGRES_HOST POSTGRES_PORT POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB; do
  test -n "${!required:-}" || {
    printf >&2 'required api-svc database setting is empty: %s\n' "$required"
    exit 1
  }
done
case "$POSTGRES_PORT" in
  *[!0-9]*|'') printf >&2 'POSTGRES_PORT must be numeric\n'; exit 1 ;;
esac

unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS PGTARGETSESSIONATTRS PGLOADBALANCEHOSTS
export PGHOST="$POSTGRES_HOST"
export PGPORT="$POSTGRES_PORT"
export PGUSER="$POSTGRES_USER"
export PGPASSWORD="$POSTGRES_PASSWORD"
export PGDATABASE="$POSTGRES_DB"
export PGCONNECT_TIMEOUT=10
trap 'unset PGPASSWORD' EXIT

export API_TARGET_SQL="SELECT current_database() || chr(9) || current_user || chr(9) ||
  COALESCE(inet_server_addr()::text, 'unix-socket') || chr(9) ||
  COALESCE(inet_server_port()::text, 'unix-socket')"
API_PSQL_TARGET=$(
  psql --no-psqlrc --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
    --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --tuples-only --no-align --set=ON_ERROR_STOP=1 --command "$API_TARGET_SQL"
)

cd "$BACKEND_UID_WORKTREE"
API_SQLALCHEMY_TARGET=$(
  uv run python - <<'PY'
import os

from sqlalchemy import create_engine, text

from app.config import Settings

engine = create_engine(Settings().database_url_sync)
try:
    with engine.connect() as connection:
        target = connection.execute(text(os.environ["API_TARGET_SQL"])).scalar_one()
finally:
    engine.dispose()
print(target)
PY
)

printf 'psql actual api-svc target:      %s\n' "$API_PSQL_TARGET"
printf 'SQLAlchemy actual api-svc target: %s\n' "$API_SQLALCHEMY_TARGET"
test "$API_SQLALCHEMY_TARGET" = "$API_PSQL_TARGET" || {
  printf >&2 'api-svc SQLAlchemy/libpq target mismatch; refusing backup/migration\n'
  exit 1
}
IFS=$'\t' read -r API_ACTUAL_DB API_ACTUAL_USER API_ACTUAL_ADDRESS API_ACTUAL_PORT \
  <<< "$API_PSQL_TARGET"
test "$API_ACTUAL_DB" = "$POSTGRES_DB"
test "$API_ACTUAL_USER" = "$POSTGRES_USER"
test -n "$API_ACTUAL_ADDRESS"
test -n "$API_ACTUAL_PORT"

test "$(uv run alembic current | awk '{print $1}')" = "039_voice_set"

mkdir -p "$APPROVED_BACKUP_DIR"
pg_dump --format=custom --no-owner \
  --file="$APPROVED_BACKUP_DIR/chat-before-uid-cutover.dump" \
  --dbname="$RQC_DATABASE_URL"
pg_dump --format=custom --no-owner \
  --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
  --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
  --file="$APPROVED_BACKUP_DIR/api-before-uid-cutover.dump"
sha256sum "$APPROVED_BACKUP_DIR/chat-before-uid-cutover.dump" \
  "$APPROVED_BACKUP_DIR/api-before-uid-cutover.dump"
```

`uv run alembic current`가 실패하거나 SQLAlchemy/libpq 실제 tuple이 다르거나 승인 대상의
database/user가 아니면 dump도 실행하지 않는다. 출력되는 target 두 줄에는 password가 없어야
한다. 두 dump의 저장소 object/version, checksum, 생성 시각과 당시 Alembic revision을 기록한다.
chat dump는 감사·사고 분석용 백업 지점이며 UID 롤백 때 옛 runtime을 복원하는 용도가 아니다.

| 백업 | object/version | checksum | Alembic revision | restore 검증 |
|---|---|---|---|---|
| chat-svc DB | | | reset 전 legacy revision 기록 | |
| api-svc DB | | | `039_voice_set` 예상 | |

## 3. chat-svc Aggregate baseline 적용과 UID 코드 배포

chat-svc 배포 artifact의 Alembic head가 `0029_generation_text_fingerprint`(baseline `0001_initial_schema`)인지 확인한다. 이 baseline은 legacy
DB에서 이어지는 upgrade path가 없다. 승인된 환경별 reset이 완료되어 Alembic version과 app
schema가 없는 빈 DB에서만 적용한다. 아래 preflight가 기존 schema를 발견하면 중단하며 reset을
대신 실행하지 않는다.

```bash
set +x
set -euo pipefail
: "${RQC_RELEASE_WORKTREE:?set the reviewed chat-svc release worktree path}"
: "${RQC_DATABASE_URL:?inject the approved chat-svc database URL}"
cd "$RQC_RELEASE_WORKTREE"
RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run alembic heads
test "$(RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run alembic heads | awk '{print $1}')" = \
  "0029_generation_text_fingerprint"
test "$(psql "$RQC_DATABASE_URL" -Atc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema IN ('content','runtime','admin')")" = "0"
RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run alembic upgrade head
RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run alembic current
test "$(RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run alembic current | awk '{print $1}')" = \
  "0029_generation_text_fingerprint"
```

그 뒤 검토된 UID chat-svc image를 배포한다. migration 또는 빈 runtime 검증 실패 시 traffic을
계속 막고 롤백 절차로 이동한다.

| 검증 | 기대 결과 | 실제 결과 / 증거 | 승인 |
|---|---|---|---|
| Alembic head/current | `0029_generation_text_fingerprint` (baseline `0001_initial_schema`) | | |
| runtime 모든 table | 0 rows | | |
| runtime identity columns | `character_uid uuid`, `chapter_uid uuid`; 구 identity columns 없음 | | |
| chat-svc image | 승인된 UID SHA | | |

## 4. Aggregate release 발행

검토된 Git authoring tree를 chat content control plane의 Draft → validate → submit → review →
expected-head publication 절차로 컴파일한다. publisher는 canonical UID projection, 불변
Character/Chapter/Generation Profile version, release membership과 singleton head를 한
transaction으로 만든다. 운영에서 동결된 Git CLI publish로 우회하지 않는다. publication
응답의 release ID와 expected head를 기록한다.

발행 뒤 Step 0 verifier를 같은 release checkout과 같은 검토 seed로 다시 실행한다. chat-svc
catalog에서 새 head의 다섯 release character membership과 각 character의 chapter UID 세 개가
검토된 Quest 순서대로 반환되는지 확인한다. catalog/session lookup은 release membership을
사용하며 Git authoring manifest를 runtime에 다시 읽지 않는다.

| 검증 | 기대 결과 | 실제 결과 / 증거 | 승인 |
|---|---|---|---|
| content validation/promotion | 승인된 release ID, expected-head 일치 | | |
| release membership | 5 characters / 15 chapters, 전부 canonical UID | | |
| alignment 재검사 | 5 characters / 15 chapters / exit 0 | | |
| slug 영향 | slug 누락·중복·변경과 무관, fallback 없음 | | |

## 5. api-svc 040 migration과 UID 코드 배포

Step 2와 같은 승인 shell 또는 새로 secret을 주입한 shell에서 다섯 `POSTGRES_*` 필수값,
`set -euo pipefail`, `set +x`, ambient libpq override 제거와 실제 연결 target 비교를 그대로
다시 실행한다. 아래 블록도 독립 실행 시 fail-closed가 되도록 필수값과 비교를 반복한다.
Alembic에는 별도 URL override를 주지 않는다. backend `alembic/env.py`는
`app.config.Settings().database_url_sync`를 사용하고, psql은 같은 다섯 값의 명시 인자를
사용한다. 두 경로 모두 DB가 반환한 database/user/server address/server port tuple을 비교한다.

```bash
set -euo pipefail
set +x
: "${BACKEND_UID_WORKTREE:?set the reviewed api-svc UID worktree path}"
for required in POSTGRES_HOST POSTGRES_PORT POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB; do
  test -n "${!required:-}" || {
    printf >&2 'required api-svc database setting is empty: %s\n' "$required"
    exit 1
  }
done
case "$POSTGRES_PORT" in
  *[!0-9]*|'') printf >&2 'POSTGRES_PORT must be numeric\n'; exit 1 ;;
esac
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS PGTARGETSESSIONATTRS \
  PGLOADBALANCEHOSTS
export PGHOST="$POSTGRES_HOST"
export PGPORT="$POSTGRES_PORT"
export PGUSER="$POSTGRES_USER"
export PGPASSWORD="$POSTGRES_PASSWORD"
export PGDATABASE="$POSTGRES_DB"
export PGCONNECT_TIMEOUT=10
trap 'unset PGPASSWORD' EXIT

export API_TARGET_SQL="SELECT current_database() || chr(9) || current_user || chr(9) ||
  COALESCE(inet_server_addr()::text, 'unix-socket') || chr(9) ||
  COALESCE(inet_server_port()::text, 'unix-socket')"
API_PSQL_TARGET=$(
  psql --no-psqlrc --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
    --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --tuples-only --no-align --set=ON_ERROR_STOP=1 --command "$API_TARGET_SQL"
)

cd "$BACKEND_UID_WORKTREE"
API_SQLALCHEMY_TARGET=$(
  uv run python - <<'PY'
import os

from sqlalchemy import create_engine, text

from app.config import Settings

engine = create_engine(Settings().database_url_sync)
try:
    with engine.connect() as connection:
        target = connection.execute(text(os.environ["API_TARGET_SQL"])).scalar_one()
finally:
    engine.dispose()
print(target)
PY
)

printf 'psql actual api-svc target:      %s\n' "$API_PSQL_TARGET"
printf 'SQLAlchemy actual api-svc target: %s\n' "$API_SQLALCHEMY_TARGET"
test "$API_SQLALCHEMY_TARGET" = "$API_PSQL_TARGET" || {
  printf >&2 'api-svc SQLAlchemy/libpq target mismatch; refusing migration\n'
  exit 1
}
IFS=$'\t' read -r API_ACTUAL_DB API_ACTUAL_USER API_ACTUAL_ADDRESS API_ACTUAL_PORT \
  <<< "$API_PSQL_TARGET"
test "$API_ACTUAL_DB" = "$POSTGRES_DB"
test "$API_ACTUAL_USER" = "$POSTGRES_USER"
test -n "$API_ACTUAL_ADDRESS"
test -n "$API_ACTUAL_PORT"

test "$(uv run alembic heads | awk '{print $1}')" = "040_character_uid_runtime"
test "$(uv run alembic current | awk '{print $1}')" = "039_voice_set"
uv run alembic upgrade 040_character_uid_runtime
test "$(uv run alembic current | awk '{print $1}')" = "040_character_uid_runtime"

API_SCHEMA_ACTUAL=$(
  psql --no-psqlrc --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
    --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --tuples-only --no-align --set=ON_ERROR_STOP=1 --command \
    "WITH legacy_columns AS (
       SELECT count(*) AS count
       FROM information_schema.columns
       WHERE table_schema = 'public'
         AND ((table_name = 'character' AND column_name = 'chat_character_id')
           OR (table_name = 'character_chapter' AND column_name = 'chat_chapter_id'))
     ), exact_columns AS (
       SELECT string_agg(
         table_name || '.' || column_name || ':' || udt_name || ':' || is_nullable,
         ',' ORDER BY table_name, column_name
       ) AS signature
       FROM information_schema.columns
       WHERE table_schema = 'public'
         AND ((table_name = 'character' AND column_name = 'character_uid')
           OR (table_name = 'character_chapter'
               AND column_name IN ('chapter_slug', 'chapter_uid')))
     ), chapter_slug_indexes AS (
       SELECT count(*) AS count
       FROM pg_indexes
       WHERE schemaname = 'public'
         AND tablename = 'character_chapter'
         AND indexdef ILIKE '%chapter_slug%'
     ), chapter_slug_constraints AS (
       SELECT count(*) AS count
       FROM pg_constraint AS constraint_row
       JOIN pg_class AS table_row ON table_row.oid = constraint_row.conrelid
       JOIN pg_namespace AS namespace_row ON namespace_row.oid = table_row.relnamespace
       WHERE namespace_row.nspname = 'public'
         AND table_row.relname = 'character_chapter'
         AND pg_get_constraintdef(constraint_row.oid) ILIKE '%chapter_slug%'
     )
     SELECT legacy_columns.count::text || chr(9) ||
            COALESCE(exact_columns.signature, '') || chr(9) ||
            chapter_slug_indexes.count::text || chr(9) ||
            chapter_slug_constraints.count::text
     FROM legacy_columns, exact_columns, chapter_slug_indexes,
          chapter_slug_constraints"
)
API_SCHEMA_EXPECTED=$'0\tcharacter.character_uid:uuid:NO,character_chapter.chapter_slug:text:YES,character_chapter.chapter_uid:uuid:NO\t0\t0'
printf 'actual api-svc UID schema:   %s\n' "$API_SCHEMA_ACTUAL"
printf 'expected api-svc UID schema: %s\n' "$API_SCHEMA_EXPECTED"
test "$API_SCHEMA_ACTUAL" = "$API_SCHEMA_EXPECTED" || {
  printf >&2 'api-svc UID schema mismatch; refusing image deploy and traffic\n'
  exit 1
}
```

마지막 비교는 구 identity column 수 `0`, 정확한 UID와 `chapter_slug` column/type/nullability
signature, `pg_indexes.indexdef`에 `chapter_slug`가 등장하는 모든 direct·expression index 수 `0`,
`pg_get_constraintdef`에 `chapter_slug`가 등장하는 모든 constraint 수 `0`인 네 필드를 한 번에
검사한다. 어느 필드든 다르면 블록이 nonzero로 종료되므로 api-svc UID image 배포와 traffic
재개로 진행하지 않는다. 회원·미디어 등 비대상 데이터 row count가 백업 전 기록과 같은지도
확인한다.

| 검증 | 기대 결과 | 실제 결과 / 증거 | 승인 |
|---|---|---|---|
| Alembic head/current | `040_character_uid_runtime` | | |
| 구 slug identity columns | 0 columns | | |
| exact columns | `character_uid uuid NOT NULL`, `chapter_uid uuid NOT NULL`, `chapter_slug text NULL` 정확히 일치 | | |
| `chapter_slug` index / constraint | direct·expression 포함 `0` / 모든 종류 `0` | | |
| UID ledger / 비대상 데이터 | 보존 | | |
| api-svc image | 승인된 UID SHA | | |

## 6. 활성 다섯 캐릭터 chapter sync와 chatReady

Admin 목록에서 실제 숫자 `character.id`와 `characterUid`를 대조한다. 각 대상에 관리자 인증을
사용해 sync를 실행한 뒤 목록을 다시 읽는다. 토큰은 출력·증거에 남기지 않는다.

```bash
set -euo pipefail
set +x
: "${ADMIN_TOKEN:?inject the admin bearer token}"
: "${API_BASE_URL:?set the approved api-svc base URL}"
: "${ACTIVE_CHARACTER_NUMERIC_IDS:?set the five active numeric character IDs}"

curl --fail-with-body -sS \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  "$API_BASE_URL/api/v1/admin/characters" > /tmp/uid-admin-characters.json

for character_id in $ACTIVE_CHARACTER_NUMERIC_IDS; do
  curl --fail-with-body -sS -X POST \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    "$API_BASE_URL/api/v1/admin/characters/$character_id/chapters/sync"
done

curl --fail-with-body -sS \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  "$API_BASE_URL/api/v1/admin/characters" > /tmp/uid-admin-characters-after-sync.json
```

각 sync 응답은 `synced == 3`이어야 한다. 각 원장 character UID와 ordered chapter UID 세 개가
chat-svc catalog와 정확히 같고 목록의 `chatReady == true`여야 한다. slug 값은 대조 조건에
넣지 않는다. 한 캐릭터라도 422 UID mismatch, 503 catalog unavailable 또는 transaction
rollback을 보이면 traffic을 열지 않는다.

| character UID | chapter UID 1 | chapter UID 2 | chapter UID 3 | synced | chatReady | 승인 |
|---|---|---|---|---:|---|---|
| | | | | | | |
| | | | | | | |
| | | | | | | |
| | | | | | | |
| | | | | | | |

## 7. 실제 X-User-Id 종단 smoke

synthetic 문자열 대신 앱 JWT에서 api-svc가 실제로 검증한 maintenance smoke 회원 ID를 사용한다.
그 숫자/문자열을 `SMOKE_USER_ID`로 기록하고 chat-svc 직접 호출에는 같은 값을 실제
`X-User-Id` 헤더로 보낸다. `X-User-Id`는 token이 아니므로 bearer token 자리에 넣지 않는다.

```bash
set -euo pipefail
set +x
for required in CHARACTER_UID CHAPTER_UID_1 SMOKE_USER_ID CHANGE_ID CHAT_BASE_URL \
  RQC_INTERNAL_TOKEN; do
  test -n "${!required:-}" || {
    printf >&2 'required smoke setting is empty: %s\n' "$required"
    exit 1
  }
done

curl --fail-with-body -sS \
  -H "X-User-Id: $SMOKE_USER_ID" \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_TOKEN" \
  "$CHAT_BASE_URL/v1/me/characters/$CHARACTER_UID/journey" > /tmp/journey-1.json
curl --fail-with-body -sS \
  -H "X-User-Id: $SMOKE_USER_ID" \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_TOKEN" \
  "$CHAT_BASE_URL/v1/me/characters/$CHARACTER_UID/journey" > /tmp/journey-2.json

curl --fail-with-body -sS -X POST \
  -H 'Content-Type: application/json' \
  -H "Idempotency-Key: uid-cutover-$CHANGE_ID-ch1" \
  -H "X-User-Id: $SMOKE_USER_ID" \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_TOKEN" \
  -d '{"meetingContext":"ARRANGED_INTRODUCTION","carryoverFromRunId":null,"voiceId":null}' \
  "$CHAT_BASE_URL/v1/me/characters/$CHARACTER_UID/chapters/$CHAPTER_UID_1/session" \
  > /tmp/session-ch1.json
RUN_ID=$(jq -er .runId /tmp/session-ch1.json)
: "${RUN_ID:?session response did not contain runId}"
export RUN_ID

curl --fail-with-body -sS -N -X POST \
  -H 'Content-Type: application/json' \
  -H "X-User-Id: $SMOKE_USER_ID" \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_TOKEN" \
  -d '{"clientMessageId":"uid-cutover-opening","ttsClientId":null}' \
  "$CHAT_BASE_URL/v1/runs/$RUN_ID/opening:stream" | tee /tmp/opening.sse

curl --fail-with-body -sS -N -X POST \
  -H 'Content-Type: application/json' \
  -H "X-User-Id: $SMOKE_USER_ID" \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_TOKEN" \
  -d '{"clientMessageId":"uid-cutover-message-1","userMessage":"안녕하세요.","ttsClientId":null}' \
  "$CHAT_BASE_URL/v1/runs/$RUN_ID/messages:stream" | tee /tmp/message.sse

curl --fail-with-body -sS -X POST \
  -H 'Content-Type: application/json' \
  -H "X-User-Id: $SMOKE_USER_ID" \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_TOKEN" \
  -d '{"clientActionId":"uid-cutover-finalize","ttsClientId":null}' \
  "$CHAT_BASE_URL/v1/runs/$RUN_ID/finalize" > /tmp/finalize.json
```

두 최초 journey 응답의 진행 상태가 같아야 한다. opening과 message SSE는 `failed` 없이 terminal
`output_ready`에 도달해야 한다. release 승인용 대화 시나리오로 1장을 PASS시킨 뒤 journey에서
chapter 2가 AVAILABLE인지 확인하고, 같은 방식으로 2장과 3장을 실행한다. 각 장의 실제 terminal
조건과 assessment barrier를 충족해야 하며 DB를 직접 수정해 PASS를 만들면 안 된다. 최종
finalize 뒤 `journeyStatus == COMPLETED`, 세 chapter status가 PASSED이고 최종 관계 완료/무료
대화 unlock이 보여야 한다. api-svc 공개 경로도 같은 실제 앱 JWT로 한 번 더 호출하여 위임
경계가 동일한 `X-User-Id`와 UID를 전달했는지 trace로 확인한다.

| 검증 | 기대 결과 | 실제 결과 / trace | 승인 |
|---|---|---|---|
| journey 재조회 | 동일 사용자·UID에 안정적인 동일 진행 상태 | | |
| 첫 chapter session | 요청 UID와 응답 UID 일치, runId 생성 | | |
| opening SSE | `output_ready`, `failed` 없음 | | |
| message SSE | `output_ready`, `failed` 없음 | | |
| chapter 1 finalize | PASS, chapter 2 AVAILABLE | | |
| chapter 2 finalize | PASS, chapter 3 AVAILABLE | | |
| chapter 3 finalize | PASS, journey/관계 COMPLETED | | |
| api-svc 앱 JWT 경계 | 실제 member → 같은 `X-User-Id`·UID 위임 | | |

## 8. TTS character_uid trace와 pin된 voice_id 확인

TTS가 구성된 동기화 캐릭터로 별도 session을 열고 `voiceId`를 명시한다. opening/message에 실제
`ttsClientId`를 넣어 voice-service 수락 trace를 확인한다. secret이나 원문 개인정보는 증거에
복사하지 않는다.

| 검증 | 기대 결과 | 실제 결과 / trace | 승인 |
|---|---|---|---|
| `character_uid` | run의 canonical character UID와 정확히 일치 | | |
| `voice_id` | session/run에 pin된 Voice UUID와 정확히 일치 | | |
| 음성 routing | `voice_id`로 선택; slug/`character_uid`로 선택하지 않음 | | |
| 연속 utterance | 같은 run에서 pin된 `voice_id` 유지 | | |
| voice-service 접수 | 성공 상태와 idempotency trace 확인 | | |

## 9. 트래픽 재개

Steps 0~8의 모든 승인 칸이 채워지고 alignment, sync, 실제 사용자 종단 smoke와 TTS 검증이 모두
통과한 뒤에만 순서대로 worker, message/dialogue, 신규 session, 콘텐츠 promotion을 재개한다.
재개 직후 4xx/5xx, UID mismatch, slug fallback 시도, session 생성률과 TTS 접수율을 감시한다.

```text
<resume generation/assessment workers>
<resume messages/dialogue>
<resume new chat sessions>
<unlock content promotion>
```

| 검증 | 기대 결과 | 실제 결과 / 증거 | 승인 |
|---|---|---|---|
| 전체 gate 승인 | 누락 없음 | | |
| traffic resume | 단계별 정상 | | |
| 초기 관측 창 | UID 오류·slug fallback 0 | | |

## 롤백

롤백 판단이 나면 traffic과 promotion을 계속 중단한다. chat runtime은 이미 의도적으로 비워졌으며
cutover 전 chat runtime dump를 복원하지 않는다. 사용자가 만든 옛 플레이스루, run, turn,
이벤트와 관계 상태를 UID runtime에 이식하지도 않는다.

선택지는 둘뿐이다.

1. **Forward fix(우선):** UID 계약을 유지한 채 수정한 code/image 또는 새 immutable Aggregate
   release를 발행하고 Steps 0, 4, 6, 7, 8을 반복한다.
2. **전체 old release 재구성:** chat runtime이 빈 상태임을 다시 확인하고, 승인된 이전
   chat/api code·schema·content release를 하나의 일관된 묶음으로 재배포한다. chat-svc Aggregate baseline
   downgrade도 runtime을 다시 truncate한다. api-svc 040 downgrade와 이전 code/content
   재배포 순서는 별도 승인된 rollback 명령서로 수행하고 api-svc 회원·미디어 데이터를
   보존한다.

어느 선택에서도 새 UID code에 slug 입력을 받는 shim, UID→slug 변환, slug pointer fallback,
dual read/write 또는 임시 호환 endpoint를 추가하지 않는다. 이전 release로 돌아갈 때도 혼합
모드를 만들지 않고 전체 이전 계약을 원자적으로 재구성한다. 발행된 immutable revision 본문을
제자리 수정하지 않으며 콘텐츠 변경은 새 version과 release membership/head를 발행하는
review/publication으로 수행한다.

롤백 뒤에도 alignment 또는 해당 old release의 동등한 정합성 gate, chapter sync, 실제
`X-User-Id` 종단 smoke와 TTS `voice_id` pin 검증이 끝날 때까지 traffic을 열지 않는다.

| 롤백 기록 | 내용 |
|---|---|
| 결정 시각 / 승인자 | |
| 원인 / 실패 단계 | |
| 선택: forward fix / 전체 old release | |
| 적용 code·schema·content revision | |
| chat runtime 0 rows 재확인 | |
| slug 호환 계층 없음 확인 | |
| 재검증 결과 / traffic 재개 승인 | |
