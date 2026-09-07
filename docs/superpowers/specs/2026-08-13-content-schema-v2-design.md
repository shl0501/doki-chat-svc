# 콘텐츠 저장소·런 pin 스키마 v2 설계

- 대체됨(2026-09-07 인덱스 감사): → `2026-09-01-aggregate-content-storage-cutover-design.md` — 범용 kind 저장·pointer·release·pin 표 전부 제거, 3 Aggregate로 교체(09-01은 이 문서를 지목하지 않았다). 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-13
- 상태: Proposed v1
- 대상: PostgreSQL 콘텐츠 저장소, git 저작 트리, `chapter_runs` 콘텐츠 재수화
- 선행 설계:
  - `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`
  - `docs/superpowers/plans/2026-08-13-content-runtime-definitions-db-v2.md`

## 1. 결론

콘텐츠 본문은 지금처럼 범용 `content_definitions(kind, revision, content)`에 저장한다. 콘텐츠
kind마다 테이블을 새로 만드는 방식은 채택하지 않는다. 대신 현재 구조에 빠진 다음 경계를
명시적으로 추가한다.

1. 콘텐츠 kind와 pointer 가능 kind를 DB registry로 관리한다.
2. git의 **불변 definition 파일**과 **가변 current pointer manifest**를 분리한다.
3. publish 한 번을 `content_releases`로 기록하고 그 release의 definition/pointer snapshot을 남긴다.
4. run의 JSONB pin을 `run_content_pins`로 정규화하고 `(kind, revision)` FK를 건다.
5. prompt/schema/model 실행 pin은 `run_generation_pins`로 정규화한다.
6. v2 run은 필수 pin 하나라도 없으면 실패한다. 레거시 코드 fallback은 pin contract v1에만 허용한다.

이 설계에서 새 콘텐츠 kind를 추가하는 것은 **DDL 변경이 아니라 registry row + parser 배포**다.
DB 구조는 확장 가능하게 유지하면서도, DB가 알 수 있는 무결성은 FK로 강제한다.

## 2. 목표와 비목표

### 2.1 목표

- 이미 발행된 revision을 영구 보존한다.
- 현재 서빙 pointer와 과거 definition 이력을 분리한다.
- 어느 release가 어떤 definition과 pointer 집합을 배포했는지 재구성한다.
- ACTIVE/RESOLVING run이 pointer 변경이나 코드 fallback의 영향을 받지 않게 한다.
- run이 참조하는 모든 definition의 존재를 PostgreSQL FK로 보장한다.
- scene/terminal/prerequisite activity처럼 같은 kind의 여러 역할을 구분한다.
- 잘못된 router/schema/rule-set 조합을 publish 시점에 거부한다.
- 기존 v1 run과 JSONB pin을 무중단으로 이관한다.

### 2.2 비목표

- 콘텐츠 JSON을 관계형 컬럼으로 전부 분해하지 않는다.
- DB 안에서 JSON 문서의 도메인 의미 전체를 검증하지 않는다.
- prompt 본문을 SQL로 조합하지 않는다.
- 임의 regex, Python 코드, 템플릿 코드를 콘텐츠에 저장하지 않는다.
- 이번 설계만으로 어드민 UI나 승인 워크플로를 만들지 않는다.

## 3. 소유권과 불변식

| 대상 | 정본 | 변경 방식 |
|---|---|---|
| versioned 콘텐츠 본문 | git definition 파일 | 새 revision 파일 추가 |
| 현재 서빙 revision | git pointer manifest | publish로 DB projection 갱신 |
| release 이력 | DB `content_releases` | publish 트랜잭션에서 append |
| 진행 중 run의 콘텐츠 | DB `run_content_pins` | run 생성 시 한 번 INSERT |
| prompt/schema/model 실행 버전 | DB `run_generation_pins` | run 생성 시 한 번 INSERT |
| 대화·평가·정산 상태 | 기존 runtime 테이블 | 기존 CAS/트랜잭션 규약 |

핵심 불변식은 다음과 같다.

