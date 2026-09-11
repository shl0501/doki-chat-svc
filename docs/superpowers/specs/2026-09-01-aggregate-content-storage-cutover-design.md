# chat-svc Aggregate 중심 콘텐츠 저장 구조 전환 설계

- 상태: 구현 완료, 콘텐츠 저장 현행 정본(baseline `0001_initial_schema`; 2026-09-07 인덱스 감사).
- 작성일은 2026년 9월 1일입니다.
- 변경 분류는 콘텐츠 저장소, 발행 흐름, run 재현성과 서비스 계약을 함께 바꾸는 아키텍처 변경입니다.
- 적용 저장소는 `relationship-quest-chat`입니다. `api-svc`와 iOS `frontend`의 공개 계약과 코드는
  변경하지 않으며, 회귀 검증 대상으로만 둡니다.
- 이 설계는 첫 운영 배포 전에 적용하며, 기존 개발·스테이징 DB와 chat-svc 실행 데이터는 보존하지 않습니다.
- 이 문서는 대화에서 승인한 최종 설계이며, 구현은 별도의 구현 계획이 승인된 뒤 시작합니다.

## 1. 결정 요약

chat-svc의 범용 문서 저장 구조인 `content_definitions(kind, revision, content)`를 제거하고,
다음 세 개의 불변 Aggregate 버전으로 교체합니다.

1. `character_versions`는 캐릭터 표시 정보와 페르소나를 소유합니다.
2. `chapter_versions`는 챕터 메타데이터, 관계 프로필, 장면, 게이트와 챕터별 프롬프트 계약을 소유합니다.
3. `generation_profile_versions`는 dialogue, assessor, final 역할의 공유 프롬프트 프레임과 모델·응답 계약을 소유합니다.

안정적인 식별자와 조회·정렬·관계 조건은 PostgreSQL 컬럼과 인덱스로 저장합니다. 런타임이
통째로 읽고 독립적으로 검색하지 않는 복합 내용은 Aggregate 내부 JSONB로 저장합니다. 문장,
규칙 한 줄과 프롬프트 조각을 각각 행으로 분해하는 세밀한 3NF는 적용하지 않습니다.

Git JSON은 계속 저작 정본으로 사용합니다. publisher가 현재 Quest v4 중심의 문서 묶음을 검증한
뒤 세 Aggregate로 컴파일하여 PostgreSQL에 발행합니다. 이미 시작된 run은 생성 시 고정한 세
Aggregate 버전을 끝까지 사용합니다.

캐릭터와 챕터 정체성의 원장은 api-svc입니다. api-svc는 사용자가 선택한 로컬 캐릭터와 챕터를
원장의 `character_uid`와 `chapter_uid`로 변환하여 chat-svc에 전달합니다. chat-svc의 identity
테이블은 원장을 복제하는 별도 권위가 아니라, 발행 콘텐츠를 원장 UID로 빠르게 찾기 위한 로컬
projection입니다. chat-svc는 전달받은 UID 쌍에 해당하는 Aggregate를 찾아 챕터 기반 대화를
실행합니다.

## 2. 배경과 문제

현행 `content_definitions`는 다양한 콘텐츠 종류를 `(kind, revision, content TEXT)` 한 형태로
저장합니다. 정확한 `(kind, revision)` 조회는 인덱스를 사용할 수 있으므로 단일 조회 자체가
항상 느린 것은 아닙니다. 그러나 다음 구조적 비용은 콘텐츠 수가 늘수록 커집니다.

- DB가 캐릭터, 챕터와 프롬프트의 관계를 타입과 FK로 표현하지 못합니다.
- `character_uid`로 카탈로그와 프롬프트 폐쇄 집합을 찾으려면 pointer와 여러 문서를 반복해서
  해석해야 합니다.
- 캐릭터 목록 조회가 모든 캐릭터의 챕터와 여러 문서 본문을 조립합니다.
- 범용 `kind`와 `slot` 추상화 때문에 실제 제품 경계보다 adapter와 pin 코드가 복잡합니다.
- 관계형 DB를 사용하면서도 운영자가 스키마와 실행 계획만 보고 데이터 관계를 이해하기 어렵습니다.

첫 운영 배포 전이라 기존 실행 데이터 이관과 구 API 호환성이 필요하지 않습니다. 따라서
전환용 계층을 추가하는 대신 최종 구조로 직접 전환하는 것이 전체 코드량과 장기 유지 비용을
가장 적게 만듭니다.

