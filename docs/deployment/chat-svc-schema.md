# chat-svc 스키마 — 왜 이렇게 짰는가

현재 head는 Alembic `0019_uid_runtime_identity`이다. 코드 정본은
`src/relationship_quest_chat/adapters/storage/postgres/schema.py`(runtime)와
`content_schema.py`(content)다. 이 문서는 DDL 복사가 아니라 **왜 두 스키마로 나눴는지, 저작 JSON을 관계형으로
안 쪼갰는지, 테이블이 왜 있는지, 컬럼이 왜 그 모양인지**를 설명한다. 관계형
거절의 정본 절은 **§2**다.

DDL이 이 문서와 어긋나면 **코드 테이블 정의와 마이그레이션이 정본**이다.
시각 해설: [`chat-svc-schema.html`](chat-svc-schema.html). 어긋나면 **이 md가 HTML보다 앞선다**.

`0019_uid_runtime_identity`는 기존 runtime 계보를 의도적으로 비운 뒤 캐릭터·챕터 runtime
정체성을 각각 non-null UUID `character_uid`와 `chapter_uid`로 전환한다. slug는 nullable 표시
메타데이터일 뿐 runtime column, 조회 키 또는 index key가 아니다.

현재 SQLAlchemy runtime metadata의 UID identity signature는 다음과 같다.

```text
quest_playthroughs.character_uid UUID NOT NULL
chapter_runs.chapter_uid UUID NOT NULL
idx_quest_playthroughs_user_character (user_id, character_uid, status) NON-UNIQUE
uq_quest_playthroughs_active (user_id, character_uid) UNIQUE WHERE status = 'ACTIVE'
```

## 1. 한 줄

대화 상태와 저작 문서는 같은 Postgres 안에 살지만 **다른 스키마**다. runtime은 한 유저의
한 챕터가 어떻게 흘러가는지 기록한다. content는 발행된 불변 문서를 보관하고, 지금 무엇을
서빙할지만 pointer로 가리킨다. 이미 시작된 run은 pointer가 아니라 **생성 때 pin한
revision**을 계속 쓴다.

```text
git data/  --publish-->  content.* (정의 + pointer + release)
                              |
                              | 새 run 생성 시 pin
                              v
사용자 턴  -------------->  runtime.* (전사·장부·잡·정산)
```

## 2. 왜 JSON 문서인가 — 관계형으로 안 쪼갠 이유

이 저장소에서 가장 많이 되풀이한 스키마 질문이다. SQL이 익숙하면 페르소나 테이블,
챕터 슬롯 테이블, 루프 enum, 프로필 컬럼이 먼저 떠오른다. **채택하지 않았다.**
chat-svc가 다루는 저작물은 행의 속성 묶음이 아니라 **버전 붙은 문서**다.

### 2.1 유혹과 거절

관계형으로 가면 대략 이렇게 된다.

```text
personas(id, display_name, job, speech_style, ...)
chapters(id, slot, location, terminal_type, ...)
behavior_loop_catalog(enum) + persona_loops(persona_id, loop_id)
relationship_profiles(persona_id, chapter_id, familiarity_cap, enabled loops…)
```

폼 하나 고치면 UPDATE 한 줄이고, JOIN으로 “이 장에 켜진 루프”를 뽑을 수 있다.
익숙하다. 이 제품과는 맞물리지 않는다.

거절한 이유:

1. **의미의 단위가 칸이 아니라 개정본이다.** 페르소나 r4 → r5는 컬럼 몇 개가
   아니라 스키마 세대가 바뀐다. ByStage, 불변 규범, 루프 본문이 한 문서에서
   같이 움직인다. 칸을 고치면 “같은 사람, 필드만 수정”이 되고, 우리가 금지한
   **제자리 수정**이 된다. 이미 발행된 revision 본문을 바꾸면 publish가 전체
   중단한다. 내용을 바꾸려면 새 파일을 만든다.