- `(kind, revision)`은 한 번 발행되면 본문이 바뀌지 않는다.
- pointer는 바뀔 수 있지만, 모든 변경은 release에 속한다.
- `content_pin_version=2`인 run은 pointer를 조회하지 않는다.
- v2 run은 code registry로 fallback하지 않는다.
- 같은 콘텐츠 kind가 여러 역할에 쓰일 수 있으므로 run pin의 키는 `kind`가 아니라 `slot`이다.
- generation role이 실제 사용한 prompt/schema/model 버전은 bundle에서 다시 추정하지 않고 run에 남긴다.

## 4. 논리 구조

```mermaid
erDiagram
    CONTENT_KINDS ||--o{ CONTENT_DEFINITIONS : "allows"
    CONTENT_KINDS ||--o| CONTENT_POINTER_KINDS : "may expose pointer"
    CONTENT_POINTER_KINDS ||--o{ CONTENT_POINTERS : "owns"
    CONTENT_DEFINITIONS ||--o{ CONTENT_POINTERS : "current target"

    CONTENT_RELEASES ||--o{ CONTENT_RELEASE_DEFINITIONS : "contains"
    CONTENT_DEFINITIONS ||--o{ CONTENT_RELEASE_DEFINITIONS : "included in"
    CONTENT_RELEASES ||--o{ CONTENT_RELEASE_POINTERS : "declares"
    CONTENT_RELEASES ||--o{ CONTENT_POINTERS : "last updated by"
    CONTENT_RELEASES ||--o| CONTENT_RELEASE_HEAD : "is current"

    CHAPTER_RUNS ||--o{ RUN_CONTENT_PINS : "pins"
    CONTENT_PIN_SLOTS ||--o{ RUN_CONTENT_PINS : "types"
    CONTENT_DEFINITIONS ||--o{ RUN_CONTENT_PINS : "referenced by"
    CHAPTER_RUNS ||--o{ RUN_GENERATION_PINS : "executes with"
    RUN_CONTENT_PINS ||--o{ RUN_GENERATION_PINS : "model config slot"
```

## 5. PostgreSQL 스키마

아래 DDL은 목표 모양이다. 실제 Alembic 리비전은 기존 데이터 backfill 때문에 단계적으로
nullable/default를 조정한다.

### 5.1 콘텐츠 kind registry

```sql
CREATE TABLE content_kinds (
  kind        TEXT PRIMARY KEY,
  description TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE content_pointer_kinds (
  kind TEXT PRIMARY KEY
       REFERENCES content_kinds(kind) ON DELETE RESTRICT
);
```

초기 registry 값은 다음 8개다.

```text
persona
relationship_profile
quest
chapter_definition
chapter_asset
activity
split_prompt_bundle
model_config
```

pointer 가능 kind는 `quest`, `chapter_asset` 두 개다. `chapter_asset` pointer는 quest-v1 호환을
위해 유지한다. quest-v2는 chapter definition이 exact asset revision을 pin하므로 읽지 않는다.

새 kind는 다음 세 조건을 모두 충족한 뒤 registry row로 추가한다.

1. 저장소 중립 parser가 존재한다.
2. 파일/PG source contract test가 존재한다.
3. publish cross-reference validator가 존재한다.

### 5.2 불변 콘텐츠 definition

```sql
CREATE TABLE content_definitions (
  kind          TEXT NOT NULL
                REFERENCES content_kinds(kind) ON DELETE RESTRICT,
  revision      TEXT NOT NULL,
  content       TEXT NOT NULL,
  content_hash  TEXT NOT NULL,
  published_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, revision),
  CONSTRAINT ck_content_definitions_hash
    CHECK (content_hash ~ '^[0-9a-f]{64}$')
);
```

`content`는 계속 TEXT다. 원본 UTF-8 바이트 digest와 Langfuse/Golden parity를 보존해야 하므로
JSONB로 바꾸지 않는다. 도메인 조회가 필요한 값은 parser가 해석하고, DB가 JSON 내부 필드를
질의해 서빙 결정을 내리지 않는다.