## 3. 목표

1. `character_uid`와 `chapter_uid` 조회가 PK와 명시적인 FK를 사용하도록 만듭니다.
2. 카탈로그 목록 조회가 JSONB 본문과 챕터 Aggregate를 읽지 않도록 만듭니다.
3. 한 챕터 실행에 필요한 콘텐츠를 세 개의 버전 ID로 고정하여 재현성을 유지합니다.
4. 발행의 불변성, 원자성, 멱등성과 release 기반 롤백을 유지합니다.
5. 콘텐츠 내부 구조가 바뀔 때마다 지나치게 많은 테이블과 JOIN이 생기지 않도록 합니다.
6. 구형 저장소 호환 코드를 만들지 않고 새 baseline에서 최종 구조만 생성합니다.
7. 프롬프트와 대화 결과의 의미를 저장 구조 변경 전과 동일하게 유지합니다.
8. api-svc가 선택한 원장 UID 쌍을 chat-svc가 인덱스로 해석하여 정확한 챕터 콘텐츠를 고정하도록
   만듭니다.

## 4. 비목표

- 이번 작업에서는 콘텐츠 저작 Admin, mutable draft와 승인 workflow를 만들지 않습니다.
- 프롬프트 문장, 행동 루프, reason과 장면의 각 필드를 독립 테이블로 분해하지 않습니다.
- 개발·스테이징 DB의 구형 콘텐츠와 run 데이터를 변환하거나 보존하지 않습니다.
- 구형·신형 스키마를 동시에 읽거나 쓰는 호환 계층을 만들지 않습니다.
- 메시지, opening, event replay, SSE와 finalize의 외부 의미를 바꾸지 않습니다.
- 캐릭터·챕터 UID 정본, 사용자 소유권과 run에 pin하는 `voice_id`의 의미를 바꾸지 않습니다.
- 프롬프트, 모델 설정과 내부 version ID를 외부 API에 노출하지 않습니다.
- api-svc의 원장 스키마, 공개 `/api/v1/characters`·`/api/v1/explore` 계약과 iOS DTO를 바꾸지
  않습니다.

## 5. Aggregate 경계

### 5.1 Character Aggregate

Character Aggregate는 한 캐릭터의 카탈로그 표시 정보와 지속적인 인격을 소유합니다.

관계형 컬럼에는 `character_uid`, Aggregate `revision`, 선택적 `character_slug`, `name`,
`tagline`, `display_order`와 `payload_hash`를 저장합니다. 페르소나의 심리, 말투, 생애 소재와 행동 루프처럼
한 번에 파싱하고 사용하는 내용은 `persona JSONB`에 저장합니다.

슬러그는 계속 비권위 메타데이터입니다. 슬러그의 누락, 중복과 변경은 UID 조회, 발행,
정렬, run 소유권과 캐시에 영향을 주지 않습니다.

### 5.2 Chapter Aggregate

Chapter Aggregate는 한 캐릭터의 특정 챕터를 실행하는 데 필요한 챕터별 폐쇄 집합을 소유합니다.

관계형 컬럼에는 `chapter_uid`, Aggregate `revision`, 외부 응답에 사용하는
`source_chapter_revision`, 선택적 `chapter_slug`, `number`, `title`, `goal`, `turn_limit`,
`entry_stage`, `kernel_ready`와 `payload_hash`를 저장합니다. 다음 내용은 JSONB payload에
저장합니다.

- 해당 챕터의 relationship profile과 활성 행동 루프 참조를 저장합니다.
- chapter contract, scene, gate와 terminal 규칙을 저장합니다.
- chapter asset과 참조한 activity의 실행 시점 내용을 materialize하여 저장합니다.
- split prompt bundle 가운데 챕터에 종속된 dialogue, assessment와 final 계약을 저장합니다.

독립적으로 검색하지 않는 activity와 prompt 조각은 별도 서빙 테이블로 만들지 않습니다.
publisher가 참조를 검증하고 Aggregate 안에 materialize하므로 worker는 실행 중에 추가 문서를
여러 번 조회하지 않습니다.

### 5.3 Generation Profile Aggregate

Generation Profile Aggregate는 여러 캐릭터와 챕터가 공유하는 생성 계약을 소유합니다.