2. **새 필드마다 마이그레이션이 난다.** 말투 한 층, 루프 인과 필드, 게이트
   문구를 저작할 때마다 DDL을 기다리면 콘텐츠 릴리스가 코드 배포와 한 몸이
   된다. 지금 규칙은 반대다. 새 kind는 registry 행 + parser이지 ALTER가 아니다.
3. **DB가 도메인 의미를 검증할 수 없다.** “이 루프가 이 장 상한과 모순인가”,
   “터미널 타입과 라우터 전략이 맞는가”는 parser·publish가 본다. 컬럼
   CHECK로 옮기면 규칙이 늘 때마다 스키마가 규칙을 복제한다. 정본이 두 곳이
   된다.
4. **프롬프트·Golden은 바이트를 본다.** 모델에 들어가는 문장, Langfuse
   hash, 평가 pin은 JSON 원문이다. 관계형으로 분해했다가 다시 조립하면 키
   순서·공백·필드 누락이 생기고 hash가 깨진다. 그래서 본문은 TEXT로 저장하고
   `content_hash`를 남긴다. JSONB로 바꿔도 같은 이유로 거절했다.
5. **진행 중 run은 현재본을 보면 안 된다.** 관계형 현재 행을 UPDATE하면 이미
   대화 중인 사람이 도중에 다른 페르소나를 만난다. 문서 revision을 pin하면
   publish는 카탈로그와 **이후 새 run**만 바꾼다.

한 줄: **칸을 고치는 CMS가 아니라, 문서를 발행하는 저장소다.**

### 2.2 kind 하나 = 불변 문서 한 행

서빙 정본은 이것이다.

```text
content_definitions(kind, revision, content, content_hash)
```

한 캐릭터 팩은 테이블이 아니라 **문서 묶음**이다.

| kind | 장수 | 문서가 답하는 질문 |
|---|---|---|
| `persona` | 1 | 이 사람은 누구인가. 루프 본문도 여기 |
| `relationship_profile` | 3 | 이 장에서 얼마나 열고 어떤 루프를 켜나 |
| `chapter_definition` | 3 | 7슬롯 계약(장면·터미널·게이트) |
| `chapter_asset` | 3 | 장면 사실 |
| `quest` | 1 | 위 묶음과 순서 |

친해지기 / 썸타기 / 고백하기는 **제품 슬롯 이름**이지 `chapters.slot`
컬럼이 아니다. 7슬롯(`ChapterContract`)은 `chapter_definition` JSON의 고정
키다. 전 캐릭이 같은 세 단계를 쓰는 것과, 그 단계를 SQL 테이블로 만드는
것은 다른 결정이다. 장소·활동·비트만 캐릭터 문서가 소유한다.

### 2.3 루프는 enum이 아니다 — 프로세스 안 JOIN

“루프를 관계형으로 두면 켜고 끄기 쉽지 않나”가 같은 논의의 구체 사례다.

런타임에 전역 `behavior_loop` enum은 없다. 루프는 페르소나 문서 안의
`id + 인과 문장`이다. 카탈로그에서 고르는 값이 아니다.

조립:

1. 페르소나에 그 인물 루프를 여러 개 **저작**한다.
2. 그 장 프로필이 **그 페르소나 안의 id만** 켠다 (`enabledLoopRefs`).

SQL JOIN이 아니라, 세션 시작 때 두 문서를 읽어 메모리에서 붙인다. writer
프롬프트에는 켠 루프 본문만 들어간다. 페르소나에 있어도 안 켠 루프는 모델이
모른다. 전역 enum으로 올리면 “수줍음” 같은 공유 칸이 생기고, 인물 고유
문장이 칸 값으로 줄어든다. 그게 싫어서 문서로 둔 것이다.

### 2.4 어드민이 생겨도 chat-svc는 칸을 미리 쪼개 두지 않는다

이후 콘텐츠 어드민이 생겨도 역할은 나뉜다.

- 어드민: 초안, 폼, 한 칸 수정 — **자기 저장소**
- `publish`: 초안을 **새 revision 문서**로 이 테이블에 씀
- chat-svc: 발행 문서만 읽는다. 초안을 소유하지 않는다