`schema_version` 컬럼도 별도로 두지 않는다. 현재 persona·chapter asset·model config 중에는
payload에 `schemaVersion`이 없는 legacy 문서가 있고, 지원 여부의 정본은 각 parser다. 새 문서
family는 payload에 `schemaVersion`을 의무화하되 DB 공통 테이블은 이를 중복 저장하지 않는다.

불변성은 운영 role로 강제한다.

- `rqc_app`: `SELECT`만 허용
- `rqc_publisher`: `SELECT`, `INSERT`만 허용
- `rqc_migrator`: 소유자 권한

`content_definitions`에 대해서는 `rqc_app`과 `rqc_publisher` 모두 `UPDATE`/`DELETE` 권한을
갖지 않는다. publisher는 release 테이블 INSERT와 pointer projection INSERT/UPDATE 권한을 별도로
가진다. 로컬·테스트의 truncate와 Alembic downgrade는 migrator 권한으로 실행한다. trigger는
cascade cleanup과 테스트 격리를 복잡하게 하므로 기본안에 넣지 않는다.

publisher와 verify는 저장된 `content_hash`만 믿지 않고 `sha256(content::bytea)`에 해당하는
애플리케이션 재계산도 비교한다. 이렇게 해야 본문만 직접 변조되고 hash 컬럼은 그대로인 경우도
탐지한다.

### 5.3 콘텐츠 release

```sql
CREATE TABLE content_releases (
  id             TEXT PRIMARY KEY,
  previous_release_id TEXT
                 REFERENCES content_releases(id) ON DELETE RESTRICT,
  source_commit  TEXT,
  manifest_hash  TEXT NOT NULL,
  published_by   TEXT,
  published_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT ck_content_releases_manifest_hash
    CHECK (manifest_hash ~ '^[0-9a-f]{64}$')
);

CREATE TABLE content_release_head (
  singleton  SMALLINT PRIMARY KEY DEFAULT 1,
  release_id TEXT NOT NULL
             REFERENCES content_releases(id) ON DELETE RESTRICT,
  CONSTRAINT ck_content_release_head_singleton CHECK (singleton = 1)
);

CREATE TABLE content_release_definitions (
  release_id TEXT NOT NULL
             REFERENCES content_releases(id) ON DELETE RESTRICT,
  kind       TEXT NOT NULL,
  revision   TEXT NOT NULL,
  PRIMARY KEY (release_id, kind, revision),
  FOREIGN KEY (kind, revision)
    REFERENCES content_definitions(kind, revision) ON DELETE RESTRICT
);

CREATE TABLE content_release_pointers (
  release_id TEXT NOT NULL
             REFERENCES content_releases(id) ON DELETE RESTRICT,
  kind       TEXT NOT NULL
             REFERENCES content_pointer_kinds(kind) ON DELETE RESTRICT,
  key        TEXT NOT NULL,
  state      TEXT NOT NULL,
  revision   TEXT,
  PRIMARY KEY (release_id, kind, key),
  FOREIGN KEY (kind, revision)
    REFERENCES content_definitions(kind, revision) ON DELETE RESTRICT,
  CONSTRAINT ck_content_release_pointer_state
    CHECK (
      (state = 'ACTIVE'  AND revision IS NOT NULL) OR
      (state = 'RETIRED' AND revision IS NULL)
    )
);
```

`manifest_hash`는 정렬된 다음 두 집합의 canonical JSON digest다.

- `(kind, revision, content_hash)` 전체
- `(kind, key, state, revision)` pointer manifest 전체

release row와 구성 행은 publish 단일 트랜잭션에서 기록한다. publisher는 먼저
`content_release_head` singleton을 `SELECT ... FOR UPDATE`로 잠가 동시 publish를 직렬화한다.
실패한 publish는 release row도 남기지 않는다. **현재 head release와 manifest가 같은** 재실행만
no-op이다. 과거에 같은 manifest가 있었더라도 그 뒤 다른 release가 적용됐다면 rollback 이력을
남기기 위해 새 release를 만들고 pointer projection/head를 다시 갱신한다.

