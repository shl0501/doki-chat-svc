# chat-svc Aggregate 스키마 운영 해설

현재 Alembic baseline은 `0001_initial_schema`이고 head는 `0030_projection_gap_backoff`다. 현재
baseline의 `0008_run_voice_id` DB에는 C2 migration을 additive in-place upgrade로 적용하며 기존
authoring/runtime 데이터를 보존한다. baseline 이전 legacy migration DB만 직접 전환 대상으로
취급해 승인된 환경별 절차로 reset한 뒤 빈 DB에 baseline을 적용한다. 이 문서의 시각 해설은
[`chat-svc-schema.html`](chat-svc-schema.html)이며, 둘이 다르면 이 Markdown이 정본이다.

`0030_projection_gap_backoff`는 `runtime.assessment_projection_jobs`에 `gap_streak integer not null
default 0`, `gap_since timestamptz`, `gap_alerted_at timestamptz`를 더한다. 앞 턴 평가가 비어 뒤 턴
결과를 반영하지 못한 연속 횟수, 그 gap이 처음 관측된 시각, 마지막 정체 경고 시각이다. gap이 풀리면
0·null로 돌아간다. 반영 백오프(`RQC_ASSESSMENT_PROJECTION_GAP_BACKOFF_ENABLED`)와
`GET /v1/runs/{id}`의 `assessment.blocked`가 읽는다. 상수 기본값 NOT NULL 추가라 PostgreSQL 11+에서
테이블 재작성이 없고, 옛 이미지는 이 컬럼을 읽지 않는다.

`0029_generation_text_fingerprint`는 `runtime.generation_jobs`에 nullable
`user_text_fingerprint varchar(64)`를 더한다. 값은 Platform API가 쓰는 사용자 메시지 지문
`sha256(" ".join(text.split()))`이고, 이 리비전 뒤에 만드는 일반 턴 job(접수·
`/internal/generations:fence`)에 쓴다. 값 모양은 쓰는 쪽 입력 검증이 맡고 DB 제약은 없다. 기존 행은
채우지 않으며 지문이 없으면 `user_text`로 같은 메시지인지 판정한다. 기본값 없는 nullable 컬럼 추가
하나라 테이블 재작성도 기존 행 스캔도 없다. 지문만으로 fence한 job은 `user_text`가 빈 문자열이므로,
그런 행이 남은 채 downgrade하면 옛 코드가 그 clientMessageId 재시도를 `IDEMPOTENCY_KEY_REUSED`로
거절한다.

`0028_authoring_project_locale`은 `admin.authoring_projects`에 `locale`(기본 `'ko'`, 0025·0027과 같은
문법 check)을 더하고, 플랫폼 캐릭터 ID·캐릭터 UID 고유성을 `(값, locale)` 고유성으로 바꾼다. 한
캐릭터가 언어 팩마다 저작 프로젝트를 하나씩 갖기 위해서다. 기존 행은 `ko`로 채워지고, 다른 테이블은
바뀌지 않는다. downgrade는 같은 캐릭터의 다른 언어 프로젝트가 없을 때만 성공한다.

`0010_generation_terminal_index`는 기존 행을 바꾸지 않고 terminal status(`output_ready`,
`failed`)용 `(job_id, event_id DESC)` partial index만 추가한다. payload cast는 없다. 일반
transactional `CREATE INDEX`라 적용 중 generation-event write를 잠시 막을 수 있으므로 큰
테이블은 maintenance window를 계획한다. application rollback은 additive index를 그대로 둔다.

`0012_assessment_recovery` adds durable retry epochs, original input fingerprints,
last failure categories, and the attributed `assessment_recovery_audit` ledger.
It preserves raw results and projection ordering. See [assessment recovery](assessment-recovery.md)
for bounded retry policy and the explicit operator command.