chat-svc 스키마에 슬롯 컬럼을 미리 파 두면, 어드민이 없더라도 서빙 층이
편집 모델을 떠안는다. 그 경계를 일부러 안 열었다. 승인된 설계도 “챕터
7슬롯·페르소나·프로필을 SQL로 분해하는 것 / 콘텐츠 어드민 서버”를 제외로
박아 두었다.

### 2.5 그럼 관계형은 어디에 쓰나

문서 의미를 안 쪼갠 것이지, 전부를 JSON에 넣은 것이 아니다.
**일어난 일**은 관계형이다.

| 관계형인 것 | 이유 |
|---|---|
| playthrough / run / 턴 번호 | 수명, CAS, 유니크, 소유 |
| 세 장부 이벤트 행 | 정산이 순서·개수를 다시 센다 |
| jobs + lease | 워커가 행을 집고 회수한다 |
| pointer / release / pin | “지금 서빙”과 “이 run이 본 것”을 FK로 고정 |

필터·잠금·개수가 필요한 것은 컬럼이다. 저작 의미·프롬프트 문장·세대가
바뀌는 스키마는 문서다. runtime `payload` JSONB는 그 중간이다. 엔진 레코드의
덜 찾는 필드를 마이그레이션 없이 싣되, 축·evidence처럼 찾는 것은 컬럼이다.

본문(`content_definitions.content`)을 JSONB로 올리지 않는 이유는 다시
2.1-4다. 바이트 hash가 계약이다.

## 3. 두 스키마로 나눈 이유

| 스키마 | 쓰는 역할 | 수명 | 바꾸면 |
|---|---|---|---|
| `content` | publish 잡 | revision은 불변, pointer만 이동 | 카탈로그와 **이후 새 run** |
| `runtime` | API·두 워커 | run이 사는 동안 + 재현 | 그 유저의 그 대화만 |

0001은 runtime을 `create_all`로 만든다. 0002부터 content는 **별도 SQLAlchemy MetaData**다.
그래서 `pg_clean`(런타임 TRUNCATE)이 발행 콘텐츠를 비우지 않는다. 반대로
`pg_content_clean`은 콘텐츠를 비운다 — 테스트가 실제 발행본을 지울 수 있으니
pg 스위트 뒤에는 반드시 재발행한다.

콘텐츠 본문을 페르소나·챕터 테이블로 쪼개지 않는 이유는 §2다. 여기서 나눈 것은
**저작 문서**와 **플레이 기록**이다. DB가 콘텐츠에 대해 아는 것은 `(kind, revision)`
존재, hash, pointer 대상뿐이다.

## 4. 설계가 반복하는 규칙

### 4.1 장부는 append-only, 상태 기계만 UPDATE

`dialogue_turns`, `turn_assessments`, 세 ledger, `final_proposals`, `settlements`,
`generation_events`는 고치지 않는다. “정정이 필요하면 새 행”이 아니라, 같은 키의
충돌은 거절한다. UPDATE는 상태 기계와 파생 스냅샷에만 허용한다.

- `chapter_runs` — 챕터 수명(`ACTIVE` → `RESOLVING` → `COMPLETED`)
- `chapter_run_aggregate` — projector가 순서대로 밀어 올린 현재 축
- `assessment_jobs` / `generation_jobs` — 워커 임대와 재시도
- `content_pointers` / `content_release_head` — 지금 서빙본

법적 삭제만 append-only의 예외로 남겨 두었다. 일반 정정 경로가 아니다.

### 4.2 쓰기 분할 — 두 커서가 서로의 컬럼을 안 쓴다

같은 run을 턴 경로와 평가 경로가 동시에 건드린다. 한 행의 한 버전 컬럼을 둘이 쓰면
대사를 커밋하는 동안 평가가 막히거나, 평가가 늦게 와서 턴이 거절된다.