### 5.4 current pointer projection

```sql
CREATE TABLE content_pointers (
  kind                  TEXT NOT NULL
                        REFERENCES content_pointer_kinds(kind) ON DELETE RESTRICT,
  key                   TEXT NOT NULL,
  state                 TEXT NOT NULL,
  revision              TEXT,
  updated_by_release_id TEXT NOT NULL
                        REFERENCES content_releases(id) ON DELETE RESTRICT,
  updated_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, key),
  FOREIGN KEY (kind, revision)
    REFERENCES content_definitions(kind, revision) ON DELETE RESTRICT,
  CONSTRAINT ck_content_pointer_state
    CHECK (
      (state = 'ACTIVE'  AND revision IS NOT NULL) OR
      (state = 'RETIRED' AND revision IS NULL)
    )
);
```

`content_pointers`는 release snapshot의 현재 projection이다. reader는 `state='ACTIVE'`만 조회한다.
캐릭터나 legacy asset pointer를 내릴 때 행을 조용히 삭제하지 않고 명시적인 `RETIRED` manifest를
publish한다. 따라서 파일 누락이 실수인지 의도적 retire인지 구분할 수 있다.

pointer rollback은 과거 revision을 `ACTIVE`로 가리키는 **새 release**를 발행하는 것이다. 과거
release 행이나 pointer projection을 직접 수정하지 않는다.

### 5.5 run pin slot registry

```sql
CREATE TABLE content_pin_slots (
  slot TEXT PRIMARY KEY,
  kind TEXT NOT NULL REFERENCES content_kinds(kind) ON DELETE RESTRICT,
  UNIQUE (slot, kind)
);
```

초기 slot은 다음과 같다.

| slot | kind | 필수 여부 |
|---|---|---|
| `quest` | `quest` | v2 필수 |
| `persona` | `persona` | v2 필수 |
| `relationship_profile` | `relationship_profile` | v2 필수 |
| `chapter_definition` | `chapter_definition` | v2 필수 |
| `chapter_asset` | `chapter_asset` | v2 필수 |
| `scene_activity` | `activity` | 정의에 있으면 필수 |
| `terminal_activity` | `activity` | 정의에 있으면 필수 |
| `prerequisite_activity` | `activity` | 정의에 있으면 필수 |
| `split_prompt_bundle` | `split_prompt_bundle` | v2 필수 |
| `dialogue_model_config` | `model_config` | v2 필수 |
| `assessor_model_config` | `model_config` | v2 필수 |
| `final_model_config` | `model_config` | v2 필수 |

activity를 하나의 `activity` key로 합치지 않는다. scene, terminal, prerequisite가 우연히 같은
revision이어도 세 역할은 별도 slot이다. 이 구조는 이후 서로 다른 activity를 안전하게 허용한다.

### 5.6 정규화된 run 콘텐츠 pin

```sql
CREATE TABLE run_content_pins (
  run_id    TEXT NOT NULL
            REFERENCES chapter_runs(id) ON DELETE CASCADE,
  slot      TEXT NOT NULL,
  kind      TEXT NOT NULL,
  revision  TEXT NOT NULL,
  PRIMARY KEY (run_id, slot),
  FOREIGN KEY (slot, kind)
    REFERENCES content_pin_slots(slot, kind) ON DELETE RESTRICT,
  FOREIGN KEY (kind, revision)
    REFERENCES content_definitions(kind, revision) ON DELETE RESTRICT
);

CREATE INDEX idx_run_content_pins_definition
  ON run_content_pins(kind, revision);
```

`chapter_runs`에는 pin contract 세대를 구분하는 컬럼을 추가한다.

```sql
ALTER TABLE chapter_runs
  ADD COLUMN content_pin_version SMALLINT NOT NULL DEFAULT 1,
  ADD COLUMN content_release_id TEXT
    REFERENCES content_releases(id) ON DELETE RESTRICT,
  ADD CONSTRAINT ck_chapter_runs_content_pin_version
    CHECK (content_pin_version IN (1, 2)),
  ADD CONSTRAINT ck_chapter_runs_v2_release
    CHECK (content_pin_version = 1 OR content_release_id IS NOT NULL);
```

