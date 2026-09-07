# 캐릭터 팩·단건 카탈로그·왕다경 전용 챕터 설계

- 대체됨(2026-09-07 인덱스 감사): 부분 → `2026-08-27-pdf-canonical-five-character-pack-design.md`(캐릭터·10턴·settlement-only), `2026-09-03-park-sera-free-video-call-design.md`·`2026-09-04-active-character-r5-reauthoring-design.md`('정확히 3챕터' → 3+FREE_CHAT). 단건 카탈로그 API는 현행. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-15
- 상태: APPROVED — 2026-08-15 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-15-character-pack-catalog.md`
- 선행:
  `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`,
  `docs/superpowers/specs/2026-08-13-content-schema-v2-design.md`,
  `docs/superpowers/specs/2026-08-15-chapter-opening-line-design.md`
- 저작 골격: `docs/character-authoring/r5-templates/`,
  기존 `chapter-definition-v1` / `activity-v1` / `chapter_asset`

## 1. 목표

서비스 단위는 **캐릭터 팩**이다. 캐릭터 1명 = 발행된 quest 1개 = 챕터 정확히 3개.
`chapterId`는 캐릭터 소유다. 한서윤 카페·뮤지컬·야장이 전 캐릭 기본값이 아니다.

준비 프로브와 대화하기 API는 한서윤·전체 목록을 서비스로 취급하지 않는다.

한 줄: 프로필에서 왕다경으로 들어오면 왕다경 챕터 3장만 해석되고, `/ready`는
그 해석을 대신하지 않으며, 그 3장은 뮤지컬이 아니다.

## 2. 범위

### 포함

- 팩 불변식: 퀘스트 챕터 정확히 3개, 발행 카탈로그에서 `chapterId` 전역 유일.
- `/ready`를 오케스트레이션 프로브로 되돌림. `han-seoyun` 하드코딩 삭제.
- `GET /v1/characters/{characterId}` 단건 카탈로그. 대화하기(챕터 3장)의 정본.
- v2 생성·재수화에서 `module_registry`가 새 `chapterId`의 게이트가 되지 않게 닫기.
- `GET /v1/carryover-options`의 `characterId` 기본값 제거.
- `ObjectiveActivity.PHOTO` / `TopicActivity.PHOTO`와 `photo-v1` 활동.
- 왕다경 전용 챕터 3개(편의점 / 포토부스 / 포차)와 quest-v3 pointer 이동.
- 계약 문서와 POC 웹이 공유 3 ID 유니온에 묶여 왕다경 새 ID를 버리는 부분 수정.

### 제외

- 스카폴드 CLI.
- 한서윤 `chapterId` 변경, 한서윤 장면·활동 변경.
- 저장된 run의 `chapter_id` 컬럼 UPDATE, 옛 ID 별칭 맵.
- `module_registry` 삭제. 한서윤 3 ID는 평가·v1 폴백으로 유지.
- 새 `TerminalActionType` / 새 라우터 코드. 2챕터 beat(`SHOW_BEGINS` 복제) 없음.
- 왕다경 Golden / live 스윕.
- 오프닝 TTS. 발행된 definition에 `openingLine` 필드 추가.
- `GET /v1/characters` 전체 목록 삭제(비권장으로 문서화만).
- 챕터 7슬롯·페르소나·프로필을 SQL 컬럼/테이블로 분해하는 것.
- 프로필을 페르소나 델타로 재저작하는 것.
- 콘텐츠 어드민 서버, 초안 테이블, 폼 편집 API.

## 3. 제품 모델

```text
character profile (플랫폼)
  → 대화하기(characterId 확정)
  → GET /v1/characters/{characterId}     # 발행 팩, 챕터 3장
  → GET /v1/me/characters/{id}/journey   # 잠금·진행만
  → POST .../chapters/{chapterId}/session
