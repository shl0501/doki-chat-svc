# 캐릭터·챕터 UID 단일 정본 전환 설계

- 상태: 구현 완료. 부분 대체됨(2026-09-07 인덱스 감사) → `2026-09-01-aggregate-content-storage-cutover-design.md` §10(`400 CHAPTER_NOT_IN_CHARACTER` → `404`).
- 작성일은 2026년 8월 31일입니다.
- 변경 분류는 서비스 경계와 저장 키를 함께 바꾸는 아키텍처 변경입니다.
- 적용 저장소는 `relationship-quest-chat`(chat-svc), `backend-deprecated`(api-svc),
  `backoffice`의 계약 문서입니다.
- 기존 chat-svc 플레이스루와 세션 데이터는 보존하지 않습니다.

## 1. 배경

api-svc 원장은 이미 `character.character_uid`와
`character_chapter.chapter_uid`를 발급합니다. chat-svc의 Quest v3도 이 값을 사본으로
포함하고 카탈로그로 제공합니다. 그러나 실제 런타임 경계와 저장소는 여전히 다음 문자열을
정체성으로 사용합니다.

- api-svc는 `character.chat_character_id` 슬러그로 chat-svc를 호출합니다.
- chat-svc의 Quest 포인터는 `characterId` 슬러그로 조회됩니다.
- `runtime.quest_playthroughs.character_id`와 `runtime.chapter_runs.chapter_id`는 문자열
  ID를 저장합니다.
- journey와 session API는 `characterId`와 `chapterId`를 받습니다.

이 상태에서는 슬러그를 바꾸면 같은 캐릭터가 다른 캐릭터처럼 취급될 수 있습니다. UID가
원장의 안정 정체성이라는 설계와 실제 런타임 키가 일치하지도 않습니다.

## 2. 목표

캐릭터와 챕터의 정체성을 다음 규칙으로 단일화합니다.

1. `characterUid`와 `chapterUid`는 변경할 수 없는 유일한 정본입니다.
2. 캐릭터와 챕터 슬러그는 필요할 때 사람이 읽을 수 있도록 제공하는 선택적 메타데이터입니다.
3. 서비스 간 API, 콘텐츠 포인터, 플레이스루, 세션, 관계 상태와 캐시는 UID만 사용합니다.
4. 슬러그가 누락·중복·변경되어도 동일한 UID의 발행, 활성화, 사용자 관계와 콘텐츠
   소유권은 바뀌지 않습니다.
5. api-svc는 chat-svc의 슬러그를 원장 연결 키로 저장하지 않습니다.

## 3. 비목표

- 기존 chat-svc 플레이스루, run, 대화 이벤트와 관계 상태를 이관하지 않습니다.
- 구·신 API를 동시에 운영하지 않으며 슬러그 입력의 호환 경로를 만들지 않습니다.
- `X-User-Id`와 내부 서비스 인증 토큰의 역할은 바꾸지 않습니다.
- api-svc의 회원, 미디어, 로컬 대화방처럼 이번 정체성 전환과 무관한 데이터는 삭제하지
  않습니다.
- `runId`, turn ID, 콘텐츠 revision ID와 음성 `voiceSet`의 의미는 바꾸지 않습니다.

## 4. 선택한 방식

UID 전용 스키마와 API로 콜드 전환합니다. chat-svc의 기존 런타임 데이터는 삭제하고,
활성 콘텐츠를 UID 기반 신규 Quest 스키마로 다시 발행합니다. api-svc와 chat-svc는 같은
유지보수 시간에 새 계약으로 전환합니다.

다음 방식은 사용하지 않습니다.

- 기존 `characterId`와 `chapterId` 필드에 UUID 문자열을 넣는 방식은 이름과 의미가
  달라지므로 사용하지 않습니다.
- UID를 받은 뒤 슬러그로 변환하여 기존 저장 키를 사용하는 방식은 슬러그가 계속 실제
  정체성으로 남으므로 사용하지 않습니다.
- UID와 슬러그를 함께 읽고 쓰는 방식은 데이터 이관 요구가 없으므로 사용하지 않습니다.

## 5. 정체성 모델