- version 1: 기존 JSONB/legacy run. 필요한 경우에만 기존 fallback을 허용한다.
- version 2: `run_content_pins`와 `run_generation_pins`가 권위다. 누락 시 데이터 오류로 실패한다.

DB FK는 “pin이 존재하면 target definition도 존재한다”를 보장한다. chapter/quest 조합이나 필수
slot 집합 같은 도메인 closure는 run 생성 전 resolver가 검증하고, rehydration이 같은 검증을
반복한다.

### 5.7 generation 실행 pin

```sql
CREATE TABLE run_generation_pins (
  run_id                     TEXT NOT NULL
                             REFERENCES chapter_runs(id) ON DELETE CASCADE,
  role                       TEXT NOT NULL,
  prompt_version             TEXT NOT NULL,
  response_schema_version    TEXT NOT NULL,
  validator_rule_set_version TEXT,
  model_config_slot          TEXT NOT NULL,
  PRIMARY KEY (run_id, role),
  FOREIGN KEY (run_id, model_config_slot)
    REFERENCES run_content_pins(run_id, slot) ON DELETE CASCADE,
  CONSTRAINT ck_run_generation_role
    CHECK (role IN ('dialogue', 'assessor', 'final')),
  CONSTRAINT ck_run_generation_model_slot
    CHECK (
      (role = 'dialogue' AND model_config_slot = 'dialogue_model_config') OR
      (role = 'assessor' AND model_config_slot = 'assessor_model_config') OR
      (role = 'final'    AND model_config_slot = 'final_model_config')
    ),
  CONSTRAINT ck_run_generation_rule_set
    CHECK (
      (role = 'assessor' AND validator_rule_set_version IS NOT NULL) OR
      (role <> 'assessor' AND validator_rule_set_version IS NULL)
    )
);
```

이 테이블은 “bundle이 원래 무엇을 지시했는가”가 아니라 **실행기가 실제로 선택한 값**을 남긴다.
run 생성 시 다음을 대조한 뒤 저장한다.

- prompt bundle의 role별 prompt version
- 지원되는 response schema registry
- 지원되는 relationship rule-set registry
- role별 model config revision

bundle의 선언과 실행 pin이 다르면 run을 만들지 않는다.

## 6. git 저작 구조

definition과 pointer를 분리한다.

```text
data/
  personas/
    han-seoyun-musical-r5.json
    wang-dagyeong-r1.json
  quests/
    han-seoyun-quest-v1.json
    han-seoyun-quest-v2.json
    wang-dagyeong-quest-v1.json
    wang-dagyeong-quest-v2.json
  chapter_definitions/
  chapters/
  activities/
  split_prompt_bundles/
  relationship_profiles/
  models/
  pointers/
    content-pointers-v1.json
```

`data/pointers/content-pointers-v1.json`의 모양은 다음과 같다.

```json
{
  "schemaVersion": "content-pointer-manifest-v1",
  "pointers": [
    {
      "kind": "quest",
      "key": "han-seoyun",
      "state": "ACTIVE",
      "revision": "han-seoyun-quest-v2"
    },
    {
      "kind": "quest",
      "key": "retired-character",
      "state": "RETIRED",
      "revision": null
    }
  ]
}
```

규칙:

- 과거 definition 파일을 삭제하지 않는다.
- 같은 `characterId`의 quest revision 여러 개를 허용한다.
- pointer manifest에 같은 `(kind, key)`를 두 번 쓸 수 없다.
- ACTIVE pointer의 target은 definition 트리에 존재해야 한다.
- RETIRED는 명시적으로 저작한다. manifest에서 단순히 빠진 기존 DB pointer는 publish 오류다.
- 새 definition은 가능한 한 파일 stem을 revision과 같게 한다.
- 기존 chapter asset의 파일명 예외는 호환 기간 동안만 유지한다.

