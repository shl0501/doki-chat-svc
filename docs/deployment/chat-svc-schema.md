# chat-svc Aggregate 스키마 운영 해설

현재 Alembic baseline은 `0001_initial_schema`이고 head는 `0004_authoring_workspace`다. 이 baseline은 첫 운영 배포 전 직접 전환을
위한 최종 스키마이며, 과거 DB를 in-place upgrade하지 않는다. 기존 chat-svc DB는 승인된
환경별 절차로 reset한 뒤 빈 DB에 baseline을 적용해야 한다. 이 문서의 시각 해설은
[`chat-svc-schema.html`](chat-svc-schema.html)이며, 둘이 다르면 이 Markdown이 정본이다.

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
  → API (inline generation) / assessment worker / turn-result-delivery worker
```

현재 production role에는 generation-worker가 없다. generation job/event 저장 구조와 worker
코드·Compose service는 명시적 rollback compatibility를 위해 남아 있을 뿐 현재 배포 topology가
아니다.

runtime 배포 순서는 **migrate → serve**다. 콘텐츠 변경은 독립 backoffice의
revision → validation/evidence → review → promotion 경로다.

1. `alembic upgrade head`로 `0001_initial_schema` baseline부터 head
   `0004_authoring_workspace`까지 적용한다.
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
- `content.release_characters`: release별 character version과 목록 정렬 projection
- `content.release_chapters`: release별 owner/chapter/generation profile membership
- `content.content_release_head`: singleton current release reference

목록과 membership query가 사용하는 index signature는 다음과 같다.

```text
idx_release_characters_page (release_id, display_order, character_uid) NON-UNIQUE
idx_release_chapters_character (release_id, character_uid, number, chapter_uid) NON-UNIQUE
```

목록은 `idx_release_characters_page`로 summary만 읽고 persona/chapter payload를 읽지 않는다.
상세와 session lookup은 UID PK/unique membership index를 쓴다. cursor는 release ID를 포함하므로
페이지 도중 head가 바뀌어도 시작한 release를 유지한다.

## 3. runtime 스키마와 run snapshot

`runtime.run_content_snapshots`는 run마다 한 행이며 다음 FK projection을 고정한다.

```text
run_content_snapshots.character_version_id BIGINT NOT NULL
run_content_snapshots.chapter_version_id BIGINT NOT NULL
run_content_snapshots.generation_profile_version_id BIGINT NOT NULL
```

`fk_run_content_snapshots_character_membership`과
`fk_run_content_snapshots_chapter_membership`은 세 version ID가 동일 release, character와 chapter
membership에서 선택됐음을 강제한다. 새 playthrough는 current head를 선택하지만 기존 ACTIVE
playthrough와 이미 생성된 run은 저장된 release/snapshot만 재수화한다. worker는 current head를
다시 읽지 않는다.

`chapter_runs`는 `fk_chapter_runs_playthrough`(단일 `playthrough_id` → `quest_playthroughs.id`,
`ON DELETE RESTRICT`)로 소속만 강제한다. run과 playthrough의 `content_release_id`가 같아야
한다는 것은 **스키마 불변식이 아니라 애플리케이션 규칙**이다 — gate 없는 FREE_CHAT run은
옛 release로 완주한 playthrough 위에서 현재 release로 열려야 하고, 게이트 챕터의 release
일치는 저장소 adapter(`_ensure_playthrough`)가 지킨다. baseline `0001_initial_schema`는 이 자리에
복합 FK `fk_chapter_runs_playthrough_release`를 만들고, head `0002_free_chat`이 그것을 위 단일 FK로
바꾼다.

나머지 runtime 장부는 다음 테이블을 유지한다.

```text
quest_playthroughs, chapter_runs, dialogue_turns, turn_assessments,
relationship_events, topic_events, objective_events, chapter_run_aggregate,
final_proposals, settlements, assessment_jobs, generation_jobs,
presentation_jobs, turn_outputs, generation_events, terminal_delivery_jobs
```

`presentation_jobs`와 `turn_outputs`는 이번 릴리스 코드가 더 이상 읽고 쓰지 않는다. 테이블은
스키마에 남겨 한 릴리스를 유지한 뒤, 다음 릴리스에서 별도 migration으로 drop한다.

UID와 playthrough index signature는 다음과 같다.

```text
quest_playthroughs.character_uid UUID NOT NULL
chapter_runs.chapter_uid UUID NOT NULL
idx_quest_playthroughs_user_character (user_id, character_uid, status) NON-UNIQUE
uq_quest_playthroughs_active (user_id, character_uid) UNIQUE WHERE status = 'ACTIVE'
```

## 4. 제거된 runtime 구조

새 baseline은 범용 content registry/pointer/release-document table이나 역할별 lookup table을
만들지 않는다. dual read/write, JSON fallback, 과거 run 변환과 archive migration도 없다.
Git 이력과 역사 설계 문서는 당시 결정을 보존하지만 현재 운영 판단에는 이 문서를 사용한다.

## 5. 백업·복원과 전환

restore smoke는 source와 restored DB가 모두 image head(`0004_authoring_workspace`, baseline `0001_initial_schema`)인지, Aggregate head가 있는지,
open run마다 snapshot이 있는지, snapshot membership FK가 모두 해소되는지를 비교한다. reset은 이
smoke의 실행 내용이 아니며, 실제 개발·스테이징 reset, 최초 Aggregate publish, 배포와 end-to-end
smoke는 대상 환경과 별도 승인이 필요한 후속 운영 작업이다.