| 대상 | 정본 | 비권위 메타데이터 | 허용되는 정본 사용처 |
|---|---|---|---|
| 캐릭터 | `characterUid` | 선택적 `characterSlug` | 서비스 API, Quest 포인터, 플레이스루, 관계 상태, 캐시 |
| 챕터 | `chapterUid` | 선택적 `chapterSlug` | 서비스 API, chapter 포인터, run, 콘텐츠 pin, 캐시 |
| api-svc 로컬 행 | 숫자 `character.id` | `handle` | api-svc 내부 FK와 공개 제품 라우팅만 사용합니다. |

UID는 RFC 4122 소문자 하이픈 문자열로 JSON에 직렬화합니다. Python 도메인은
`uuid.UUID`로 검증·전달하고 PostgreSQL은 `uuid` 타입으로 저장합니다. 콘텐츠 JSON과 HTTP
경계에서만 문자열 표현을 사용합니다. 슬러그는 누락되거나 중복되어도 콘텐츠 발행,
활성화, 조회, 정렬, 검색, 세션 생성과 대화 진행을 막거나 바꾸지 않습니다. 슬러그는 FK,
소유권 검사, idempotency material, 서비스 간 필수 입력, runtime cache key, prompt 입력 또는
분기 조건에 사용하지 않습니다. 문자열로 제공된 슬러그에는 빈 값, 길이, 문자 집합과 형태를
검증하는 규칙을 적용하지 않습니다.

## 6. chat-svc 콘텐츠 모델

### 6.1 신규 Quest 스키마

새 활성 콘텐츠는 `character-quest-v4`를 사용합니다. v4의 정체성과 선택적 메타데이터 필드는
다음과 같습니다.

```json
{
  "schemaVersion": "character-quest-v4",
  "characterUid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
  "characterSlug": "han-somin",
  "chapters": [
    {
      "chapterUid": "495aea8d-fd46-474b-a1b3-62d718020e03",
      "chapterSlug": "han-somin-first-meeting-cafe",
      "chapterRevision": "..."
    }
  ]
}
```

v4에서는 캐릭터 UID와 각 챕터 UID만 필수입니다. `characterSlug`와 `chapterSlug`는
선택적 nullable 메타데이터이며, 누락과 중복을 모두 허용합니다. 캐릭터 UID와 챕터 UID는
전체 발행 카탈로그에서 중복될 수 없습니다. 슬러그만 변경한 새 revision을 발행해도 같은
UID의 사용자 상태, 콘텐츠 선택, prompt, cache key와 API 결과 순서는 달라지지 않습니다.

기존 v1부터 v3까지의 Git revision은 이력으로 남길 수 있습니다. 다만 활성 release와
pointer는 v4만 가리키며, 신규 runtime run은 구 스키마로 열 수 없습니다.

### 6.2 콘텐츠 포인터

- `quest` 포인터의 키는 `characterUid`입니다.
- chapter 정의, chapter asset과 그 밖의 챕터별 pointer 키는 `chapterUid`입니다.
- revision 키와 release pin은 현재 불변 의미를 유지합니다.
- 카탈로그의 명시적 `display.order`가 같거나 없으면 `characterUid`로 정렬합니다. 슬러그는
  정렬, 필터와 검색에 사용하지 않습니다.
- 응답에는 선택적 메타데이터로 슬러그를 포함할 수 있지만, 값이 없으면 `null`을 반환합니다.

## 7. chat-svc 런타임 저장소

기존 런타임 행을 삭제한 뒤 다음 UID 컬럼으로 스키마를 전환합니다.

- `runtime.quest_playthroughs.character_id`는 제거하고
  `character_uid uuid NOT NULL`을 사용합니다.
- `runtime.chapter_runs.chapter_id`는 제거하고 `chapter_uid uuid NOT NULL`을 사용합니다.
- `(user_id, character_uid)`를 사용하는 활동 조회와 활성 플레이스루 유일성 제약을 다시
  생성합니다.
- repository, in-memory adapter와 도메인 모델의 `character_id`, `chapter_id` 정체성 필드는
  각각 `character_uid`, `chapter_uid`로 바꿉니다.
- carryover 소유권, idempotency material, pipeline cache와 journey projection도 UID를
  사용합니다.