`0013_session_aliases`는 `runtime.session_run_aliases`에 기존 유한 run을 재개한 요청 키와 실제
run의 연결을 저장한다.
같은 키는 run 종료 후에도 원래 run을 반환한다. 기록되지 않은 과거 키를 추측해 채우지 않으며,
백업과 복원에는 `runtime.session_run_aliases`를 포함한다.

`0014_lifecycle_commands`는 `runtime.lifecycle_commands`에 API가 명시한 유한 run 종료 명령,
고정 cutoff, 실행/completion lease, compact result와 ACK 상태를 저장한다. run마다 canonical
명령은 하나이며 ACK되지 않은 행은 복구를 위해 유지한다. ACK되지 않은 명령이 하나라도 있으면
migration downgrade를 거부한다.

## 1. 권위와 흐름

api-svc가 캐릭터와 챕터 UID의 원장이다. chat-svc의 `content.characters`와
`content.chapters`는 Git 저작 콘텐츠를 원장 UID로 찾기 위한 local projection일 뿐 원장을
재정의하지 않는다.

```text
api-svc ledger
  → canonical character_uid / chapter_uid
  → chat-svc immutable Aggregate versions
  → content release membership
  → runtime.run_content_snapshots
  → API (inline generation) / assessment worker
```

현재 production role에는 generation-worker가 없다. generation job/event 저장 구조와 worker
코드·Compose service는 명시적 rollback compatibility를 위해 남아 있을 뿐 현재 배포 topology가
아니다.

runtime 배포 순서는 **migrate → serve**다. 콘텐츠 변경은 독립 backoffice의
revision → validation/evidence → review → promotion 경로다.

1. `alembic upgrade head`로 `0001_initial_schema` baseline부터 head
   `0030_projection_gap_backoff`까지 적용한다.
2. 기존 `content_release_head`와 nonempty membership을 확인한 뒤 API와 worker를 시작한다.
3. authoring change는 backoffice가 승인된 immutable revision에서 새 forward release를
   만들고 verify/reconcile한다. chat runtime deployment에는 writer credential/job이 없다.

Production API와 worker는 Git 파일로 fallback하지 않는다. `FileContentSource`, local registry와
resolver는 authoring/compiler/golden/unit-test 경계에만 남는다.

## 2. content 스키마

### UID projection

- `content.characters(character_uid PK)`
- `content.chapters(chapter_uid PK, character_uid FK)`

slug는 nullable 표시 메타데이터다. identity, owner 검증, 정렬, FK와 cache key는 UID를 쓴다.

### 불변 Aggregate versions

- `content.character_versions`: 표시 projection과 persona JSONB
- `content.chapter_versions`: 챕터 metadata와 실행 closure JSONB
- `content.generation_profile_versions`: prompt frame, 역할 계약과 model config JSONB

세 version table은 append-only다. backoffice publisher는 같은 version key와 같은 `payload_hash`를
재사용하고, 다른 hash는 전체 transaction을 거부한다. version row를 UPDATE/DELETE하는 runtime
경로는 없다.

네 `RQC_*_MODEL_CONFIG_VERSION` 기본값/override는 promotion 시 Generation Profile에 고정된다.
이는 runtime hot override가 아니다. 변경된 override는 재발행 후 새 run부터 적용되고 기존 run은
pin된 Generation Profile을 계속 쓴다. runtime 환경은 profile이 지목한 credential 값만 제공한다.

### release와 head

- `content.content_releases`: 불변 release 이력과 manifest hash
- `content.release_characters`: release×locale별 character version과 목록 정렬 projection
- `content.release_chapters`: release별 owner/chapter/generation profile membership
- `content.content_release_head`: singleton current release reference

membership 두 표는 모두 `locale` 축을 가진다(migration 0025·0026). persona·name·tagline이
character version payload에 실리므로, 캐릭터 membership에도 언어가 있어야 그 언어로 연 run이
그 언어의 persona를 pin한다. 그 언어의 chapter membership은 같은 언어의 character membership을
FK로 요구한다.