| 경로 | 잠금 컬럼 | 하는 일 |
|---|---|---|
| 턴 / finalize | `chapter_runs.state_version` | 상태, `current_turn_no` |
| projector | `chapter_run_aggregate.assessed_through_turn` | 축·flag·blocker 반영 |

`chapter_runs.assessed_through_turn`은 읽기용 복사에 가깝다. 평가 반영의 CAS 권위는
aggregate 쪽이다. 스펙이 이렇게 나눈 이유는 워커와 대화 커밋이 서로를 막지 않게
하려는 것이다.

### 4.3 시계는 DB 시계

lease·backoff는 프로세스 여러 개가 같이 본다. 파이썬 `time.time()`을 섞으면 워커
상자 시계가 어긋날 때 임대를 훔치거나 영원히 못 회수한다. 그래서
`now() + make_interval(secs => :n)`만 쓴다. SQLAlchemy
`func.make_interval(secs=...)`는 그 SQL이 되지 않는다 — `secs`를 Function 생성자가
먹어서 TypeError가 난다. `_db_now_plus()`가 그 함정을 우회한다.

### 4.4 opaque id는 text, 캐릭터·챕터 정체성은 UUID

스펙 초안의 run/playthrough id는 uuid였다. 구현은 `run_<hex>` / `gen_<hex>`를 앱이
발급한다(편차 D0). 이 opaque id는 text로 유지하지만 캐릭터·챕터 정체성은
`character_uid uuid` / `chapter_uid uuid`다. opaque id 포맷 전환과 canonical UID 정체성을
혼동하지 않는다.

### 4.5 콘텐츠 본문은 TEXT, 장부 여분은 JSONB

자세한 이유는 §2다. 요지만: 본문은 바이트 hash 계약이라 TEXT다. 장부 `payload`는
엔진 필드가 늘 때마다 마이그레이션 나지 말라고 JSONB다. 자주 필터하는 것만 컬럼이다.

### 4.6 새 콘텐츠 kind는 DDL이 아니다

`content_kinds`에 행을 넣고 parser를 배포하면 된다. §2.1과 같다.

## 5. 누가 어디를 쓰는가

```text
API
  POST /session     → quest_playthroughs, chapter_runs, run_*_pins, opening_dialogue
  POST /messages    → generation_jobs (PENDING) + 202
                      (레거시 명시 제안이 종단 라우팅되면 그 동기 경로에서
                       final_proposals + settlements + 최종 대사 행)
  GET  /events      → generation_events replay
  POST /finalize    → settlements + chapter_runs 완료 상태
                      (정산 전용: final_proposals도 최종 대사 행도 쓰지 않는다.
                       assessment barrier는 aggregate 커서를 기다림)

generation-worker
  claim generation_jobs
  TEXT_COMMITTED    → dialogue_turns + assessment_jobs enqueue
  TTS/media         → turn_outputs + generation_events
  READY / FAILED

assessment-worker
  claim assessment_jobs
  turn_assessments 저장
  연속 턴만 chapter_run_aggregate에 project
```

Kafka를 두지 않는다. 턴 이벤트의 소비자는 chat-svc 자신이고, 챕터 완료는 초당
몇 건이다. 잡 전달은 `SKIP LOCKED` 폴링이다.

## 6. content — 발행 문서

### `content_kinds` / `content_pointer_kinds`

DB가 “이런 문서가 있다 / 이 kind는 현재본 pointer를 가질 수 있다”를 알게 하는
registry다. CHECK 문자열을 코드에 박지 않는다. pointer가 없는 kind(예: 어떤
보조 문서)는 정의만 쌓고 현재본을 옮기지 않을 수 있다.

### `content_definitions`

`(kind, revision)` 한 줄이 불변 본문이다. `content_hash`는 sha256 hex.
이미 발행된 revision의 본문을 고치면 publish가 **전체 중단**한다. 내용을 바꾸려면
새 revision이다. 이것이 “versioned asset 제자리 수정 금지”의 기계적 강제다.

`schema_version` 컬럼은 없다. 옛 문서 중 payload에 `schemaVersion`이 없는 것이
있고, 지원 여부는 parser 정본이다. DB 공통 테이블에  duplicating하지 않는다.