관계형 컬럼에는 Aggregate `revision`과 `payload_hash`를 저장합니다. JSONB payload에는 dialogue,
assessor, final 역할별 prompt frame, prompt version, response schema version, assessor rule-set
version과 model configuration을 저장합니다. 내용과 source revision 집합이 같은 Generation
Profile은 여러 챕터에서 같은 버전 행을 재사용합니다.

기존 terminal user-final writer가 사용하는 model configuration도 공개 prompt role을 하나 더
만들지 않고 보조 configuration으로 같은 payload에 materialize합니다. 현행
`RQC_*_MODEL_CONFIG_VERSION` 기본값과 override는 publisher가 발행 시점에 해석하여 Generation
Profile에 고정합니다. API와 worker는 process 시작 시 그 revision을 다시 선택하지 않으며, 환경은
pin된 configuration이 지목한 credential 값만 제공합니다. 따라서 model override 변경은 새 release를
발행한 뒤 새 run부터 적용되고 기존 run의 재현성에는 영향을 주지 않습니다.

새 모델 역할이나 공유 생성 계약이 독립적인 발행·수명 주기를 갖게 될 때만 이 Aggregate의
경계를 다시 나눕니다. 현재의 세 역할을 각각 별도 테이블로 만들지 않습니다.

## 6. PostgreSQL 스키마

### 6.1 안정적인 정체성

`content.characters`는 `character_uid UUID`를 PK로 갖습니다. `content.chapters`는
`chapter_uid UUID`를 PK로 갖고 `character_uid`를 `content.characters`에 대한 FK로 갖습니다.
한 `chapter_uid`를 다른 캐릭터로 재배정할 수 없습니다.

두 테이블은 버전 내용이나 현재 release를 저장하지 않습니다. api-svc 원장에서 발급되어 저작
콘텐츠에 포함된 UID와 그 소유 관계만 projection합니다. 두 DB 사이에 FK나 runtime 동기 호출을
추가하지 않으며, 기존 Admin 단건 catalog 동기화가 원장과 projection의 일치를 검증합니다.

### 6.2 불변 버전 테이블

세 버전 테이블은 내부 FK에 사용하는 `BIGINT` identity PK를 갖습니다. Aggregate `revision`은
publisher가 정렬된 source `(kind, revision)` 집합의 canonical SHA-256으로 계산합니다. 따라서
여러 기존 문서를 합쳐도 Aggregate 버전 하나를 안정적으로 식별할 수 있습니다. `payload_hash`는
revision 문자열이 아니라 실제로 컴파일된 관계형 값과 JSONB payload의 canonical hash입니다.
같은 source revision 집합의 파일 내용이 제자리에서 바뀌면 revision은 같고 payload hash가
달라지므로 immutable revision conflict로 검출됩니다.

| 테이블 | 관계형 정본 | 복합 payload | 주요 제약 |
|---|---|---|---|
| `content.character_versions` | 캐릭터 UID, revision, slug, name, tagline, display order와 hash를 저장합니다. | `persona JSONB`를 저장합니다. | `(character_uid, revision)`을 unique로 강제합니다. |
| `content.chapter_versions` | 챕터 UID, Aggregate revision, source chapter revision, slug, number, title, goal, turn limit, entry stage, kernel ready와 hash를 저장합니다. | 관계 프로필, contract, scene, gate, materialized activity와 챕터별 prompt를 저장합니다. | `(chapter_uid, revision)`을 unique로 강제합니다. |
| `content.generation_profile_versions` | Aggregate revision과 hash를 저장합니다. | 역할별 공유 prompt frame, schema, rule set과 model configuration을 저장합니다. | `revision`을 unique로 강제합니다. |

모든 버전 행은 삽입 후 수정하지 않습니다. 동일한 버전 key에 같은 canonical hash가 들어오면
기존 행을 재사용하고, 다른 hash가 들어오면 발행 전체를 거부합니다. 버전 key는 캐릭터와
챕터에서는 `(owner_uid, revision)`이고 Generation Profile에서는 `revision`입니다.
`payload_hash`는 소문자 SHA-256 형식만 허용합니다.

조회 projection을 FK로 묶기 위해 Character Version은 `(id, character_uid, display_order)`를,
Chapter Version은 `(id, chapter_uid, number)`를 candidate key로 추가합니다. identity PK가 이미
행 유일성을 보장하지만, 이 composite key가 release mapping에 복사된 정렬값까지 DB에서
검증할 수 있게 합니다.

### 6.3 Release 테이블