목록과 membership query는 release·정렬·소유자 축의 index로 답한다. 정확한 컬럼 구성은
스키마 정의(`adapters/storage/postgres/schema.py`)와 migration 이 정본이다 — 이 문서는 그것을
복사하지 않는다.

목록은 `idx_release_characters_page`로 summary만 읽고 persona/chapter payload를 읽지 않는다.
상세와 session lookup은 UID PK/unique membership index를 쓴다. cursor는 release ID를 포함하므로
페이지 도중 head가 바뀌어도 시작한 release를 유지한다.

## 3. runtime 스키마와 run snapshot

`runtime.run_content_snapshots`는 run마다 한 행이며, 그 run이 pin한 세 version ID(character,
chapter, generation profile)를 고정한다. membership FK 두 개가 그 셋이 **같은 release** 의
character/chapter membership에서 선택됐음을 강제한다. 새 run은 current head를 고르지만 이미
생성된 run은 저장된 release/snapshot만 재수화한다 — worker는 current head를 다시 읽지 않는다.

`chapter_runs`는 소유자(`user_id`, `character_uid`)를 직접 들고, 열린 run은 소유자×캐릭터당
하나다(`uq_chapter_runs_open`). 릴리스는 **조상에서 물려받는다** — carryover 사슬의 다음 run은
조상의 `content_release_id`로 열리고, 조상이 없는 첫 챕터와 통화는 현재 head로 연다. 예전에는
회차(`quest_playthroughs`)가 이 축을 들었지만 회차는 제품 상태라 api-svc 것이다(ADR-0017).

나머지 runtime 장부는 다음 테이블을 유지한다.

```text
chapter_runs, dialogue_turns, assessment_results, assessment_projection_jobs,
turn_assessments,
relationship_events, topic_events, objective_events, chapter_run_aggregate,
final_proposals, settlements, assessment_jobs, generation_jobs,
generation_events
```

### assessment raw result와 ordered projection

`runtime.assessment_results`는 `(run_id, turn_no, assessor_version)`별 검증된 raw 결과와
relationship rule set, 64자리 input fingerprint, immutable release/content version pin,
accepted claim version과 시각을 보존한다. 이 행을 저장하는 transaction은 inference job을 DONE으로
바꾸고 run의 `runtime.assessment_projection_jobs.requested_version`을 증가시킨다. 같은 accepted
claim의 동일 replay만 no-op이고, payload나 provenance가 다른 replay는 충돌이다.

`assessment_projection_jobs`는 run마다 한 행의 `requested_version`, `processed_version`,
`next_retry_at`을 가진 durable 작업 장부다. 독립 projector는 앞선 raw turn이 모두 있는 구간만
canonical `turn_assessments`와 relationship/topic/objective event 및 두 assessed cursor에
반영한다. raw gap이면 커서를 넘기지 않고 bounded retry 시각을 남긴다. callback 실패는 projection
transaction 전체를 rollback하고 dirty row의 다음 retry만 연기하므로, 이미 DONE인 inference를
다시 호출하지 않는다.

run이 `ABANDONED`면 raw result는 보존하지만 projection work는 상태·cursor 변경 없이 ack한다.
이미 abandoned인 inference job은 provider 호출 전에 permanent failure로 끝낸다.

lock 순서는 raw 저장이 inference job → projection job이고 aggregate는 잠그지 않는다. projection은
projection job → aggregate → public run cursor 순서이며 inference job을 잠그지 않는다. 따라서
projection 중 도착한 결과의 requested version 증가가 사라지지 않고, provider나 외부 I/O가
aggregate write transaction 안에서 실행되지 않는다.

은퇴한 presentation outbox(`presentation_jobs`, `turn_outputs`)와 terminal delivery outbox
(`terminal_delivery_jobs`)는 `0023_drop_legacy_presentation`이 지웠다. 이 표들은 inline
generation 전환 뒤 어떤 코드도 읽거나 쓰지 않았고, 한 릴리스 동안 스키마에만 남아 있었다.
downgrade는 표의 모양만 되살리며 행은 복원하지 않는다. 대화 본문은 Chat에 남으며 API가 유한
조회로 읽는다.