run ID와 playthrough ID는 기존의 opaque 문자열 형식을 유지합니다. run을 생성한 뒤의 메시지,
opening, event replay와 finalize API는 run ID로 소유권을 확인하므로 경로를 변경하지 않습니다.

## 8. chat-svc API 계약

슬러그 기반 캐릭터·챕터 입력을 제거하고 다음 UID 계약을 사용합니다.

```text
GET  /v1/characters/{characterUid}
GET  /v1/me/characters/{characterUid}/journey
POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session
GET  /v1/carryover-options?characterUid={uid}&chapterUid={uid}
POST /v1/runs
     {"characterUid": "...", "chapterUid": "...", ...}
```

카탈로그, journey와 session 응답은 `characterUid`, nullable `characterSlug`, `chapterUid`,
nullable `chapterSlug`를 함께 제공합니다. UID는 정체성이고 슬러그는 비권위 메타데이터입니다.
run ID만 필요한 후속 스트리밍 응답에는 캐릭터·챕터 필드를 반복하지 않습니다. active API는
정체성 필드로 `characterId`와 `chapterId`를 반환하지 않습니다.

run ID 기반 API와 `X-User-Id`, `X-RQC-Internal-Token`, `Idempotency-Key` 계약은 그대로
유지합니다.

## 9. api-svc 원장과 Admin

### 9.1 저장 모델

- `character.character_uid`는 현재와 같이 non-null unique UUID로 유지합니다.
- `character.chat_character_id`와 유일성 제약을 제거합니다.
- `character_chapter.chapter_uid`는 현재와 같이 non-null unique UUID로 유지합니다.
- `character_chapter.chat_chapter_id`는 `chapter_slug`로 이름을 바꾸고 동기화된 표시용
  별칭으로만 사용합니다.
- `chapter_slug`는 길이 제한이 없는 nullable text이며 unique constraint와 index를 갖지
  않습니다. 누락, 빈 문자열, 중복과 길이는 `chat-ready`와 활성화를 막지 않습니다.
- api-svc의 숫자 `character.id`와 `character_chapter.character_id` FK는 api-svc 내부에서만
  유지합니다.

대화 위임 가능 여부는 `chat_character_id IS NOT NULL`로 판단하지 않습니다. 정확히 세 개의
chapter slot이 성공적으로 catalog와 동기화되어 UID, title, goal, turn limit과 동기화 시각을
가진 상태를 `chat-ready`로 판단합니다. chapter revision도 동기화 완료 증거로 요구합니다.
nullable `chapter_slug`는 이 계산에서 제외하며 별도의 슬러그 매핑 상태는 두지 않습니다.

### 9.2 Admin 계약

- 캐릭터 생성은 `characterUid` 하나와 `chapterUid` 세 개를 원장에서 발급합니다.
- Admin 생성·수정 요청에서 `chatCharacterId`를 제거합니다.
- Admin 목록과 단건 응답에서 `chatCharacterId`를 제거합니다.
- chapter 동기화와 활성화는 원장의 `characterUid`로 chat-svc catalog를 조회합니다.
- catalog의 캐릭터 UID와 세 chapter UID가 원장과 정확히 같을 때만 한 transaction으로
  사본 메타데이터와 활성 상태를 갱신합니다.
- 불일치, 누락 또는 chat-svc 오류가 발생하면 transaction 전체를 롤백합니다.

`backoffice/docs/contracts/character-apis.md`와 캐릭터 온보딩 runbook은 슬러그 연결 단계를
삭제하고 UID 발급, 콘텐츠 저작, UID 동기화, 활성화 순서로 갱신합니다.

## 10. api-svc 런타임 호출

사용자가 api-svc의 기존 공개 캐릭터 경로를 호출하면 api-svc는 로컬 숫자 ID나 handle로
로컬 원장 행을 찾습니다. 그 뒤 chat-svc 호출에는 해당 행의 `character_uid`만 사용합니다.

```text
앱 JWT
  -> api-svc가 member_id와 로컬 character 행을 해석합니다.
  -> api-svc가 X-User-Id, 내부 토큰, characterUid를 chat-svc에 보냅니다.
  -> chat-svc가 user_id × characterUid journey를 직접 조회합니다.
  -> chapterUid로 run을 열고 runId를 반환합니다.
```