`content.content_releases`는 release ID, 이전 release ID, source commit, manifest hash,
발행자와 발행 시각을 저장합니다. manifest hash는 현재 head와 동일한 발행을 멱등 처리하는 데
사용하지만, 전체 이력에서 unique로 만들지 않습니다. 과거 구성을 다시 활성화하면 이전 head를
부모로 하는 새 release를 만들 수 있어야 하기 때문입니다.

`content.release_characters`는 `(release_id, character_uid)`마다 정확한
`character_version_id`와 `display_order`를 연결합니다. display order는 선택한 Character
Version의 값을 복사한 조회 projection이며, composite FK로 두 값의 일치를 강제합니다.

`content.release_chapters`는 `(release_id, character_uid, chapter_uid)`마다 정확한
`chapter_version_id`, `generation_profile_version_id`와 `number`를 연결합니다. number는 선택한
Chapter Version의 값을 복사한 조회 projection이며 composite FK로 일치를 강제합니다. release에
포함된 챕터는 같은 release에 포함된 캐릭터에 속해야 합니다. Generation Profile을 이 mapping에
연결하므로 공유 생성 설정만 바뀐 경우에는 Character와 Chapter Version을 새로 만들지 않아도 됩니다.

`release_characters`는 `(release_id, character_uid, character_version_id)` candidate key를,
`release_chapters`는 `(release_id, character_uid, chapter_uid, chapter_version_id,
generation_profile_version_id)` candidate key를 추가합니다. run snapshot은 이 두 key를 직접
참조합니다.

`content.content_release_head`는 singleton 행 하나로 현재 release를 가리킵니다. release와
모든 버전은 불변이며, head만 발행 트랜잭션의 마지막 단계에서 변경합니다.

다음 인덱스는 필수입니다.

- `release_characters`는 `(release_id, display_order, character_uid)` 복합 인덱스를 가져야 합니다.
- `release_chapters`는 `(release_id, character_uid, number, chapter_uid)` 복합 인덱스를 가져야 합니다.
- 캐릭터와 챕터의 owner와 revision 조회 및 Generation Profile revision 조회는 unique index를
  사용해야 합니다.
- run이 버전 ID를 읽는 모든 경로는 각 버전 테이블의 PK를 사용해야 합니다.

### 6.4 Run 콘텐츠 스냅샷

`runtime.run_content_snapshots`는 run마다 한 행만 저장합니다. 이 행은 `release_id`,
`character_uid`, `chapter_uid`, `character_version_id`, `chapter_version_id`와
`generation_profile_version_id`를 갖습니다. `(release_id, character_uid,
character_version_id)`는 `release_characters`를 참조하고, `(release_id, character_uid,
chapter_uid, chapter_version_id, generation_profile_version_id)`는 `release_chapters`를
참조합니다. 따라서 세 version ID가 같은 release와 캐릭터·챕터 membership에서 선택되었다는
사실을 DB FK로 강제합니다.

이 한 행은 범용 `runtime.run_content_pins`와 역할별 `runtime.run_generation_pins`를 대체합니다.
응답 schema와 assessor rule-set을 포함한 역할별 생성 provenance는 pin된 Generation Profile
Aggregate에서 복원합니다.

### 6.5 제거하는 구형 테이블과 추상화

새 baseline에는 다음 구형 구조를 만들지 않습니다.

- `content.content_kinds`와 `content.content_pointer_kinds`를 제거합니다.
- `content.content_definitions`와 `content.content_pointers`를 제거합니다.
- `content.content_release_definitions`와 `content.content_release_pointers`를 제거합니다.
- `content.content_pin_slots`를 제거합니다.
- `runtime.run_content_pins`와 `runtime.run_generation_pins`를 제거합니다.
- 범용 `(kind, revision)` content source와 `PostgresContentSource` adapter를 제거합니다.

### 6.6 Application port 경계

구현은 범용 content source 하나를 여러 용도로 재사용하지 않고 다음 역할을 분리합니다.

- `AuthoringTreeLoader`는 Git JSON을 읽고 기존 schema parser로 저작 트리를 검증합니다.
- `AggregateCompiler`는 검증된 트리를 세 Aggregate 후보와 release membership으로 변환합니다.
- `ContentPublisher`는 불변 버전과 release를 하나의 transaction으로 저장합니다.
- `CatalogRepository`는 release 기반 목록과 상세 projection만 제공합니다.
- `RunContentRepository`는 세션 생성 시 release mapping을 해석하고, 이후에는 snapshot의 세
  version ID로 typed Aggregate를 불러옵니다.