```

퀘스트는 그 캐릭터의 묶음이다. `chapters[]` 배열 순서가 선행 체인이다
(`chapters[i]`의 선행은 `chapters[0..i-1]`).

모든 캐릭터 팩의 챕터는 **같은 세 단계**다. 예외 없음.

| 슬롯 | 제품 이름 | 스테이지 | 터미널 타입 |
|---|---|---|---|
| 1 | 친해지기 | STRANGER → ACQUAINTANCE | `USER_PROPOSE_ACTIVITY` |
| 2 | 썸타기 | ACQUAINTANCE → FLIRTING | `USER_CONFIRM_MUTUAL_INTEREST` |
| 3 | 고백하기 | FLIRTING → DATING | `USER_CONFESS` |

새 팩의 카탈로그 `title`/`goal`은 이 세 이름이다. 장소·활동·비트는 캐릭터
definition이 소유한다. 한서윤 카페/뮤지컬이 전 캐릭 기본 장면이 아니다.
이미 발행된 한서윤 definition 문구는 제자리 수정하지 않는다.

`chapterId`는 전 카탈로그에서 유일하다. 한서윤은 기존 ID를 **본명**으로 유지한다.

| 캐릭터 | 챕터 ID |
|---|---|
| 한서윤 | `FIRST_MEETING_CAFE`, `FIRST_DATE_MUSICAL`, `SOME_DATE_YAJANG` |
| 왕다경 | `WANG_FIRST_MEETING_NIGHT_STORE`, `WANG_FIRST_DATE_PHOTO_BOOTH`, `WANG_SOME_DATE_POJANG` |

다른 캐릭터가 `FIRST_MEETING_CAFE`를 쓰면 publish가 실패한다.

## 4. 콘텐츠 알갱이와 어드민 경계

chat-svc의 서빙 정본은 **kind 하나 = 불변 revision 문서 한 행**이다.
`content_definitions(kind, revision, content, content_hash)`.

한 팩의 문서:

| kind | 장수 | 역할 |
|---|---|---|
| `persona` | 1 | 캐릭터가 누구인가 |
| `relationship_profile` | 3 | 이 챕터에서 얼마나 열고 어떤 루프인가 |
| `chapter_definition` | 3 | 7슬롯 계약(장면·터미널·게이트 등) |
| `chapter_asset` | 3 | 장면 사실 |
| `quest` | 1 | 위 묶음과 순서 |

챕터마다 달라지는 말투·공개 상한은 페르소나 컬럼이 아니라 **프로필 문서**다.
7슬롯은 `chapter_definition` JSON의 고정 키이지 별도 테이블이 아니다.

배포 런타임은 git `data/`를 읽지 않는다. `publish`가 위 행을 쓰고, 단건
카탈로그·세션·재수화는 그 행(그리고 run pin)을 당긴다.

이후 어드민 서버가 생겨도 역할은 나뉜다. 어드민은 초안·폼·한 칸 수정을
자기 저장소에서 하고, publish가 새 revision 문서를 이 테이블에 쓴다.
chat-svc는 초안을 소유하지 않고, 발행 문서를 컬럼으로 미리 쪼개 두지 않는다.

## 5. `/ready`

역할: 이 레플리카에 트래픽을 붙일 수 있는가. 제품 카탈로그가 아니다.
인증 우회. LLM 호출 없음.

`/ready`는 배포 프로브다. **git `data/`와 `FileContentSource`를 읽지 않는다.**
엔진이 없으면(무DB 로컬) 이미 1번에서 503이다.

검사:

1. DB 저장소가 구성되어 있고 연결된다 (`SELECT 1`).
2. `alembic_version` == 애플리케이션 head.
3. `content_pointers`에 ACTIVE `quest`가 **하나 이상** 있다. 기동 스냅샷이
   아니다. 캐릭터·챕터 definition 본문을 풀지 않는다.
4. 모델 키: `content_definitions`에서 `kind = 'model_config'`인 행의
   `apiKeyEnv`가 환경에 있다. `resolve_quest_chapter`를 호출하지 않는다.
   캐릭터 이름과 무관하다. `data/models`를 스캔하지 않는다.

삭제: `pointer_with_release("quest", "han-seoyun")`.

실패: `503 NOT_READY`, 내부 이유 비공개. `/live`는 프로세스만.

팩 불변식(정확히 3, ID 유일, definition 일치)은 **`publish`가 검사**한다.
`/ready`가 왕다경 3장을 검수하지 않는다.

카탈로그 로드 전제: 프로세스 기동 때 목록을 들고 있지 않는다. pointer는 요청마다
읽고, 불변 definition 본문만 `(kind, revision)` 캐시한다. publish 후 재시작 없이
새 팩이 단건 카탈로그에 나타난다. 진행 중 run은 pin만 본다.

## 6. 단건 카탈로그

### `GET /v1/characters/{characterId}`

프로필 → 대화하기의 정본. 그 캐릭 quest pointer와 챕터 3장만 해석한다.

```json
{
  "characterId": "wang-dagyeong",
  "name": "왕다경",
  "tagline": "겁 없고 직설적인 객실 방역원",
  "chapters": [
    {
      "chapterId": "WANG_FIRST_MEETING_NIGHT_STORE",
      "number": 1,
      "title": "친해지기",
      "goal": "대화를 나누고 다음 만남을 신청해 수락받는다",
      "turnLimit": 15,
      "entryStage": "STRANGER",
      "kernelReady": true
    }
  ]
}
```

필드 의미는 전체 목록 항목 하나와 같다. `number`는 quest 배열 1-기반 인덱스.

오류:

- 없는 `characterId` / 비활성 pointer: `404 CHARACTER_NOT_FOUND`
- 이 팩만 해석 실패: `500 CATALOG_UNRESOLVABLE`
- 다른 캐릭 팩은 이 요청에서 열지 않는다

`GET /v1/me/characters/{characterId}/journey`는 잠금·진행만 유지한다.
제목·목표는 단건 카탈로그다.

`GET /v1/characters` 전체 목록은 남긴다. 챕터 선택 계약이 아니다.
한 캐릭이 깨지면 목록 전체가 `CATALOG_UNRESOLVABLE`일 수 있다. 문서에
비권장으로 적는다. 대화하기는 단건 path를 쓴다.

POC 웹: `chapterId`를
`FIRST_MEETING_CAFE | FIRST_DATE_MUSICAL | SOME_DATE_YAJANG` 유니온으로
좁혀 모르는 ID를 버린다. 단건 응답의 `chapterId`는 서버 문자열이다.
그 필터를 풀어 왕다경 3장이 카드로 보이게 한다.

## 7. v2 런타임 — 모듈은 폴백

서빙 생성은 이미 `chapter_definition.to_contract()`를 쓴다. 남은 게이트만 닫는다.

**생성.** v2 바인딩(`chapterRevision` 있음)은 계약·초기상태·표시를 definition에서
읽는다. 오프닝은 모듈이 있으면 `opening_line`, 없으면 `CHAPTER_OPENING_LINE`.
`create()`가 `chapter_module(chapter_id)`를 필수 호출하지 않는다.
발행된 definition revision에 필드를 추가하지 않는다.

**재수화.** run pin에 `chapter_definition`이 있으면 그 revision으로 계약·초기상태를
만든다. `snapshot_from_rows`와 파이프라인 팩토리는 모듈을 부르지 않는다.
pin이 없는 v1·평가만 모듈 폴백.

**선행.** 서빙은 `quest.predecessors()`만 쓴다.
`_REQUIRED_PREDECESSOR_CHAPTER_IDS`와 `ChapterProgressionStore`는 평가·한서윤
레거시 전용이다. 왕다경 ID를 여기에 추가하지 않는다.

**publish.** v2 퀘스트는 definition이 있으면 모듈 없이 통과. 추가로:

- `len(chapters) == 3`이 아니면 전체 중단
- 이번 트리에서 발행되는 퀘스트들 사이 `chapterId` 중복이면 전체 중단
- definition.`chapterId`와 바인딩.`chapterId` 불일치면 중단 (이미 있음)

**모듈 레지스트리.** 한서윤 3 ID 유지. 왕다경 3 ID는 등록하지 않는다.

## 8. 왕다경 팩

기존 `wang-dagyeong-quest-v2`와 프로필 r1은 제자리 수정하지 않는다.
pointer만 새 revision으로 옮긴다.

### 8.1 활동 `PHOTO`

뮤지컬이 아니다. `data/activities/photo-v1.json`:

- `activityId`: `PHOTO`
- `displayName`: 즉석사진
- `aliases`: 즉석사진, 사진 부스, 사진, 포토
- `participationTerms` / `invitationEndings`: 활동 초대 라우터가 읽는 한국어 토큰
  (예: 같이/함께, `찍으러 갈래요` / `찍자` 계열). 정규식은 definition에 넣지 않는다.

커널 틈(새 터미널 타입 아님):

- `ObjectiveActivity.PHOTO`
- `TopicActivity.PHOTO`
- `FinalProposalRouter`는 이미 `ActivityDefinition`을 읽는다.
  `ObjectiveActivity(activity_id)`가 `PHOTO`를 받도록 열면 된다.

1챕터 `prerequisiteKind`는 `null`이다. 뮤지컬 취향 공개를 다경에게 요구하지 않는다.
`TopicEventCandidate.derived_key`의 뮤지컬 전용 분기는 이번 팩이 쓰지 않는다.
일반화하지 않는다.

### 8.2 챕터 세 장

저작 방법: 한서윤 definition/asset JSON 골격과 왕다경 기존 프로필 r1을 **새 파일**로
복사한 뒤 장면·ID만 교체. `docs/character-authoring/r5-templates`의 exact-field
규약을 지킨다. placeholder(`[교체 필수]`, `replace_`, `authoring-template`)는 0개.

| 슬롯 | chapterId | 제품 이름 (`title`) | 장면 | `goal` | 터미널 |
|---|---|---|---|---|---|
| 1 | `WANG_FIRST_MEETING_NIGHT_STORE` | 친해지기 | 충주 연수동 심야 편의점 | 대화를 나누고 다음 만남을 신청해 수락받는다 | `USER_PROPOSE_ACTIVITY` / `PHOTO` |
| 2 | `WANG_FIRST_DATE_PHOTO_BOOTH` | 썸타기 | 충주 시내 즉석사진 부스 | 상호 호감을 확인하고 썸으로 진입한다 | `USER_CONFIRM_MUTUAL_INTEREST` |
| 3 | `WANG_SOME_DATE_POJANG` | 고백하기 | 연수동 골목 포장마차 | 고백으로 연인 관계를 확정한다 | `USER_CONFESS` |

공통:

- `turnLimit` 15, `kernelReady` true
- 2챕터 `beats`: `[]`. `SHOW_BEGINS`와 작품 후보 없음
- 3챕터 취기 규칙은 기존 야장 번들과 같다(약한 취기, 강권 없음)
- 오프닝 문구는 모듈 없는 경로의 `CHAPTER_OPENING_LINE`
- 정산 규칙·메트릭 버전은 슬롯별 한서윤 값을 재사용한다(새 정산 규칙 없음)
- 1챕터 completion: `USER/PROPOSE:PHOTO`,
  `CHARACTER/ACCEPT_WITH_CONDITION:PHOTO`, `NEXT_DATE_CONFIRMED:PHOTO`
- 2·3챕터 completion은 한서윤과 같은 상호호감·고백 이벤트 문자열
- 1챕터 `meetingContexts`는 `ARRANGED_INTRODUCTION` / `CHANCE_ENCOUNTER`
  (편의점 장면 문장). 2·3은 빈 객체

프롬프트 번들 revision 이름:

- `wang-first-meeting-night-store-r1`
- `wang-first-date-photo-booth-r1`
- `wang-some-date-pojang-r1`

프롬프트 번들 3종은 장면 문장이 박혀 있으므로 **새 revision**으로 복제한다.
카페/뮤지컬/야장·`PREFERENCE_DISCLOSED/MUSICAL` 문장을 편의점/포토부스/포차와
이 챕터의 topic 규칙으로 바꾼다. 한서윤 번들 파일은 그대로 둔다.

관계 프로필 3개는 새 revision. `chapterId`를 위 ID로 바꾸고, 루프 문장은 기존
왕다경 r1(자세·체면)을 유지한 채 장면만 모순 없게 손본다.

에셋은 `assets.chapter_id == binding.chapter_id`라 한서윤 에셋을 공유하지 않는다.
왕다경 전용 asset revision 3개.

quest: `wang-dagyeong-quest-v3`, `character-quest-v2` 스키마, 위 3 바인딩.
`data/pointers`의 `wang-dagyeong` quest pointer를 v3로 옮긴다.

한서윤 quest-v2와 공유 3 ID는 변경 없음.

### 8.3 기존 왕다경 run

DB `chapter_id`를 고치지 않는다. 옛 행은 pin으로 재수화한다.

카탈로그·새 세션은 새 ID만 본다. 왕다경 + `FIRST_MEETING_CAFE` 생성은
`400` (퀘스트에 없음).

이미 공유 ID로 PASS한 왕다경 플레이스루는 새 2·3챕터와 ID가 맞지 않는다.
별칭 없이 이어가기 대상이 아니다. 새 여정으로 시작하면 된다.

## 9. 오류와 기본값

| 상황 | 응답 |
|---|---|
| `/ready` 의존성 실패 | `503 NOT_READY` |
| 단건 카탈로그, 없는 캐릭 | `404 CHARACTER_NOT_FOUND` |
| 단건 카탈로그, 이 팩 해석 실패 | `500 CATALOG_UNRESOLVABLE` |
| 퀘스트에 없는 chapterId | `400` |
| `carryover-options`에 `characterId` 없음/공백 | `422` |
| publish 팩 불변식 위반 | 전체 중단, DB 기록 없음 |

공개 경로에 `characterId` 기본값 `han-seoyun`을 두지 않는다.

## 10. 테스트

- `/ready`가 `han-seoyun`을 부르지 않고 `data/`를 열지 않는다. DB에 ACTIVE
  quest pointer가 하나 있고 마이그레이션·키가 맞으면 200. 무DB·빈 pointer는
  503.
- publish가 챕터 2개인 퀘스트, 한서윤과 `chapterId`를 공유하는 퀘스트를 거절.
- `GET /v1/characters/wang-dagyeong`이 새 ID 3장과 `PHOTO` 1챕터 목표를 주고,
  한서윤 ID를 포함하지 않는다. `GET /v1/characters/han-seoyun`은 기존 3 ID.
- 없는 캐릭 단건은 404.
- 모듈 레지스트리에 왕다경 ID가 없어도 왕다경 세션 create가 되고 오프닝 한 줄이
  pin된다.
- `carryover-options`는 `characterId` 필수.
- 활동 라우터: 즉석사진 초대 문장은 `PHOTO`로 FINAL, 뮤지컬 문장은 왕다경 1챕터에서
  NORMAL.
- POC 웹이 서버가 준 왕다경 `chapterId`를 버리지 않는다.

한서윤 Golden/live는 이 스펙의 통과 조건이 아니다.

## 11. 문서

갱신: `docs/deployment/chat-svc-internal-api.md` / `.html`,
`docs/deployment/platform-api-chat-contract.md`.

- 대화하기 챕터 카드 = `GET /v1/characters/{characterId}`의 `chapters[]`.
- `/ready`는 프로브. 전 팩 resolve가 아니다.
- 전체 목록은 비권장.
- 왕다경 예시 ID는 새 세 값. 한서윤 예시는 기존 ID.

## 12. 구현 순서 (플랜이 쪼갤 단위)

1. `/ready` 프로브화, `characterId` 필수, 단건 카탈로그 path.
2. publish 팩 불변식, v2 생성/재수화에서 모듈 필수 제거.
3. `PHOTO` enum + `photo-v1` + 라우터.
4. 왕다경 definition/asset/profile/bundle/quest-v3/pointer.
5. 계약 문서와 POC 웹 `chapterId` 유니온 해제.
6. 위 테스트.

1–2는 왕다경 파일 없이 픽스처로 닫을 수 있다. 4는 3에 의존한다.
)