## 7. publish와 verify 계약

### 7.1 publish

```text
1. 모든 definition 파일과 pointer manifest를 읽는다.
2. kind별 parser와 exact-field 검증을 수행한다.
3. 전체 graph를 해석한다.
   quest → persona/profile/chapter definition
         → asset/role별 activities/prompt bundle
         → role별 model config
4. 실행기 호환성을 검증한다.
   - terminal type ↔ router strategy ↔ router version
   - response schema version registry
   - relationship rule-set version registry
   - prompt compiler options
5. canonical release manifest hash를 계산한다.
6. 단일 DB 트랜잭션에서:
   a. release head singleton을 잠가 동시 publish 직렬화
   b. 기존 definition의 저장 본문 digest까지 재검증
   c. 신규 definition INSERT
   d. release와 release 구성 snapshot INSERT
   e. 전체 pointer projection 갱신/retire
   f. release head 이동
7. release id, created/unchanged/pointer 변경 수만 출력한다.
```

### 7.2 verify

verify는 양방향으로 검사한다.

- git definition이 DB에 없으면 `missing_in_db`
- 같은 revision의 실제 저장 본문 digest가 다르면 `content_mismatch`
- pointer projection과 manifest가 다르면 `pointer_mismatch`
- DB ACTIVE pointer가 manifest에 없으면 `undeclared_active_pointer`
- release manifest hash가 구성 행과 다르면 `release_manifest_mismatch`
- run v2 pin이 불완전하거나 bundle과 generation pin이 다르면 `invalid_run_pin`

DB에만 있는 과거 definition은 정상이다. DB에만 있는 ACTIVE pointer는 정상이 아니다.

## 8. 런 생성과 재수화

### 8.1 새 run 생성

1. ACTIVE quest pointer를 `(revision, release_id)`로 한 번 읽는다.
2. pointer 없이 exact revision graph 전체를 resolve한다.
3. 역할별 activity를 각각 resolve한다.
4. prompt/schema/rule-set/model registry 호환성을 검증한다.
5. `chapter_runs`, `run_content_pins`, `run_generation_pins`, 초기 aggregate를 하나의 트랜잭션으로
   INSERT한다.
6. `content_pin_version=2`, `content_release_id=<pointer release>`를 기록한다.

pointer가 1번 이후 이동해도 이번 run에는 영향이 없다. 모든 downstream 조회는 exact revision과
FK pin을 사용한다.

### 8.2 v2 재수화

```text
content_pin_version == 2
→ run_content_pins 전체 조회
→ 필수 slot 집합과 optional slot 정합 검증
→ exact definition resolve
→ quest/chapter/profile/activity/bundle/model 상호 참조 재검증
→ run_generation_pins가 bundle 및 runtime registry와 일치하는지 검증
→ contract/snapshot/pipeline 재구성
```

어떤 단계에서도 pointer나 `chapter_module()` fallback을 사용하지 않는다. 누락·불일치는
`InvalidRunContentPins`로 실패하고 운영 로그/지표에 남긴다.

### 8.3 v1 재수화

`content_pin_version=1`인 기존 run만 현재 JSONB/컬럼을 읽는다. quest schema가 v2인데 JSONB
closure가 완전하면 backfill 후 version 2로 승격한다. quest-v1이거나 필요한 과거 definition이
없으면 version 1로 유지하고 레거시 code registry를 사용한다.

## 9. Alembic 이관 순서

### 9.1 `0004_content_integrity_v2` — additive

- `content_kinds`, `content_pointer_kinds` 생성 및 seed
- `content_definitions.kind` FK와 hash 형식 CHECK 추가
- release 4개 테이블과 singleton head 생성
- `content_pointers`에 `state`, `updated_by_release_id` 추가
- `content_pin_slots`, `run_content_pins`, `run_generation_pins` 생성
- `chapter_runs.content_pin_version`, `content_release_id` 추가
- 현재 DB definition/pointer 집합을 `bootstrap` release로 기록