application과 worker는 SQLAlchemy row나 JSONB dict를 직접 받지 않고 파싱된 typed model을
받습니다. production runtime에는 Git file fallback을 두지 않습니다. 파일 adapter는 authoring,
golden과 단위 테스트 경계에서만 사용합니다.

## 7. 저작, 컴파일과 발행 흐름

### 7.1 저작 입력

Git의 현재 JSON 파일과 Quest v4 폐쇄 집합은 계속 저작 정본입니다. 이번 단계에서는 저작 파일
구조까지 세 Aggregate 파일로 합치지 않습니다. 저장 구조와 저작 구조를 동시에 바꾸면 prompt
동등성 검증 범위가 불필요하게 커지기 때문입니다.

publisher의 loader는 Quest에서 persona, relationship profile, chapter definition,
chapter asset, activity, split prompt bundle, prompt frame과 model configuration을 따라가며
세 Aggregate 후보를 컴파일합니다.

### 7.2 발행 전 검증

DB write를 시작하기 전에 전체 후보를 메모리에서 검증합니다.

1. 캐릭터 UID와 챕터 UID의 형식, 전역 중복과 소유 관계를 검증합니다.
2. 캐릭터마다 챕터 수, 순서, entry stage와 kernel 계약을 검증합니다.
3. 모든 profile, asset, activity, prompt frame과 model 참조가 해소되는지 검증합니다.
4. 현재 도메인 parser와 JSON schema를 통과하는지 검증합니다.
5. 세 역할의 prompt, response schema, assessor rule-set과 model 설정이 완전한지 검증합니다.
6. placeholder와 지원하지 않는 schema version이 없는지 검증합니다.

### 7.3 Canonical hash

publisher는 파싱된 Aggregate payload를 키 정렬과 고정된 compact encoding으로 canonical JSON
직렬화한 뒤 SHA-256을 계산합니다. 원본 파일의 공백, 들여쓰기와 객체 키 순서만 바뀐 경우에는
새 버전으로 보지 않습니다.

Aggregate revision의 source 집합은 다음과 같이 고정합니다.

- Character revision은 Quest의 표시·정체성 정보와 참조한 Persona revision 집합으로 계산합니다.
- Chapter revision은 Quest binding의 관계 프로필과 참조한 chapter definition, asset, activity 및
  chapter-specific prompt bundle revision 집합으로 계산합니다.
- Generation Profile revision은 참조한 prompt frame, 세 역할의 prompt·response 계약,
  assessor rule-set, 세 역할의 model configuration과 보조 user-final model configuration revision
  집합으로 계산합니다.

raw file byte hash는 DB 버전 불변성의 기준에서 제거합니다. 다만 prompt compiler가 최종적으로
생성하는 model wire text는 golden test로 고정하여 문장과 순서의 의미가 달라지지 않도록 합니다.

release manifest hash는 정렬된 `(aggregate type, owner key, revision, payload_hash)` 튜플과
release membership으로 계산합니다.

### 7.4 단일 트랜잭션

publisher는 다음 작업을 하나의 DB 트랜잭션에서 실행합니다.

1. PostgreSQL advisory lock을 얻고 현재 release head를 다시 읽습니다.
2. 존재하지 않는 character와 chapter identity 행을 삽입합니다.
3. 존재하지 않는 불변 Generation Profile, Character와 Chapter Version 행을 의존 순서로 삽입하거나
   같은 hash의 기존 행을 재사용합니다.
4. 현재 head의 manifest와 같으면 새 release 없이 성공으로 종료합니다.
5. 새 `content_releases` 행과 generation profile을 포함한 전체 character·chapter membership을
   삽입합니다.
6. `content_release_head`를 새 release로 변경합니다.
7. 모든 작업이 성공하면 commit하며, 하나라도 실패하면 전체를 rollback합니다.

동시에 여러 publisher가 실행되어도 advisory lock 뒤에서 직렬화합니다. 과거 Aggregate 조합을
다시 발행하면 기존 행을 수정하지 않고 새 release를 생성하여 rollback을 표현합니다.

## 8. 조회와 실행 흐름

### 8.1 캐릭터 목록