### `content_pointers`

지금 서빙하는 현재본. 키는 `(kind, key)`다. ACTIVE Quest의 `key`는 canonical
`character_uid`이며, slug key는 RETIRED 이력으로만 남을 수 있다. `ACTIVE`면 revision이 있고,
`RETIRED`면 revision이 NULL이다. 캐릭터를 목록에서 빼도 옛 정의 행은 남는다. slug 누락·중복·
변경은 pointer 해석이나 정렬에 영향을 주지 않는다.

pointer를 옮기는 것은 카탈로그와 **이후 새 run**만 바꾼다. 진행 중 run은 아래
pin을 본다.

### `content_releases` + `content_release_head` + snapshot 두 장

publish 한 번은 release 하나다. `manifest_hash`로 같은 git 투영을 멱등하게 재실행한다.
`content_release_definitions` / `content_release_pointers`는 그 순간의 전체 사진이다.
`content_release_head`는 행이 하나(`singleton = 1`) — “지금 head release가 무엇인가”.

`previous_release_id`는 체인이다. “그때 무엇을 서빙했는가”를 pointer 현재값만으로
추측하지 않는다.

### `content_pin_slots`

같은 kind가 한 run에서 여러 역할로 쓰인다. 모델 config가 dialogue / assessor /
final 세 장이다. pin의 키는 kind가 아니라 **slot**이다. 슬롯 목록을 테이블로 둔
이유는 코드 상수와 DB FK를 맞추기 위해서다.

## 7. runtime — 플레이와 대화

### `quest_playthroughs`

한 유저가 한 캐릭터 팩을 처음부터 끝까지 도는 **계보**다. 챕터 3장이 이 아래에
붙는다. `character_uid uuid NOT NULL`이 캐릭터 정체성이고 `(user_id, character_uid)`는
유니크가 아니다 — 재도전 계보를 허용한다. 일반 조회 index
`idx_quest_playthroughs_user_character`는 `(user_id, character_uid, status)`이고,
`status = ACTIVE`인 행만 유저×캐릭터당 하나인 부분 유니크 index
`uq_quest_playthroughs_active`는 `(user_id, character_uid)`를 사용한다. 구 text identity나
character slug identity column/index는 없다.

`content_release_id`가 계보에 붙는 이유: 챕터 2를 이을 때도 같은 release 사진
안에서 다음 챕터 정의를 찾는다. run id만으로는 “어느 발행본의 다음 장인가”가
안 남는다.

`completed_at`은 COMPLETED와 서로를 CHECK로 묶는다. 끝난 시각 없이 끝났다고
쓰지 못한다.

### `chapter_runs`

한 챕터 실행. 상태:

```text
ACTIVE → RESOLVING → COMPLETED
                 ↘ ABANDONED
```

`RESOLVING`은 입력을 얼린 뒤 평가 barrier와 정산을 하는 구간이다. 일반 턴과
정산을 같은 `ACTIVE`에서 섞지 않는다.

주요 컬럼:

| 컬럼 | 왜 |
|---|---|
| `chapter_uid` | `uuid NOT NULL` canonical 챕터 정체성. 구 text/slug identity column 없음 |
| `meeting_context` | 소개/우연. 의미는 챕터 1. 그 외 NULL |
| `current_turn_no` | 사용자 턴 커서. 오프닝은 턴이 아니라서 0에서 시작 |
| `opening_dialogue` | `turnNo: 0` 인사. 턴 테이블에 넣으면 used/limit/평가가 어긋난다. run pin |
| `state_version` | 턴 경로 CAS |
| `assessed_through_turn` | 평가가 어디까지 왔는지 읽기. CAS 권위는 aggregate |
| `carryover_from_run_id` | 이전 장 PASS 계보. 자기참조 FK |
| `content_release_id` | playthrough와 복합 FK. 다른 release의 계보에 챕터를 못 붙임 |