api-svc의 journey 조회, active run 조회, 새 통화 reset, 일반 대화 run 확보와 SSE opening
준비 함수는 슬러그 인자를 받지 않습니다. catalog 동기화가 끝나지 않은 캐릭터는 기존 로컬
LLM 경로를 유지합니다. chat-ready 캐릭터의 신규 run 생성 중 chat-svc가 실패하면 재시도
가능한 `502`를 반환합니다. 관계 단계 읽기는 현재 로컬 mirror 폴백을 유지하지만, 어떤
경우에도 슬러그 조회로 재시도하지 않습니다.

## 11. 다른 서비스 경계

chat-svc가 voice-service에 보내는 TTS 발화는 음성 선택에 이미 run에 pin된 `set`을
사용합니다. 추적용 캐릭터 필드는 슬러그 `character_id` 대신 `character_uid`를 보냅니다.
voice-service는 이 부가 필드를 라우팅에 사용하지 않으며, 실제 음성 선택은 계속 `set`으로
수행합니다. streaming-gateway 경계에는 캐릭터나 챕터 식별자가 없으므로 변경하지 않습니다.

## 12. 사용자별 데이터 귀속

UID 전환 뒤 사용자별 데이터는 다음 기준으로 귀속됩니다.

| 데이터 | 귀속 키와 정본 |
|---|---|
| 대화 로그 | api-svc의 로컬 회원·방 FK와 chat-svc의 `runId`가 소유하며, run은 UID 기반 플레이스루에 속합니다. |
| 대화한 캐릭터 | `user_id × characterUid`로 식별합니다. |
| 활성 세션 | `user_id × characterUid`의 활성 플레이스루와 그 안의 `chapterUid` run으로 식별합니다. |
| 여자친구인 캐릭터 | `user_id × characterUid` journey의 완료 상태와 관계 단계가 정본입니다. |

`X-User-Id`는 api-svc가 앱 토큰에서 확인한 회원 ID를 chat-svc에 전달하는 신뢰 헤더입니다.
이 값은 토큰이 아니며 이번 변경에서도 의미가 달라지지 않습니다.

## 13. 오류 처리

- 형식이 잘못된 UID는 `422`로 거부합니다.
- 발행되지 않은 `characterUid`는 `404 CHARACTER_NOT_FOUND`로 처리합니다.
- 캐릭터에 속하지 않은 `chapterUid`는 `400 CHAPTER_NOT_IN_CHARACTER`로 처리합니다.
- UID 누락과 중복은 콘텐츠 검증·발행 단계에서 차단합니다.
- 슬러그 누락과 중복은 허용하며 콘텐츠 검증·발행·활성화 오류로 처리하지 않습니다.
- api-svc 원장과 chat-svc catalog의 UID가 다르면 Admin 동기화와 활성화를 `422`로
  거부하고 transaction을 롤백합니다.
- Admin이 chat-svc catalog를 확인할 수 없으면 `503`으로 실패합니다.
- 신규 세션 생성 중 chat-svc에 연결할 수 없으면 api-svc는 재시도 가능한 `502`를
  반환합니다.
- 실패 시 슬러그 입력, 구 API 또는 UID에서 슬러그로 변환하는 경로로 대체하지 않습니다.

## 14. 데이터 초기화와 배포

전환은 유지보수 시간에 다음 순서로 수행합니다.

1. 신규 대화, 세션 생성과 콘텐츠 발행을 중단합니다.
2. chat-svc의 runtime 플레이스루·run·turn·이벤트 데이터를 삭제합니다.
3. UID 기반 runtime migration과 chat-svc 코드를 배포합니다.
4. 원장 UID가 포함된 Quest v4 콘텐츠와 UID pointer를 발행합니다.
5. api-svc에서 슬러그 원장 필드를 제거하는 migration과 UID 호출 코드를 배포합니다.
6. backoffice 계약 문서와 온보딩 절차를 새 Admin 흐름에 맞춥니다.
7. 모든 활성 캐릭터의 character UID와 chapter UID를 대조하여 catalog를 동기화합니다.
8. 실제 사용자 헤더로 journey 조회, session 생성, message/opening 스트리밍과 finalize를
   확인합니다.