목록 조회는 현재 head release의 `release_characters`와 `character_versions` 컬럼만 읽습니다.
persona JSONB, chapter version과 generation profile은 읽지 않습니다. 페이지 크기와 무관하게
한 번의 bounded query로 결과를 반환합니다.

### 8.2 캐릭터 상세

상세 조회는 현재 release에서 한 character version과 해당 캐릭터의 정렬된 chapter version
메타데이터를 읽습니다. chapter payload와 prompt는 카탈로그 응답에 포함하지 않습니다.

### 8.3 세션 생성

새 playthrough의 세션 생성은 현재 head를 선택하고, 기존 ACTIVE playthrough의 다음 챕터·retry·carryover는
그 playthrough가 이미 고정한 release를 선택합니다. 따라서 한 playthrough의 챕터 순서와 콘텐츠가
중간 publish로 섞이지 않습니다. 선택한 release에 대해 일관된 transaction snapshot 안에서 다음
작업을 수행합니다.

1. 선택한 release에서 요청한 character UID와 chapter UID의 membership을 확인합니다.
2. 해당 release chapter mapping에서 character, chapter와 generation profile version ID를
   확정합니다.
3. playthrough와 chapter run을 생성합니다.
4. 같은 transaction에서 `run_content_snapshots` 한 행을 삽입합니다.

head가 동시에 변경되더라도 세션은 자신이 읽은 release와 세 버전을 완전하게 고정합니다.

### 8.4 Worker 조회와 캐시

generation과 assessment 경로는 현재 head나 최신 version을 다시 조회하지 않습니다. run의 세
version ID만 읽어 Aggregate를 복원합니다. Aggregate는 불변이므로 프로세스 내부 캐시는
version ID를 key로 사용할 수 있으며, release 변경 시 별도 cache invalidation이 필요하지 않습니다.

## 9. API 계약

### 9.1 캐릭터 목록 변경

`GET /v1/characters`는 요약과 cursor 페이지네이션을 반환합니다.

```json
{
  "items": [
    {
      "characterUid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
      "characterSlug": "han-somin",
      "name": "한소민",
      "tagline": "...",
      "displayOrder": 1
    }
  ],
  "nextCursor": "..."
}
```

`limit`은 기본 20이며 최대 100입니다. 정렬은 `display_order ASC, character_uid ASC`로
고정합니다. cursor는 `release_id`, 마지막 `display_order`와 `character_uid`를 versioned
Base64URL payload로 인코딩한 불투명 문자열입니다. 서버는 schema와 release 존재 여부를
검증합니다. 다음 페이지는 head가 바뀌어도 cursor에 포함된 동일 release를 계속 조회합니다.
마지막 페이지의 `nextCursor`는 `null`입니다. release와 membership은 삭제하지 않으므로 이미
발급한 cursor가 가리키는 release도 계속 조회할 수 있습니다.

목록에서는 `chapters`를 제거합니다. 이 변경은 chat-svc 내부 catalog 계약에만 적용합니다.
api-svc의 공개 목록은 이미 로컬 원장 기반 요약 cursor 응답이며 chat-svc 목록을 proxy하지
않으므로 변경하지 않습니다. chat-svc 내부에서는 구형 배열 응답과 신형 객체 응답을 동시에
지원하지 않습니다.

### 9.2 캐릭터 상세

`GET /v1/characters/{characterUid}`는 한 캐릭터와 챕터 목록을 반환합니다. 캐릭터 필드는 목록
요약과 같고, `chapters`에는 `chapterUid`, nullable `chapterSlug`, `chapterRevision`, `number`,
`title`, `goal`, `turnLimit`, `entryStage`와 `kernelReady`를 포함합니다.

### 9.3 유지하는 계약

- journey, session과 direct run 생성 요청은 계속 `characterUid`와 `chapterUid`를 사용합니다.
- api-svc는 사용자가 고른 로컬 원장 행과 챕터 슬롯을 UID로 변환하여 chat-svc session API에
  전달합니다.
- 세션 생성 응답은 내부 release와 version ID를 노출하지 않습니다.
- run ID 기반 메시지, opening, event replay, SSE와 finalize 계약은 변경하지 않습니다.
- `X-User-Id`, 내부 서비스 token과 idempotency 계약은 변경하지 않습니다.
- api-svc는 외부 인증, 로컬 원장 조회와 chat-svc 오류 변환을 계속 담당합니다.
- api-svc의 공개 `/api/v1/characters` 응답인 `{characters, next_cursor}`와 iOS의 `ExploreAPI`,
  `CharacterProfileAPI` DTO는 변경하지 않습니다.