한 계보에 열린 run(`ACTIVE`/`RESOLVING`)은 하나다. 같은 챕터를 두 개 동시에
진행하지 않는다.

### `run_content_pins` / `run_generation_pins`

run이 태어날 때 해석한 revision을 고정한다. 이후 publish로 pointer가 옮겨도
이 run의 페르소나·챕터 정의·모델 config는 안 바뀐다.

content pin은 `(run_id, slot)` — “이 run의 이 역할은 이 `(kind, revision)`”.
generation pin은 역할별 prompt / response schema / (assessor만) validator
rule-set / model config **슬롯**이다. 모델 본문은 다시 content pin을 본다.
bundle에서 “지금 기본값”을 추정하지 않는다. 평가 재현이 그 추정을 못 믿는다.

assessor만 `validator_rule_set_version`이 있는 이유: 평가 산출의 허용 어휘가
대사 writer와 달리 규칙 집합에 묶여 있다. dialogue/final은 스키마+가드가
코드/문서에 있고 rule-set 컬럼이 비어 있다(CHECK).

### `dialogue_turns`

사용자 턴 하나의 정본 대사. PK `(run_id, turn_no)`. `route`는 `NORMAL` |
`FINAL`뿐이다. 일반 채팅과 종료 대사를 한 테이블에 두되 경로를 남긴다.

`client_message_id` 부분 유니크: 같은 턴 재시도는 새 행을 만들지 않는다.
NULL을 허용하는 이유: 오프닝/구 행/내부 경로. HTTP `POST /messages`는 필수다.

`beat_id` / `beat_variant` / `beat_candidate_id`는 챕터 2처럼 고정 beat가 있는
장만 채운다. beat 해석은 트리거 턴에 한 번 고정되고, 그 턴 행에 붙는다.
별도 beat 테이블을 만들지 않은 이유: beat는 턴의 속성이지 독립 수명이 없다.

`emotion`은 컬럼만 있고 지금은 항상 NULL이다. 3자 어휘 합의 전이다. 테이블을
나중에 만들지 않으려고 자리를 비워 둔 것이다.

### `turn_assessments`

평가 원본. PK에 `assessor_version`이 들어간다. 같은 턴을 다른 assessor로
다시 돌릴 수 있고, 같은 버전·다른 payload는 거절한다(`ConflictingAssessment`).
`payload`는 `turn-assessment-v1` 그대로다. 컬럼으로 impacts를 펼치지 않는다 —
엔진이 적용한 값과 assessor가 요청한 값은 다음 장부가 나눈다.

도착 순서가 뒤집혀도 이 테이블에는 저장만 한다. 6턴이 5턴보다 먼저 와도
행만 생긴다. 반영은 projector가 `assessed_through_turn + 1`이 있을 때만
한다.

### `relationship_events` / `topic_events` / `objective_events`

세 장부는 엔진이 **실제로 적용한** 사건이다. assessor candidate가 아니다.

관계 장부:

- 자주 보는 것(`kind`, `axis`, `delta`, `reason`, `evidence`)은 컬럼
- `delta`는 적용값. assessor 요청 magnitude는 payload
- `evidence`는 현재 사용자 발화의 정확한 부분문자열
- 빈 evidence 턴도 레코드가 있다. 그래서 `kind='TURN'` envelope(seq=0)이 있다
  (편차 D1). 없으면 contiguous 재구성이 안 된다

토픽 장부: 캐릭터 대사의 부분문자열이 evidence다. 뮤지컬/사진 취향 공개가 여기
있다. PASS 전제(`CHARACTER_PREFERENCE_DISCLOSED:…`)의 권위다.

목표 장부: 정산 때 `USER/PROPOSE` / `CHARACTER/ACCEPT_WITH_CONDITION` 같은
완료 사건. 턴 단위 PK가 아니라 run 안 `seq`다. 제안 없는 15턴 FAIL은 이
테이블이 비어 있을 수 있다.

### `chapter_run_aggregate`