첫 v2 release 전에 현재 트리에서 삭제된 `han-seoyun-quest-v1.json`과
`wang-dagyeong-quest-v1.json`을 git 이력에서 복원한다. 운영 DB에만 남아 있는 다른 과거
definition도 export하는 것이 아니라 원래 git revision에서 복원해 저작 정본을 회복한다. 복원이
불가능한 DB-only definition은 별도 감사 목록으로 남기고 release definition 집합에 자동 편입하지
않는다.

기존 애플리케이션 컬럼은 삭제하지 않는다.

### 9.2 애플리케이션 dual-write 배포

- 새 run은 JSONB legacy 컬럼과 정규화 테이블에 함께 쓴다.
- 읽기는 `content_pin_version=2`면 정규화 테이블만 사용한다.
- version 2 오류 시 version 1로 fallback하지 않는다.
- publisher는 release/pointer manifest 경로를 사용한다.

### 9.3 기존 run backfill

- `persona_revision`, `content_revisions`, `model_configs`, `prompt_versions`를 slot/role 행으로 변환한다.
- quest-v2 closure를 DB definition에서 다시 resolve해 누락 pin을 채운다.
- 완전 검증된 run만 `content_pin_version=2`로 변경한다.
- 승격하지 못한 run은 version 1과 사유 보고서를 유지한다.
- backfill은 재실행 가능하고 이미 동일한 행은 no-op이어야 한다.

### 9.4 호환 종료 후 cleanup

충분한 관찰 기간 뒤 별도 migration에서 다음 legacy 컬럼 삭제를 검토한다.

- `chapter_runs.persona_revision`
- `chapter_runs.prompt_versions`
- `chapter_runs.model_configs`
- `chapter_runs.content_revisions`

quest-v1 run이 남아 있으면 삭제하지 않는다. cleanup은 이번 v2 migration의 필수 조건이 아니다.

## 10. 수용 조건

1. 같은 캐릭터의 quest-v1/v2 파일을 git에 동시에 보존할 수 있다.
2. fresh DB publish가 모든 과거 definition과 현재 pointer를 재현한다.
3. pointer를 v3로 옮겨도 기존 v2 run의 compiled prompt/model/contract가 바뀌지 않는다.
4. v2 run에서 `chapter_definition` pin 하나를 삭제하면 legacy gate로 내려가지 않고 실패한다.
5. `routerStrategy=CONFESSION`과 `type=USER_PROPOSE_ACTIVITY` 조합은 publish가 거부한다.
6. 존재하지 않는 response schema/rule-set version은 publish가 거부한다.
7. scene activity와 terminal activity가 달라도 각 router/gate가 올바른 slot을 사용한다.
8. manifest에서 기존 ACTIVE pointer를 누락하면 publish가 거부하고, RETIRED 선언은 정상 반영한다.
9. `run_content_pins`가 없는 definition revision을 가리키는 것은 FK가 거부한다.
10. Alembic `base → head`, 기존 0003 DB `→ head`, downgrade 검증을 모두 통과한다.

## 11. 채택하지 않은 대안

### kind별 관계형 테이블

persona/chapter/prompt마다 DDL이 달라지고 새 필드마다 migration이 필요하다. 이 시스템의 콘텐츠는
버전 문서이고 parser가 실행 의미를 소유하므로 맞지 않는다.

### `content_definitions.content`를 JSONB로 변경

원본 byte digest를 보존하지 못한다. 현행 Langfuse/Golden parity 계약과 충돌한다.

### `chapter_runs.content_revisions JSONB`만 유지

확장성은 좋지만 FK, slot별 역할, 완전성 검증을 DB가 보조할 수 없다. 특히 activity가 여러 역할을
가질 때 kind 하나를 key로 쓰는 구조가 깨진다.

### pointer 파일 없이 디렉토리의 유일한 파일을 current로 추론

과거 revision 파일을 보존할 수 없고, 파일 누락과 의도적 retire를 구분할 수 없다. v1 파일을
삭제해야 v2를 current로 만들었던 현재 문제가 반복된다.