## 10. 오류 처리

- 형식이 잘못된 UUID 경로·본문 값은 기존 FastAPI 계약에 따라 `422`로 거부합니다.
- 잘못된 `limit`이나 해석·검증할 수 없는 cursor는 `400 INVALID_PAGINATION`으로 거부합니다.
- 발행된 release에 없는 캐릭터는 `404 CHARACTER_NOT_FOUND`로 처리합니다.
- 요청한 캐릭터에 속하지 않거나 release에 없는 챕터는 `404 CHAPTER_NOT_FOUND`로 처리합니다.
- 콘텐츠가 한 번도 발행되지 않았으면 `503 CONTENT_NOT_PUBLISHED`를 반환합니다.
- release가 존재하지만 FK로 보장된 내부 관계를 해석할 수 없으면 숨기지 않고
  `500 CONTENT_RELEASE_INVALID`로 처리합니다.
- api-svc가 session 생성 중 chat-svc에 연결할 수 없으면 기존과 같이 재시도 가능한 `502`를
  반환합니다.
- 발행 검증 오류는 파일, Aggregate owner와 원인을 표시하고 DB를 변경하지 않습니다.
- 동일 owner와 revision에 다른 hash가 들어오면 immutable revision conflict로 발행 전체를
  거부합니다.

이 문서의 챕터 소유 관계 오류 `404` 결정은 2026년 8월 31일 UID 전환 설계의
`400 CHAPTER_NOT_IN_CHARACTER` 결정을 대체합니다.

## 11. Migration과 배포 전환

### 11.1 Baseline 재작성

기존 Alembic revision 0001부터 0020까지 뒤에 파괴적 전환 migration을 추가하지 않습니다.
첫 운영 배포 전이라는 조건을 사용하여 현재 runtime 최종 스키마와 이 문서의 content 최종
스키마를 생성하는 새 baseline으로 migration 이력을 합칩니다.

Git 이력에는 구형 migration이 남으므로 별도 archive 디렉터리를 만들지 않습니다. 새 DB가
구형 content 테이블을 먼저 만들었다가 삭제하는 경로도 남기지 않습니다.

### 11.2 전환 절차

1. chat-svc의 새 baseline, publisher, 조회와 run snapshot 코드를 완성합니다.
2. api-svc Admin 단건 catalog 동기화와 session UID 전달 계약이 그대로 통과하는지 검증합니다.
3. 개발·스테이징 chat-svc DB를 명시적으로 삭제하고 새 baseline으로 생성합니다.
4. 현재 Git 콘텐츠를 새 publisher로 한 번 발행합니다.
5. chat-svc를 배포하고 api-svc를 통한 원장 선택, session 생성과 대화 전체 smoke를 실행합니다.

실제 원격 DB 삭제, 서비스 중단과 배포는 구현 승인에 포함되지 않습니다. 대상 환경을 확인한
뒤 실행 직전에 사용자에게 별도 승인을 받아야 합니다.

## 12. 검증 전략

### 12.1 스키마와 migration

- 빈 PostgreSQL에서 새 baseline을 적용하여 전체 runtime·content 최종 스키마가 생성되어야 합니다.
- 기존 runtime 최종 스키마는 의도적으로 변경한 pin 부분을 제외하고 기존 head와 동등해야 합니다.
- 구형 content 테이블, registry, pointer와 범용 pin 테이블이 존재하지 않아야 합니다.
- 모든 FK, unique, check와 필수 인덱스를 실제 PostgreSQL에서 검증해야 합니다.

### 12.2 Publisher

- 유효한 현재 Git 트리를 발행하면 세 Aggregate와 release membership이 완전하게 생성되어야 합니다.
- 같은 head manifest를 다시 발행하면 새 release가 생기지 않아야 합니다.
- 콘텐츠 변경은 필요한 불변 버전만 추가하고 새 release를 생성해야 합니다.
- 과거 조합을 다시 발행하면 과거 행을 수정하지 않고 새 rollback release를 생성해야 합니다.
- 동일 revision의 hash 충돌, UUID 중복, 잘못된 참조와 schema 오류는 전체 transaction을
  rollback해야 합니다.
- 두 publisher가 동시에 실행되어도 release head와 이전 release 체인이 일관되어야 합니다.

### 12.3 조회 성능과 API