현재 축의 읽기 스냅샷. GET /run이 ledger 전체를 접지 않게 한다.
`meaningful_count`는 관측용이다. 정산 readiness는 ledger에서 positive를 다시
센다. FAIL에서 둘 숫자가 갈라질 수 있다 — 그래서 정산 입력으로 쓰지 않는다.

`recent_turn_reasons`는 novelty decay 창이다. “최근 5턴을 ledger에서 다시 접자”로
두지 않는다. rules가 창 크기를 바꿔도 과거 run 재수화가 안전하다(편차 D4).

`assessed_through_turn`이 projector CAS다.

### `final_proposals` / `settlements`

종료는 일반 턴이 아니다. 제안 발화와 정산 결정을 분리한다.

- `final_proposals` — 무엇으로 닫았는가(사용자 최종 문장, 라우터 근거)
- `settlements` — 엔진이 무엇을 확정했는가(`PASS`/`FAIL`, act, digest, 규칙 버전)

턴 예산을 소진한 무제안 FAIL은 **settlements만 있고 final_proposals가 없다**. “닫힘”과
“사용자가 신청함”을 한 테이블에 넣으면 그 경로를 NULL 더미로 표현하게 된다.

정산 전용 `/finalize`로 닫힌 run도 같은 모양이다 — `settlements` 행과 완료 상태만
있고 `final_proposals` 행도 최종 대사 행도 없다. `final_proposals`를 쓰는 것은
`POST /messages`의 레거시 명시 제안 경로뿐이다. 두 모양이 저장 표현으로 구별되지
않는다는 점은 의도적으로 수용한 절충이다(설계 문서 §14).

결과는 두 값뿐이다. `0013_binary_chapter_outcome`이 체크 제약
`ck_settlements_outcome`을 `outcome IN ('PASS','FAIL')`로 좁히고, 옛
`runtime.settlements.hold_reason` 컬럼을 `runtime.settlements.failure_reason`으로
이름만 바꾼다. `failure_reason`은 nullable이며 PASS 정산에서는 비어 있다. 이
리비전은 값을 변환하지 않는다 — 옛 3값 행이 남아 있으면 부분 마이그레이션 대신
즉시 실패하므로 빈 `runtime.settlements`에서만 적용된다.

`axes_snapshot` + `decision_digest` + `rules_version` + `metrics_version` +
전체 `payload`(D3): 나중에 규칙이 바뀌어도 “그때 왜 그 판정이었는지”를 재현한다.
레거시 종단 경로의 final writer는 이 act를 다시 판단하지 않고 문장만 쓴다. 정산 전용
`/finalize`에는 그 writer 단계가 아예 없다.

### `assessment_jobs`

평가 outbox. 대사 커밋과 같은 트랜잭션에 INSERT한다. 워커가 죽으면
`lease_expires_at`으로 회수한다. `next_retry_at`은 backoff.
`FOR UPDATE SKIP LOCKED`는 **잡 행만** 잠근다. chapter_runs까지 잠그면
barrier drain 중에 빈 배치가 난다(편차 D7).

인라인 모드(`RQC_ASSESSMENT_MODE=inline`)는 이 테이블을 안 타고
`send_message` 안에서 평가한다. POC UI가 턴 응답 reaction에 의존해서 기본값이
인라인으로 남아 있다. 배포 enqueue가 스펙 경로다.

### `generation_jobs`

한 사용자 메시지당 생성 작업 하나. HTTP는 이걸 넣고 202를 준다. LLM을
요청 스레드에서 기다리지 않는다.

상태:

```text
PENDING → GENERATING_TEXT → TEXT_COMMITTED → PREPARING_TURN_OUTPUT → READY
                                                         ↘ FAILED
```

`TEXT_COMMITTED`가 있는 이유: 대사는 이미 전사에 들어갔고 평가는 큐에 있는데
TTS/media는 아직다. 다음 입력을 열어 주면 대사는 두 줄인데 음성은 한 줄인
상태가 된다. 활성 잡이 있는 동안 다른 메시지와 `/finalize`는 409다.