9. 모든 검증이 통과한 뒤 트래픽을 다시 엽니다.

회원, 미디어와 api-svc의 다른 제품 데이터는 삭제하지 않습니다. 롤백할 때도 chat-svc의
기존 사용자 데이터를 복원하지 않습니다. 이전 코드와 스키마로 다시 구성하거나 수정된 UID
버전을 재배포하며, 슬러그 호환 계층은 만들지 않습니다.

실제 원격 서비스 중단, DB 삭제, image 발행과 배포 실행은 구현 자체와 별도의 파괴적 작업입니다.
이 작업들은 실행 직전에 대상 환경과 명령을 제시하고 사용자 승인을 다시 받아야 합니다.

## 15. 검증

### 15.1 chat-svc 자동 검증

- Quest v4가 UID와 선택적 메타데이터를 구분하여 파싱하고 UID 누락·중복만 거부해야 합니다.
- 슬러그 누락·중복·변경이 발행 가능 여부, catalog 순서, prompt, journey와 관계 상태를
  바꾸지 않아야 합니다.
- character와 chapter 콘텐츠 pointer가 UID로만 조회되어야 합니다.
- PostgreSQL과 in-memory repository가 `character_uid`, `chapter_uid`를 사용해야 합니다.
- journey, session, carryover와 direct run 생성 API가 UID만 받아야 합니다.
- 슬러그를 변경해도 같은 UID를 가진 관계 상태가 달라지지 않아야 합니다.
- 슬러그 입력을 정체성 위치에 보내면 요청이 거부되어야 합니다.
- 기존 message, opening, event replay, assessment와 finalize 회귀 테스트가 통과해야 합니다.
- 실제 PostgreSQL migration 테스트와 `uv run pytest -q` 전체 테스트가 통과해야 합니다.

### 15.2 api-svc 자동 검증

- migration 이후 `character.chat_character_id`가 없어야 합니다.
- Admin 생성·수정·응답 계약에 `chatCharacterId`가 없어야 합니다.
- Admin sync와 activation이 원장 UID로 catalog를 조회하고 UID 불일치 시 전체 롤백해야
  합니다.
- 대화, 관계, 통화와 SSE 경로가 chat-svc에 UID만 전달해야 합니다.
- 세 chapter slot의 동기화 완료 여부가 `chat-ready` 판단을 결정해야 합니다.
- seed의 캐릭터·챕터 UID 집합이 chat-svc 활성 Quest의 UID 집합과 정확히 같아야 합니다.
- PostgreSQL migration·seed 회귀 테스트와 `uv run pytest -q` 전체 테스트가 통과해야
  합니다.

### 15.3 배포 후 스모크

- 활성 캐릭터 catalog가 원장과 같은 `characterUid`와 세 `chapterUid`를 반환해야 합니다.
- 같은 사용자와 캐릭터 UID로 journey를 두 번 조회했을 때 같은 진행 상태를 반환해야 합니다.
- 첫 chapter UID로 session을 열고 message와 opening이 terminal SSE 이벤트까지 도달해야
  합니다.
- finalize 뒤 다음 chapter UID가 열리고 최종 chapter 통과 뒤 관계 완료 상태가 보여야 합니다.
- TTS가 구성된 캐릭터는 UID 추적 필드와 pin된 voice set으로 발화를 접수해야 합니다.

## 16. 완료 조건

다음 조건을 모두 만족하면 전환이 완료됩니다.

1. api-svc active code와 Admin 계약에서 `chat_character_id`와 `chatCharacterId`가 제거됩니다.
2. chat-svc active API와 runtime 도메인에 정체성 의미의 `characterId`, `chapterId`,
   `character_id`, `chapter_id`가 남지 않습니다.
3. active 콘텐츠 pointer와 runtime DB가 UID를 사용합니다.
4. 슬러그 누락·중복·변경이 발행, 활성화, 조회, 정렬, prompt, 사용자 journey, 관계 상태,
   캐시 소유권을 바꾸지 않습니다.
5. 두 저장소의 전체 테스트와 실제 PostgreSQL migration 테스트가 통과합니다.
6. 콜드 배포 후 catalog, session, streaming, finalize와 관계 완료 스모크가 통과합니다.