- 캐릭터 UID 단건 조회와 chapter membership 조회가 PK 또는 unique index를 사용해야 합니다.
- 캐릭터 목록 keyset pagination이 복합 인덱스를 사용하며 JSONB 전체 탐색을 하지 않아야 합니다.
- 충분한 fixture를 넣고 `EXPLAIN (ANALYZE, BUFFERS)`로 계획을 확인하되, 작은 fixture에서
  planner가 선택하는 구체적인 scan 이름을 취약한 단위 테스트로 고정하지 않습니다.
- cursor가 모든 페이지에서 중복과 누락 없이 동작해야 합니다.
- 페이지를 읽는 중 새 release를 발행해도 cursor가 시작 release를 유지해야 합니다.
- chat-svc의 내부 목록·상세 contract fixture가 새 응답과 일치해야 합니다.
- api-svc의 공개 목록과 iOS DTO가 변경되지 않았음을 기존 api-svc·iOS 테스트로 확인해야 합니다.
- api-svc Admin 단건 catalog 동기화가 chat-svc 상세 응답의 세 chapter UID를 계속 원장과 대조해야
  합니다.
- 발행 전 상태, 잘못된 cursor, 존재하지 않는 UID와 잘못된 소유 관계의 오류 계약을 검증해야 합니다.

### 12.4 Run 재현성과 prompt 동등성

- run 생성 뒤 head가 바뀌어도 기존 run이 같은 세 Aggregate version ID를 사용해야 합니다.
- rollback release 이후 생성한 run만 rollback된 version 조합을 사용해야 합니다.
- worker는 current head와 범용 pointer를 조회하지 않고 run snapshot만 사용해야 합니다.
- 현행 Git 콘텐츠에서 생성되는 dialogue, assessment와 final prompt wire를 전환 전 golden과
  비교하여 의미와 순서가 같아야 합니다.
- opening, message, assessment, SSE, finalize와 다음 챕터 진행의 기존 회귀 테스트가 통과해야 합니다.

### 12.5 End-to-end smoke

빈 DB 생성, baseline 적용, 콘텐츠 발행, api-svc 목록·상세 조회, session 생성, opening,
message, terminal SSE event와 finalize까지 한 흐름으로 확인합니다. 테스트가 끝날 때 구형 저장
경로가 호출되지 않았음을 함께 확인합니다.

## 13. 완료 조건

다음 조건을 모두 만족하면 전환이 완료됩니다.

1. 새 baseline이 구형 content와 pin 테이블을 만들지 않습니다.
2. active code에 범용 `(kind, revision)` DB 조회와 `PostgresContentSource`가 남지 않습니다.
3. 캐릭터 목록은 요약 cursor 응답을 사용하고 상세 요청에서만 챕터 메타데이터를 읽습니다.
4. 세션 생성은 한 release의 세 Aggregate 버전을 한 행으로 고정합니다.
5. worker는 pin된 version ID만 사용하고 새 발행이 기존 run을 바꾸지 않습니다.
6. publisher의 원자성, 멱등성, 불변성, 동시성 직렬화와 rollback release가 유지됩니다.
7. prompt golden, PostgreSQL 통합 테스트와 전체 서비스 smoke가 통과합니다.
8. api-svc가 전달한 원장 `character_uid`와 `chapter_uid`가 같은 release의 typed Aggregate로
   해석되며, api-svc와 iOS의 공개 계약에는 변경이 없습니다.

## 14. 기존 설계와의 관계

- 이 문서는 `docs/superpowers/specs/2026-08-19-content-document-vs-relational-design.md`의
  범용 `content_definitions` 서빙 결정과 `docs/deployment/chat-svc-schema.md`의 content 저장
  부분을 대체합니다.
- 2026년 8월 31일 UID 단일 정본 설계의 `characterUid`, `chapterUid`, 슬러그 비권위성,
  콜드 전환과 사용자 데이터 귀속 결정은 유지합니다.
- Quest v4, Persona v5와 현재 prompt authoring schema는 Git 저작 입력으로 유지합니다. 다만
  PostgreSQL에서는 더 이상 각각을 범용 kind 행으로 서빙하지 않습니다.
- runtime 장부, 상태 기계, lease, DB clock, append-only 이벤트와 SSE 관련 기존 설계는 이
  문서에서 명시적으로 변경한 run 콘텐츠 snapshot을 제외하고 유지합니다.