`chapter_run_aggregate`의 네 축 컬럼(`familiarity`·`trust`·`comfort`·`attraction`)은
`0024_drop_relationship_axes`이 지웠다. 그 값은 초기값에서 굳어 있었고 원장 digest의 재료가
아니므로 지워도 아카이브 계약의 정산 digest는 바이트 동일하게 남는다. downgrade는 컬럼 모양만
되살리며 값은 `RelationshipState`의 옛 기본값(10/10/10/5)으로 채운다.

## 4. 제거된 runtime 구조

**회차(`quest_playthroughs`)**. 회차는 제품 상태라 api-svc가 갖는다(ADR-0017). 엔진에 남는
계보 축은 run과 `carryover_from_run_id` 사슬뿐이다. 먼저 expand 단계가 `chapter_runs.playthrough_id`의 쓰기 의무(NOT NULL·FK·index)를 풀었고,
head `0006_drop_quest_playthroughs`가 컬럼과 표를 지웠다. 한 번에 지우면 마이그레이션
직후~태스크 교체 전 창에서 옛 태스크의 INSERT가 깨지기 때문에 두 단계로 나눴다.

새 baseline은 범용 content registry/pointer/release-document table이나 역할별 lookup table을
만들지 않는다. dual read/write, JSON fallback, 과거 run 변환과 archive migration도 없다.
Git 이력과 역사 설계 문서는 당시 결정을 보존하지만 현재 운영 판단에는 이 문서를 사용한다.

## 5. 백업·복원과 전환

restore smoke는 source와 restored DB가 모두 image head(`0030_projection_gap_backoff`, baseline `0001_initial_schema`)인지, Aggregate head가 있는지,
open run마다 snapshot이 있는지, snapshot membership FK가 모두 해소되는지를 비교한다. reset은 이
smoke의 실행 내용이 아니며, 실제 개발·스테이징 reset, 최초 Aggregate publish, 배포와 end-to-end
smoke는 대상 환경과 별도 승인이 필요한 후속 운영 작업이다.

## Concurrency migration lock budget

외부에 아직 적용하지 않은 신규0015–0020 migration은 트랜잭션별 lock_timeout500ms와 statement_timeout10초를 지정한다. 기존 writer가 DDL 잠금을 막으면 제한 시간 안에 전체 migration을 롤백하고 이전 revision을 유지한다.0019/0020의 실제 writer 경합과 재실행 성공을 PostgreSQL에서 검증했다.

인덱스는 일반 트랜잭션 안에서 생성한다. 이를 무중단 concurrent index 생성이라고 취급하지 않는다. 운영 데이터량에서10초 예산을 넘으면 단순히 제한을 없애지 말고 수락 작업을 drain한 migration 창이나 별도로 검증한 단계적 인덱스 배포를 준비해야 한다. 기존0001–0014 migration은 수정하지 않았다.

## 추천 세트의 저장 경계

`0026_reply_suggestions`는 run과 기준 turn의 추천 세트를 저장하는 additive migration이다.
동일 `(run_id, based_on_turn_no)`에 하나의 세트만 허용하며, attempt·claim token·lease로 늦게
도착한 실행의 쓰기를 막는다. 생성 중에는 DB lock을 보유하지 않는다. provider timeout과 검증
실패는 terminal unavailable로 보관한다. 만료된 실행만 같은 입력 digest와 pin으로 최대 한 번
회수하며, 재시도에서도 달라진 입력으로 추천을 만들지 않는다.

배포 시 migrate → serve 순서를 지키고, rollback은 기능 플래그를 먼저 끈다. 기존 run에는
추천 설정을 backfill하지 않는다. 새 콘텐츠는 immutable revision과 profile에 역할을 고정하고
기존 Backoffice review·promotion 절차로 발행한다. 로컬 Git fixture의 재발급은 운영 발행이 아니다.