`(run_id, client_message_id)` 유니크 — 재시도는 같은 잡.
부분 유니크 `uq_generation_jobs_active_run` — run당 활성 잡 하나.

`committed_turn_no` / `committed_segments`는 텍스트를 커밋한 뒤 presentation이
실패해도, 재개 때 대사를 다시 쓰지 않게 한다.

`context_ref` / `preset_id`는 미디어 스텁이 쓸 장면 힌트다. 재생 URL이 아니다.

`tts_client_id`는 앱이 `POST /messages`에 실어 보낸 음성 채널 식별자다. 워커가
문장을 tts-svc로 보낼 때 그대로 넘긴다. null이면 그 턴은 TTS를 부르지 않는다.

### `turn_outputs`

한 턴의 최종 제시물: 문장 배열, 문장별 `audio_refs`(없으면 null = 텍스트
fallback), `video_ref` 또는 `preset_ref`. job당 하나, run+turn당 하나.
전사(`dialogue_turns`)와 제시를 나눈 이유: 평가는 확정 대사를 보고, 앱은
세그먼트·오디오 정렬을 본다. 한쪽을 고친다고 다른쪽 digest가 깨지면 안 된다.

### `generation_events`

SSE 재생 로그. `event_id`는 identity로 단조 증가. `Last-Event-ID`는 이 값이다.
정본은 이 테이블이다. Redis를 두더라도 wake-up만이고 정본이 아니다.

이벤트 타입: `accepted` → `sentence*` → `audio*` → `video` → `output_ready` |
`failed`. `sentence`는 TEXT_COMMITTED 이후에만 나간다. 실패한 generate 재시도는
문장 이벤트를 남기지 않는다.

## 8. 스펙과의 의도적 편차

구현이 초안 DDL과 다른 곳은 실수가 아니라 재수화 때문에 연 구멍이다.
표의 정본은 `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`.

| # | 무엇 | 왜 |
|---|---|---|
| D0 | id = text | 앱 발급 포맷을 유지 |
| D1 | relationship `TURN` envelope | evidence 0건 턴도 레코드 |
| D2 | topic `payload` | 컬럼만으로는 TopicEvent 재구성 불가 |
| D3 | settlement `payload` | metrics·reason·next chapter가 초안 컬럼에 없음 |
| D4 | `recent_turn_reasons` 저장 | decay 창을 파생에 걸지 않음 |
| D5 | beat id/candidate 컬럼 | BeatResolution 재구성 |
| D6 | objective payload + `actor/act:activity` | 완료 사건 재구성 |
| D7 | claim은 잡 행만 잠금 | run 행 잠그면 barrier가 굶주림 |

## 9. 일부러 없는 것

- 페르소나/챕터/루프의 관계형 분해. **§2.**
- `turn_media` 테이블. TTS/media는 지금 워커 스텁 + opaque ref.
- 사용자 프로필·OAuth 세션. `X-User-Id`는 게이트웨이가 넣는다.
- 안전 필터 테이블. PRD 범위 밖.
- 어드민 CMS 테이블. chat-svc는 발행 문서만 서빙한다. **§2.4.**

## 10. 더 읽을 것

| 알고 싶은 것 | 정본 |
|---|---|
| runtime DDL 초안과 워커 트랜잭션 | `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md` §5·§6 |
| D0–D7과 영속 구현 | `docs/superpowers/plans/2026-08-12-chat-db-persistence.md` |
| content 문서 저장소 | `docs/superpowers/specs/2026-08-13-content-schema-v2-design.md` §11 거절 대안 |
| 팩·슬롯·어드민 경계 | `docs/superpowers/specs/2026-08-15-character-pack-catalog-design.md` §4 |
| 루프가 enum이 아닌 이유 | `docs/character-authoring/r5-templates/README.md` Behavior loop |
| 비동기 턴 출력 상태기계 | `docs/superpowers/specs/2026-08-14-chat-svc-async-turn-output-design.md` |
| 공개 HTTP | `docs/deployment/chat-svc-internal-api.md` |
