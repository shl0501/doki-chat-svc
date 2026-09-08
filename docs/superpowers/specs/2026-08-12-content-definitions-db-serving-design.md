# 콘텐츠 정의 DB 서빙 설계 — 캐릭터·챕터 연결의 모듈화

- 대체됨(2026-09-07 인덱스 감사): → `2026-08-13-content-schema-v2-design.md` → `2026-09-01-aggregate-content-storage-cutover-design.md` — `content_definitions` 저장 모델 제거, publish/verify 발행 규율만 승계. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 개정: 2026-08-19 `prompt_frame` kind 추가 —
  `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`
- 작성일: 2026-08-12
- 상태: Draft v1.1 (독립 리뷰 3종 반영 — 인용 검증·정합성·구현가능성)
- 기준 커밋: `3145bee` (`Merge branch 'feat/chat-db-persistence'`), 실측은 2026-08-12 워킹 트리
- 관련 정본: `docs/product/relationship-quest-character-chat-prd.md`,
  `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`,
  `docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md`,
  `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`

> 2026-08-13 후속 설계: 콘텐츠 kind가 8개로 확장되고 quest-v2가 runtime closure를 소유하게
> 되면서, 이 문서의 §5 콘텐츠 스키마, §6.2의 “캐릭터당 quest 파일 1개” 규칙, §7 pointer
> publish 규칙, run pin 구조는
> `docs/superpowers/specs/2026-08-13-content-schema-v2-design.md`가 대체한다. 이 문서의 배경,
> TEXT digest 결정, 파일/PG adapter 분리 원칙은 계속 유효하다.

## 1. 배경

캐릭터가 늘어나면 챕터도 늘어난다. 그런데 지금 "캐릭터 1명을 챕터에 연결한다"는 행위는 코드
세 곳을 고치는 일이다 — `poc_api/generation.py`의 `R5_CHARACTER_PINS`(L95),
`poc_api/chapters.py`의 `CHAPTERS`(L28), 그리고 프론트의
`apps/poc-web/src/config/catalog.ts`. 왕다경이 실제로 그렇게 들어왔다(`de10a9c`).

문제는 두 층이다.

1. **연결이 코드다.** 캐릭터·챕터 바인딩이 Python dict와 TypeScript 배열에 흩어져 있어 캐릭터
   추가가 항상 코드 변경이고, "누구의 챕터 시퀀스인가"를 표현할 자리가 없다.
2. **정의가 서빙 서버의 파일시스템에 있다.** persona·관계 프로필·모델 설정이 `_REPO_ROOT`
   기준으로(`generation.py` L117/L160/L162) 읽히고, 챕터 자산은 `load_chapter_assets`(L187)가
   `template_assets.py:9`의 모듈 상수 경로에서 읽는다. 배포 후 콘텐츠를 갈아끼우려면 서버
   이미지를 다시 말아야 한다.

이 설계는 두 층을 함께 푼다. 챕터는 **독립 모듈**로 두고, 캐릭터와의 **연결**을 versioned
콘텐츠 정의로 만들고, 그 정의를 **DB에서 서빙**한다. 저작·리뷰는 계속 git에서 한다.

곧 배포하므로, "캐릭터 추가 = 코드 배포"가 아니라 "콘텐츠 릴리스 = publish 실행"이 되는
경로를 지금 짓는다.

## 2. 결정 요약

브레인스토밍에서 확정된 결정이다. 구현은 이 목록을 재논의하지 않는다.

| # | 결정 | 근거 |
|---|---|---|
| D1 | 모든 JSON 콘텐츠 정의를 DB에서 서빙한다. 서빙 서버는 `data/`를 읽지 않는다 | 배포 후 콘텐츠 릴리스가 코드 배포와 분리돼야 한다 |
| D2 | 저작 정본은 git `data/` JSON으로 유지한다. publish CLI가 DB로 밀어 넣는다 | revision 불변·리뷰·Golden pin 규율을 잃지 않는다 |
| D3 | 캐릭터별 quest JSON이 챕터 시퀀스 + 챕터별 profileRevision + personaRevision + display를 소유한다 | "연결" = 파일 1개 + 프로필 저작. 시퀀스·선행 DAG가 여기서 파생된다 |
| D4 | `GET /v1/characters` 카탈로그 API를 만들고 프론트 하드코딩 카탈로그를 삭제한다 | publish 즉시 앱에 반영되려면 클라이언트가 서버에서 목록을 받아야 한다 |
| D5 | 기존 3개 chapterId·Golden·런타임 거동은 불변이다 | 평가 자산이 전부 chapterId와 버전 문자열에 pin돼 있다 |
| D6 | 평가·테스트는 파일 adapter를 계속 쓴다 | 평가 파이프라인에 DB 의존을 들이지 않는다 |
| D7 | 프롬프트 지시문 골격(`data/prompts/`, `split.py` 컴파일러)은 이번 범위 밖이다 | 템플릿화는 별도 설계가 필요하고, 한 번에 한 변수 원칙을 지킨다 |
| D8 | 챕터 모듈 신설(새 테마 챕터 저작)은 이번 범위 밖이다 | 이번 사이클은 "연결이 싸졌는가"만 증명한다 |

**D1의 범위 한정**: "`data/`를 읽지 않는다"는 **publish 대상 5개 kind**(persona,
relationship_profile, quest, chapter_asset, model_config)에 한정한다. 프롬프트 번들
(`data/prompts/`, `LocalPromptRegistry`)은 코드와 함께 배포되는 자산으로 계속 파일에서
해석한다(D7).

## 3. 범위

### 3.1 포함

- 콘텐츠 저장소 테이블 2개(`content_definitions`, `content_pointers`)와 alembic 리비전 0002
- publish CLI (`data/` → DB, 멱등, 검증, 드리프트 verify)
- 콘텐츠 registry 포트 + 파일/pg 이중 adapter (persona, 관계 프로필, 챕터 자산, 모델 설정, quest)
- quest 자산 저작 (`data/quests/`: 한서윤·왕다경 2개)
- 챕터 모듈 registry (chapterId → 계약 빌더 + 시작 관계 정본 + 표시 메타)로 흩어진 dict 수렴
- 서빙 경로의 **자산 주입 seam 신설**(§9.2)과 run의 콘텐츠 revision pin 기반 rehydration(§9.3)
- `GET /v1/characters` 카탈로그 API, 프론트 카탈로그 교체
- 합성 픽스처 캐릭터로 "코드 무수정 연결" 실증

### 3.2 제외 (그리고 그 이유)

- **프롬프트 번들(`data/prompts/` 18개)과 evaluator(`data/evaluators/` 5개)**: 번들은 프롬프트
  지시문 골격이라 D7 범위 밖이고, evaluator는 Langfuse가 채점을 실행하는 judge 정본이라 서빙
  경로에 없다. 이 둘은 publish 대상 kind가 아니다. (evaluator는 현재 워킹 트리에 수정본이 있어
  publish 대상에 넣으면 §7.2-4a의 hash 불일치 규칙에 즉시 걸린다 — 제외의 실무적 근거이기도 하다.)
- **Golden dataset·평가 fixture**: git 유지. 평가는 파일 adapter를 쓴다(D6).
- **`docs/character-authoring/` 포트폴리오 100인**: publish 입력 트리는 `data/`만이다. 포트폴리오
  캐릭터를 서빙하려면 `data/`로 승격하는 저작 단계가 선행한다. 이 설계는 승격 절차를 정의하지 않는다.
- **어드민 UI, 캐릭터별 모델·프롬프트 오버라이드, MUSICAL 내용 파라미터화**
- **프론트 테스트 러너 도입**: `apps/poc-web`에는 vitest·msw·testing-library가 devDependency에
  없어 `src/api/mock/handlers.test.ts`·`src/state/progress.test.ts`(둘 다 untracked)를 실행할 수단이
  없다. 이번 게이트는 `npm run build`(`tsc -b && vite build`)이며, 러너 도입은 별도 작업으로 기록한다.

## 4. 아키텍처

### 4.1 3층 분해

```text
┌─ 챕터 모듈 (코드) ────────────────────────────────────────────────┐
│ ChapterContract 골격, GateTable, beat, terminal action 타입,      │
│ 정산 규칙 버전, 시작 관계 정본 수치, 표시 메타                     │
│ → chapterId 하나로 조회되는 module registry                        │
└──────────────────────────────────────────────────────────────────┘
              ▲ 조합                          ▲ 주입
┌─ 바인딩·시퀀스 (콘텐츠 정의) ──────────────────────────────────────┐
│ quest: 챕터 순서 + 챕터별 profileRevision + personaRevision + display │
│ persona / relationship profile / chapter asset / model config       │
│ → 저작 = git data/*.json, 서빙 = DB content_definitions             │
└──────────────────────────────────────────────────────────────────┘
                              ▲ pin
┌─ 런타임 상태 (DB, 기존) ──────────────────────────────────────────┐
│ quest_sessions, chapter_runs, dialogue_turns, turn_assessments,   │
│ relationship/topic/objective events, aggregate, assessment outbox  │
└──────────────────────────────────────────────────────────────────┘
```

핵심은 소유권이다. 모듈은 "구조", 바인딩은 "누가 어떤 내용으로", 런타임은 "무슨 일이
있었는가"를 소유한다. 지금 무너져 있는 것은 가운데 층이 코드에 흩어져 있다는 점이다.

### 4.2 git ↔ DB 역할 분담

```text
git (저작·리뷰·이력)                    DB (서빙 정본 + 런타임 상태)
──────────────────────────────         ──────────────────────────────
data/quests/*.json                 →   content_definitions(kind='quest')
data/personas/*.json               →   content_definitions(kind='persona')
data/relationship_profiles/*.json  →   content_definitions(kind='relationship_profile')
data/chapters/*.json               →   content_definitions(kind='chapter_asset')
data/models/*.json                 →   content_definitions(kind='model_config')
                                       content_pointers(quest|chapter_asset)
                                       chapter_runs.* (런타임 + revision pin)
```

publish가 왼쪽에서 오른쪽으로 흐르는 유일한 경로다. 역방향은 없다.

**롤백 절차**: pointer는 항상 "현재 `data/` 트리가 가리키는 revision"이다(§7.2). 따라서 롤백은
git에서 해당 파일을 이전 상태로 되돌린 뒤 `publish`를 다시 실행하는 것이다 — 옛 revision 행은
이미 DB에 있으므로 `unchanged`로 지나가고 pointer만 되돌아간다. publish에 pointer 지정 옵션을
따로 두지 않는다.

**DB 백업만으로 서비스가 복원되지 않는다**는 사실을 명시해 둔다. 대화·정산은 DB에, 정의의
정본은 git에 있다. 이 비대칭은 의도된 것이고, 나중에 저작 자체가 어드민으로 옮겨가면 해소된다.

## 5. 콘텐츠 저장소 스키마

### 5.1 테이블

```sql
-- 불변 revision 본문. 애플리케이션·publish 경로에서는 INSERT만 한다.
CREATE TABLE content_definitions (
  kind          TEXT NOT NULL,   -- persona | relationship_profile | quest | chapter_asset | model_config
  revision      TEXT NOT NULL,
  content       TEXT NOT NULL,   -- 원본 파일 바이트를 UTF-8 텍스트로 그대로 (§5.2)
  content_hash  TEXT NOT NULL,   -- sha256(원본 파일 raw bytes)
  published_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, revision)
);

-- "현재 서빙본" 지시자. revision을 직접 알지 못하는 조회에만 존재한다.
CREATE TABLE content_pointers (
  kind       TEXT NOT NULL,      -- quest | chapter_asset
  key        TEXT NOT NULL,      -- quest: characterId, chapter_asset: chapterId
  revision   TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, key),
  FOREIGN KEY (kind, revision) REFERENCES content_definitions (kind, revision)
);
```

`persona`·`relationship_profile`·`model_config`는 pointer가 없다. quest와 run pin이 이들을
revision 문자열로 **정확히 지목**하기 때문이다. pointer가 필요한 것은 "캐릭터의 현재 퀘스트"와
"챕터의 현재 자산"뿐이다.

"UPDATE·DELETE 없음"은 **애플리케이션과 publish 경로의 규약**이다. 테스트 하네스의 스키마
초기화(§11.3)에는 적용되지 않는다.

### 5.2 content는 JSONB가 아니라 TEXT다

승인 시점에는 JSONB로 이야기했으나, 조사 결과 **JSONB로 저장하면 Golden과 Langfuse parity가
깨진다**. 세 로더가 `sha256(파일 raw bytes)`를 `source_digest`로 계산해 스펙에 싣고
(`registry.py:38`, `relationship_profiles.py:175`, `model_config.py:67`), 그 값이 Langfuse
managed prompt 메타데이터의 `personaDigest`·`relationshipProfileDigest`로 나가서 왕복 검증에
쓰인다(`langfuse_modular_prompt.py:235-242`). JSONB는 키 순서와 공백을 보존하지 않으므로
재직렬화하면 digest가 달라지고, 정상 데이터에서도 parity 검증이 전량 실패한다.

따라서 **원본 바이트를 그대로 보관하고, digest는 publish 시점에 파일 raw bytes로 한 번 계산해
저장한 뒤 다시 계산하지 않는다.** pg adapter는 `content`를 파서에 넘길 때 저장된
`content_hash`를 `source_digest`로 그대로 사용한다. 행 수가 수십~수백 규모라 JSONB 질의 이점은
없고, 카탈로그 API는 Python에서 파싱한다.

TEXT 왕복이 바이트를 보존하도록 publish가 다음을 강제한다.

- 입력 파일은 **BOM 없는 UTF-8, LF 개행, NUL 바이트 없음**이어야 한다. 위반 시 중단한다
  (Postgres TEXT는 NUL을 담지 못한다).
- 저장 직후 같은 트랜잭션에서 `content.encode('utf-8')`의 sha256이 파일 raw bytes의 sha256과
  같은지 재확인하고, 다르면 롤백한다.

`chapter_asset`은 예외적으로 스펙 객체에 digest를 싣지 않는다 — `ChapterPromptAssets`에
`source_digest` 필드가 없고 `template_assets.py:73/78`이 계산된 digest를 버린다. quest도 신규
kind라 스펙에 digest를 두지 않는다. 이 둘의 digest 동일성은 **포트 반환값 레벨**에서만 비교한다
(§12.3).

### 5.3 kind별 revision 도출 규칙

publish는 kind마다 다른 필드에서 revision을 뽑는다. 파일을 고치지 않고 현행 명명을 그대로 쓴다.

| kind | revision 원천 | 파일 stem == revision 검증 | 비고 |
|---|---|---|---|
| `persona` | payload `revision` | 예 (`registry.py:192`) | r1~r4 legacy flat과 r5(`schemaVersion=character-persona-v5`)가 공존 |
| `relationship_profile` | payload `revision` | 예 (`relationship_profiles.py:127`) | |
| `model_config` | payload `configVersion` | 예 (`model_config.py:89`) | |
| `quest` | payload `questRevision` | 예 (신규 규약) | |
| `chapter_asset` | payload **`chapterAssetId`** | **아니오** | 아래 참조 |

**챕터 자산만 예외다.** `data/chapters/*.json` 3개에는 `revision` 필드가 없고, 파일 stem과
`chapterAssetId`도 다르다(`first-meeting-cafe-v2.json` → `first-meeting-cafe-context-v2`).
`_CHAPTER_ASSET_FIELDS`가 exact-match라서 payload에 `revision` 키를 새로 넣으면 기존 3개 파일이
전부 깨지고 Golden의 `chapterTemplateVersion` 대조도 흔들린다. 그래서 **`chapterAssetId`를
revision으로 쓰고, 이 kind는 파일명 일치 검증에서 제외한다.**

`chapterAssetId`는 지금까지 비어 있지 않은지만 검사됐고(`template_assets.py:40`) 값 자체는 두
챕터에 대해서만 테스트가 고정한다(`tests/test_chapter_template_assets.py:19,38`). chapterId ↔
chapterAssetId 대응이나 유일성을 강제하는 곳은 없어서, **이 설계에서 처음으로 식별자 역할을
갖는다.** 그래서 publish가 `chapterAssetId` 유일성과 `chapterId`의 모듈 registry 존재를 검증한다.

챕터 자산에는 원래 in-process 불변 가드도 없었으므로(persona·프로필·모델 설정과 달리
`ImmutableAssetChanged` 계열이 없다) DB의 불변 revision 규약은 이 kind에 한해 **기존 보호의
대체가 아니라 신규 도입**이다.

### 5.4 revision 네임스페이스

revision 문자열은 kind 안에서만 유일하면 된다(PK가 `(kind, revision)`). 실측상 kind 간 충돌은
없다. 모든 값이 문자열이다.

## 6. quest 자산

### 6.1 스키마 (`character-quest-v1`)

```json
{
  "schemaVersion": "character-quest-v1",
  "questRevision": "wang-dagyeong-quest-v1",
  "characterId": "wang-dagyeong",
  "display": {
    "name": "왕다경",
    "tagline": "겁 없고 직설적인 객실 방역원",
    "order": 2
  },
  "personaRevision": "wang-dagyeong-r1",
  "chapters": [
    { "chapterId": "FIRST_MEETING_CAFE", "profileRevision": "wang-dagyeong-first-meeting-cafe-r1" },
    { "chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "wang-dagyeong-first-date-musical-r1" },
    { "chapterId": "SOME_DATE_YAJANG",   "profileRevision": "wang-dagyeong-some-date-yajang-r1" }
  ]
}
```

- **`characterId`와 `personaId`는 별개 네임스페이스다.** `characterId`는 URL·pointer key·프론트
  라우팅에 쓰는 안정 식별자이고, `personaId`는 persona 계보 식별자다. 실제로 다르다 —
  `han-seoyun`(characterId) ↔ `han-seoyun-musical`(personaId). 둘의 일치를 요구하지 않는다.
- **`chapters`는 순서 있는 배열이 정본이다.** 시퀀스와 선행 DAG가 여기서 파생된다 —
  `chapters[i]`의 선행 = `chapters[0..i-1]`. 배열 안에서 `chapterId`는 유일해야 한다(§6.2-7).
  본문의 `quest.chapters[chapter_id]` 표기는 그 유일성 위에서 배열을 조회하는 편의 표기다.
- **`display.order`**는 카탈로그 정렬용 정수다. 없으면 `characterId` 사전순으로 정렬한다.
- **모델 설정·프롬프트 버전은 quest가 갖지 않는다.** 현행처럼 서빙 기본값을 쓴다(§9.6).
- 챕터 자산 revision도 quest가 갖지 않는다. 챕터 단위 자산이므로 `content_pointers`가 소유한다.

### 6.2 정적 검증 (publish 시점)

1. `chapterId`가 챕터 모듈 registry에 존재한다.
2. `profileRevision` 자산이 존재하고, quest의 `personaRevision`으로 로드한 persona와
   `ChapterRelationshipProfileSpec.validate_for(persona=…, contract=…)`를 통과한다. 이 호출 하나가
   `profile.personaId == persona.personaId`, `chapterId` 일치, `appliesToStage == contract.entry_stage`,
   `enabledLoopRefs ⊆ persona loop ids`를 한꺼번에 검증한다(`relationship_profiles.py:96-111`).
   **characterId와 profile의 personaId를 대조하지 않는다** — §6.1의 네임스페이스 분리 때문이다.
3. `personaRevision` 자산이 존재하고 로드 가능하며 **`PersonaSpecV5`여야 한다.** legacy flat
   r1~r4와 `seed-character-r1`은 quest에 pin할 수 없다(`generation.py:168`의 기존 검사와 같은 규칙).
   이 검사가 없으면 2번의 `validate_for`가 `AttributeError`로 죽는다.
4. **스테이지 체인 연속**: 모든 i에 대해 `chapters[i]` 계약의 `target_stage` == `chapters[i+1]`
   계약의 `entry_stage`.
5. **계약 `next_chapter_id`와의 정합**: `chapters[i]` 계약의 `next_chapter_id`가 `None`이 아니면
   `chapters[i+1].chapterId`와 같아야 한다. 마지막 항목의 `next_chapter_id`는 `None`이거나 이
   quest에 없는 챕터여야 한다.
6. 캐릭터당 quest 파일은 1개다 — `data/quests/`에 같은 `characterId`를 가진 파일이 2개 이상이면
   중단한다. (PK `(kind, key)`는 이것을 막지 못하고, 검증 없이는 파일 순회 순서에 따라 조용히
   last-writer-wins가 된다.)
7. `chapters` 배열 안에서 `chapterId`가 유일하다.

## 7. publish CLI

### 7.1 형태

**4번째 console script `relationship-quest-content`**로 만든다
(`pyproject.toml:[project.scripts]`). 기존 `relationship-quest-eval`에 붙이지 않는 이유는 그
CLI가 현재 DB·SQLAlchemy 의존이 전혀 없고, 평가 경로에 DB 의존을 들이지 않기로 했기 때문이다(D6).

서브커맨드 2개:

- `publish [--database-url …] [--data-dir data]` — 발행
- `verify [--database-url …] [--data-dir data]` — 드리프트 검사(무기록)

**`verify`의 드리프트 정의**는 셋뿐이다.

1. 파일이 존재하고 같은 `(kind, revision)` 행이 DB에 있으나 `content_hash`가 다름
2. 파일이 존재하나 DB에 해당 행이 없음(미발행)
3. `data/` 트리가 지시하는 pointer 값과 `content_pointers` 행이 다름

**DB에만 있고 파일에 없는 revision은 드리프트가 아니다.** append-only 이력과 테스트 픽스처
발행이 정상적으로 만드는 상태다. 종료 코드는 위 셋 중 하나라도 있으면 1, 없으면 0이다.

### 7.2 publish 알고리즘

```text
1. data/ 하위 5개 kind 디렉토리를 모두 로드한다 (파일 raw bytes 보존, §5.2의 인코딩 규칙 검증)
2. kind별 revision 도출 (§5.3)
   - persona / relationship_profile / model_config / quest: 파일 stem == revision 검증
   - chapter_asset: 이 검증에서 제외. chapterAssetId 유일성과 chapterId 존재를 검증
3. 교차 참조 검증 전체 수행 (§6.2) — 하나라도 실패하면 아무것도 쓰지 않고 중단
4. 단일 트랜잭션:
   a. 기존 (kind, revision) 행과 content_hash 비교
      - 같으면 skip
      - 다르면 즉시 전체 롤백 후 실패 (= "versioned asset 제자리 수정 금지"를 기계적으로 강제)
   b. 신규 (kind, revision) INSERT + §5.2의 바이트 왕복 재확인
   c. content_pointers upsert
      - quest: key = characterId, revision = 그 캐릭터의 유일한 quest 파일의 questRevision
      - chapter_asset: key = chapterId, revision = 그 챕터의 유일한 자산 파일의 chapterAssetId
5. created / unchanged / pointer-updated 건수를 보고한다 (본문은 출력하지 않는다)
```

4-a가 이 설계에서 규율을 지탱하는 핵심이다. 파일 로더의 in-process
`ImmutableAssetChanged` 가드가 프로세스 수명 동안만 유효했던 것과 달리, publish는 **DB에 이미
발행된 revision의 내용이 바뀌었는지**를 영구적으로 검사한다.

실측 확인: 현 시점 `git status --porcelain -- data/` 기준으로 publish 대상 5종 중 hash가 달라질
자산은 없다. 첫 publish는 통과한다.

### 7.3 배포 파이프라인에서의 위치

```text
alembic upgrade head  →  relationship-quest-content publish  →  서빙
```

배포 후 콘텐츠 릴리스는 `publish`만 실행하면 되고 서버 재시작이 필요 없다. **단 반영 범위는
카탈로그 응답과 이후 새로 생성되는 run이다.** 이미 ACTIVE/RESOLVING인 run은 §9.3의 pin을 계속
사용하므로 도중에 콘텐츠가 바뀌지 않는다(의도된 동작). 재시작 없이 새 캐릭터가 보이려면
§9.5의 lazy 팩토리 변경이 전제다.

## 8. 포트와 adapter

### 8.1 기존 로더 시그니처를 바꾸지 않는다

`Local(Persona|RelationshipProfile|ModelConfig|Prompt)Registry(` 생성 호출은 워킹 트리 기준
src 55회, tests 74회로 총 129곳이다(기준 커밋 `3145bee` tracked 기준 53/63/116). 생성자를 건드리면
전부 파급된다. 그래서:

- **기존 클래스는 그대로 둔다.** 파일 adapter로 계속 쓴다.
- `Local(Persona|RelationshipProfile|ModelConfig)Registry`의 `resolve()`를 **파일 IO 부분**과
  **순수 파싱 부분**으로 extract-method 한다. `LocalPromptRegistry`는 publish kind가 아니므로
  분리 대상이 아니다.
- 파싱 함수 시그니처는 **`(key: str, payload: dict, digest: str) -> Spec`**이다. `key`는 파일
  adapter에서는 파일 stem, pg adapter에서는 `(kind, revision)`의 revision이며, 기존
  "파일명 == payload revision" 검사(`registry.py:192/245`, `relationship_profiles.py:127`,
  `model_config.py:89`)를 **파싱 함수 안에 남긴다**. 이 검사가 DB 경로에서도 §14-4의 오타
  클래스를 막는 유일한 방어선이다.
- in-process digest 가드(`self._digests`)는 IO 래퍼에 남긴다. 세 로더 모두 digest 계산 직후·스펙
  생성 직전에 있어 분리를 방해하지 않는다.
- `ports/content_registry.py`에 Protocol을 신설하고, pg adapter가 **같은 파싱 함수**를 재사용한다.

이렇게 하면 legacy persona(r1~r4 flat)와 r5의 필드 집합 판별(`registry.py:188`
`_LEGACY_FIELD_SETS`)도 파일/DB 양쪽에서 동일하게 동작한다. publish는 persona 파일을 스키마로
차별하지 않고 전부 발행한다(quest가 pin할 수 있는 것만 §6.2-3이 제한한다).

### 8.2 포트 형태

```python
class ContentDefinitionSource(Protocol):
    def raw(self, kind: str, revision: str) -> tuple[dict, str]: ...        # (payload, digest)
    def pointer(self, kind: str, key: str) -> str: ...                       # -> revision
    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]: ...   # [(key, revision)]
```

이 위에 타입별 얇은 registry(persona/profile/asset/model config/quest)를 얹는다. 파일 구현은
디렉토리를 스캔하고, pg 구현은 두 테이블을 읽는다. **평가·테스트는 파일 구현, 서빙은 pg
구현**이며, 두 구현이 같은 revision에 같은 스펙을 돌려주는지를 계약 테스트가 고정한다
(`test_split_run_repository_contract.py`의 이중 harness 패턴 재사용).

### 8.3 캐시 정책

- `content_definitions` 행은 불변이므로 **`(kind, revision)` 단위로 프로세스 캐시**한다. 무효화가
  필요 없다.
- `content_pointers`는 **요청마다 조회**한다. 이것이 "publish 즉시 반영"의 근거다.
- 이 구분이 성능상 중요하다: rehydration 경로(`snapshot_from_rows`)가 챕터 계약을 재구성하면서
  챕터 자산을 읽으므로, 캐시 없이 DB 조회로 바꾸면 `load_run`/`list_runs`/`send_message`마다
  추가 질의가 붙는다.

### 8.4 배치 규약

챕터 모듈 registry는 `domain/chapter/module_registry.py`, 콘텐츠 포트는
`ports/content_registry.py`, 파일/pg adapter는 `adapters/content/`에 둔다.
**`poc_api`·`evaluation`·`adapters/storage` 셋 다 이 방향으로만 import한다.** 현재
`adapters/storage/split_serde.py:92`가 `poc_api.chapters`를 import하는 역방향 결합이 있는데,
페이즈 1에서 모듈 registry로 옮겨 해소한다.

## 9. 런타임 배선

### 9.1 챕터 모듈 registry

`domain/chapter/module_registry.py`를 신설한다. chapterId → 다음을 돌려준다.

- 계약 빌더
- 시작 관계 정본 수치(현행 `poc_api/chapters.py`의 `initial_state`, Golden pin과 일치해야 함)
- 표시 메타: `title`, `goal`, `kernelReady`
- `turn_limit`, `entry_stage`를 **리터럴로** 소유한다

`turn_limit`/`entry_stage`를 계약에서 파생시키지 않는 이유: ch2·ch3 계약 빌더는
`contract.py:120/191`에서 `load_chapter_assets()`를 호출하므로, 카탈로그 API가 계약을 만들면 매
요청 파일시스템(또는 DB)을 읽는다. 리터럴과 계약 값의 일치는
`tests/test_poc_chapter_catalog.py`형 테스트로 고정한다.

`number`는 모듈 registry가 갖지 않는다 — **quest `chapters` 배열의 1-기반 인덱스**다(D3와 일치).

`kernelReady`는 유지한다. 프론트가 실제로 소비하는 값이고
(`ChapterSelectPage.tsx:71` 잠금 판정, `:85` `RUNTIME N/A` 배지, `api/mock/handlers.ts:27` 가드),
챕터 모듈이 늘어나면 "저작됐지만 런타임 미검증" 상태가 다시 생긴다.

수렴 대상: `poc_api/chapters.py:CHAPTERS`, `application/chapter_progression.py:_CONTRACT_BUILDERS`.

수렴 대상이 **아닌 것**:

- `domain/chapter/models.py:CoreChapterTemplate.bootstrap()` — 보존된 레거시 결합형 core 런타임
  전용이며 split runtime이 쓰지 않는다.
- 프론트 `catalog.ts:CHAPTERS` — registry가 아니라 **§10의 카탈로그 API로 대체**된다(페이즈 4).
  페이즈 1~3 동안은 프론트 하드코딩이 백엔드와 이중 존재한다. 의도된 과도 상태다.

### 9.2 서빙 경로에는 자산 주입 seam이 없다 — 신설한다

**초안의 전제가 코드로 반증됐다.** 서빙 경로는 자산을 명시 주입하지 않는다.

- `poc_api/service.py:379-383`의 `self._runtime.start(run_id, contract=spec.contract_factory(),
  initial_state=spec.initial_state)`에 `assets=`가 없어 `split_runtime.py:165`의 폴백이 **모든 run
  생성에서, 챕터 1 포함 전부** 발화한다.
- `adapters/storage/split_serde.py:509-517`의 `snapshot_from_rows`도 `assets=` 없이
  `SplitChapterRuntime().start(...)`를 호출해 `load_run`/`list_runs`/`send_message`마다 같은 폴백을 탄다.

따라서 다음 세 곳을 명시 주입으로 바꾼다.

1. `PocRunStore.create`가 `runtime.start(..., assets=<pin으로 해석한 자산>)`을 넘긴다.
2. `snapshot_from_rows`가 자산(또는 pin)을 인자로 받아 `runtime.start(..., assets=...)`로 넘긴다.
   `snapshot_to_rows`의 `_assert_representable`(`split_serde.py:165`)도 `chapter_spec`을 재조회하므로
   같은 seam을 탄다.
3. `first_date_contract`/`some_date_contract`에 `assets: ChapterPromptAssets | None = None`
   **키워드 옵션**을 추가하고, 위 두 경로가 실제로 채운다.

**필수 인자로 승격하지 않는다.** 이 빌더들의 호출이 워킹 트리 기준 48개 파일 175곳이고
(`3145bee` tracked 기준 45개 파일 166곳), `split.py:136`·`split_generation.py:162`의 모듈 수준
`_DEFAULT_CONTRACT = first_meeting_contract()`처럼 import 시점 호출도 있다. 평가·테스트 전반의
churn을 만들면서 얻는 것이 "시그니처로 증명되는 파일 미접근"뿐인데, 그 보증은 아래 테스트가 더
강하게 준다.

**"서빙 서버가 `data/`를 읽지 않는다"의 증명은 테스트로 한다** — pg(또는 in-memory) 콘텐츠
source로 앱을 구성한 상태에서 `load_chapter_assets`와
`LocalPersonaRegistry.resolve`·`LocalRelationshipProfileRegistry.resolve`·`LocalModelConfigRegistry.resolve`를
호출 시 예외를 던지도록 monkeypatch하고, run 생성 → 일반 턴 → 정산 → `load_run` 경로가 완주하는지
확인하는 `test_serving_reads_no_files`를 둔다(`LocalPromptRegistry`는 D1 범위 밖이므로 제외).
위 세 곳을 고치기 전에는 이 테스트가 반드시 실패한다 — 그것이 이 항목이 페이즈 3 작업인 근거다.

평가용 폴백(`split.py:331/418/528`, `split_generation.py:190`, `split_runtime.py:165`)은 그대로
둔다. 서빙에서 그 분기를 타지 않음을 위 테스트가 고정한다.

### 9.3 run 생성과 콘텐츠 pin

`PocRunStore.create`(`service.py:352`)의 `character_pins(character_id)` + `chapter_spec(chapter_id)`
2중 조회를 다음으로 교체한다.

```text
quest = quest_registry.for_character(character_id)     # pointer → definition
  없음                        → 404 (unknown characterId)
  chapter_id ∉ quest.chapters → 400 (챕터가 이 캐릭터의 퀘스트에 없음)
persona_revision = quest.persona_revision
profile_revision = quest.chapters[chapter_id].profile_revision
asset_revision   = pointer(chapter_asset, chapter_id)
```

그리고 **해석된 revision 전부를 run 행에 pin 한다.** `chapter_runs`에 `content_revisions JSONB`
컬럼을 추가한다(`persona_revision`은 기존 컬럼을 계속 쓰고, quest/profile/chapter_asset을 여기에
담는다).

이 pin은 감사용이 아니라 **권위**다. rehydration과 이어지는 턴 처리는 pointer가 아니라 pin을 읽어
콘텐츠를 해석한다. 그래야 publish로 pointer를 옮겨도 **이미 ACTIVE인 run이 도중에 다른
persona·프로필·자산으로 바뀌지 않는다.** `content_definitions`가 append-only라 과거 revision은
항상 조회 가능하다.

**pin이 권위가 되려면 읽기 경로 전체가 바뀐다.** 초안은 쓰기 쪽 `NewRun` 2곳만 예산에 잡았으나
실제 파급은 다음과 같다.

- `ports/split_run_repository.py`: `NewRun`과 **`PersistedRun`에 `content_revisions` 필드 추가**
- `postgres/repository.py`의 `_header_query()`에 컬럼 추가, `_persisted` 조립 갱신
- `adapters/storage/split_in_memory.py`의 대응 경로 갱신
- `split_serde.py:509`의 `snapshot_from_rows(*, run_id, chapter_id, rows)`에 **해석된 계약/자산(또는
  pin)을 넘기는 매개변수 추가** — 현재 시그니처에는 pin이 들어갈 자리가 없다
- `tests/test_split_run_repository_contract.py`의 이중 harness 갱신

**`_RUN_FIELD_COLUMNS`(`postgres/repository.py:141`)에 `content_revisions`를 넣지 않는다.** 이
튜플은 전이 화이트리스트가 아니다(전이는 `_TRANSITION_RUN_FIELDS`, `:143`를 쓴다). 실제로는
create 쓰기(`_initial_run_values`, `:806-811`)와 스냅샷 읽기(`:775`)가 공유하며,
`snapshot_to_rows`가 만들지 않는 키를 넣으면 `create_run`이 KeyError로 깨진다. 대신
`create_run`에서 `persona_revision`과 같은 방식으로 명시 컬럼으로 INSERT하고, 읽기는 헤더 행에서
별도로 뽑는다.

**pipeline·persona 해석도 run 단위가 되어야 한다.** 현재 persona는
`service.py:1277`의 `persona_for(character_id)`에서 오고 이는 팩토리가 캐릭터당 1개로 미리 로드한
값이며, `_pipeline_for`(`service.py:439`)의 캐시 키도 `(character_id, chapter_id, archive digests)`뿐이다.
pointer 이동 전후에 만들어진 두 run이 같은 파이프라인을 공유하면 pin이 무력화된다. 따라서
`persona_for(character_id)` → `persona_for(revision)`으로 바꾸고, 파이프라인 캐시 키에
`(persona_revision, profile_revision, chapter_asset_revision)`을 포함시킨다.

**기존 행 호환**: `content_revisions`가 NULL인 run(0002 이전 생성)은 rehydration 시 현행 pointer로
해석한다. 현재 dev DB의 `chapter_runs` 행 수는 0이므로 실질 영향은 없다.

### 9.4 carryover와 선행 검증

`_resolve_carryover`(`service.py:446`)의 선행 챕터 목록 출처를 글로벌
`_REQUIRED_PREDECESSOR_CHAPTER_IDS`(`domain/chapter/transcript.py:27`) 테이블에서 **quest 순서**로
바꾼다. 도메인에는 시퀀스를 인자로 받는 함수를 추가하고, 기존 테이블 기반 함수는 평가·테스트
호환을 위해 남기되 deprecated로 표시하고 새 호출 사이트를 만들지 않는다.

두 정본이 갈라지지 않도록 **현행 2개 quest의 시퀀스에서 유도한 선행 목록 ==
`_REQUIRED_PREDECESSOR_CHAPTER_IDS`**를 단언하는 테스트를 둔다(§12.3).

### 9.5 삭제·변경되는 것

`poc_api/generation.py`에서 사라지는 것: `R5_PERSONA_REVISION`(L50),
`R5_CHAPTER_PROFILE_REVISIONS`(L51), `WANG_DAGYEONG_*`(L56-61), `PocCharacterPins`(L87),
`R5_CHARACTER_PINS`(L95), `character_pins`(L107), 그리고 `_REPO_ROOT` 기반 data 경로
조립(L117/L160/L162)과 L187의 `load_chapter_assets` 호출. `.env`를 읽는 L137
`load_dotenv(_REPO_ROOT / ".env")`는 남는다(§9.6).

**`PocPipelineFactory`는 캐릭터 목록을 생성 시점에 열거하지 않는다.** 현재
`__init__`(`generation.py:152-197`)이 `R5_CHARACTER_PINS`를 순회해 모든 캐릭터의 persona·프로필을
로드하고 `validate_for`까지 돌린 뒤 `_LazyPipelineFactory`(`app.py:66-71`)가 그 인스턴스를 영구
캐시한다. 이 구조에서는 새로 publish된 캐릭터가 프로세스 수명 동안 절대 나타나지 않는다
(`persona_for`가 KeyError). `persona_for`/`make`를 **요청 시점 lazy 해석**(quest pointer 조회 →
definition 조회 → revision 키 캐시)으로 바꾼다. 이 변경 없이는 §7.3의 "재시작 불필요"가 성립하지 않는다.

**평가 arm과의 pin 일치 보증을 잃지 않는다.** 현재
`tests/test_poc_generation.py:248-253`이 `generation.R5_CHAPTER_PROFILE_REVISIONS ==
evaluation_cli._R5_CHAPTER_PROFILE_REVISIONS`를 단언해 서빙 arm과 평가 arm이 같은 프로필을 쓰도록
묶고 있다. 이 dict가 사라지면 그 보증도 사라지므로, **평가 CLI(`evaluation/cli.py:969` 계열 pin
사이트)도 같은 quest JSON을 파일 adapter로 읽어 pin을 유도**하도록 바꾸고 테스트를 "평가 arm의
pin == quest JSON의 pin"으로 갱신한다. 정본이 하나가 되므로 보증은 오히려 강해진다. 공유 로더는
§8.4의 배치 규약을 따른다(`poc_api` 아래 두지 않는다).

### 9.6 모델 설정의 해석과 API 키 배선

- **revision 문자열은 코드 상수로 남는다** — `DIALOGUE_/ASSESSOR_/FINAL_DIALOGUE_MODEL_CONFIG_VERSION`
  (`generation.py:62-64`). quest는 모델을 소유하지 않는다(§6.1).
- **본문은 콘텐츠 registry에서 해석한다**(서빙=pg). 해석은 첫 요청 시점에 지연 수행하고 결과를
  §8.3의 `(kind, revision)` 캐시에 올린다 — `poc_api.app` import는 DB를 건드리지 않는다(§10.3).
- **키 배선**: 현재 `default_role_clients`(`generation.py:134-143`)는 `.env`에서 `GEMINI_API_KEY`
  하나만 읽어 세 역할에 같은 키를 준다. 모델 설정이 콘텐츠가 되면 vendor를 콘텐츠만으로 갈아끼울
  수 있게 되는데(워킹 트리에 이미 xAI·OpenAI 설정 파일이 있다) 그 순간 잘못된 키로 호출된다.
  각 설정의 **`apiKeyEnv`**(JSON 키 이름) 값이 지목하는 환경변수를 읽도록 바꾸고, 변수가 없으면
  클라이언트 구성 시점에 변수명을 포함한 예외로 실패한다.

## 10. 카탈로그 API와 프론트

### 10.1 API

```text
GET /v1/characters
→ [
    {
      "characterId": "wang-dagyeong",
      "name": "왕다경",
      "tagline": "겁 없고 직설적인 객실 방역원",
      "chapters": [
        { "chapterId": "FIRST_MEETING_CAFE", "number": 1, "title": "카페 첫 만남",
          "goal": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
          "turnLimit": 15, "entryStage": "STRANGER", "kernelReady": true },
        ...
      ]
    }, ...
  ]
```

- 서버가 quest 정의(DB) × 챕터 모듈 registry(코드)를 조합해 만든다. 챕터 **순서와 `number`**는
  quest 배열이, 챕터 메타는 모듈이 소유한다.
- **문구의 정본은 백엔드 `chapters.py`의 현행 `title`/`goal_summary`다.**
  `tests/test_poc_chapter_catalog.py`가 이미 고정하고 있고 run DTO 문자열이 바뀌지 않아 D5를
  지킨다. 프론트 카탈로그의 축약 문구("상호 호감 확인" 등)는 폐기하고, 길이 문제는 프론트 CSS로
  처리한다. 새 축약 필드를 만들지 않는다.
- **정렬**은 결정론적이다 — 캐릭터는 `display.order` 오름차순(없으면 `characterId` 사전순),
  챕터는 quest 배열 순서.
- quest pointer가 가리키는 정의를 해석하지 못하면 그 캐릭터만 빼지 않고 **500으로 실패**한다.
  publish 검증(§6.2)을 통과한 상태에서는 발생할 수 없는 조건이므로 조용히 감추지 않는다.

### 10.2 프론트

- `src/config/catalog.ts`의 `CHARACTERS`·`CHAPTERS`·`CHAPTER_ORDER` 삭제, `GET /v1/characters`
  fetch로 대체(`src/api/runs.ts` 패턴).
- `src/types/api.ts`에서 **`CharacterId`만 `string`으로 넓힌다**(캐릭터는 콘텐츠 소유이므로
  동적이다). **`ChapterId` 리터럴 유니온은 유지한다** — 챕터 모듈은 코드 소유이고 신규 챕터
  저작은 범위 밖(D8)이라 집합이 정적이다. API가 준 챕터 목록은 런타임에서 `ChapterId`로 좁혀
  쓰고, 알 수 없는 chapterId는 목록에서 무시한다.
- `kernelReady` 소비처(`ChapterSelectPage.tsx:71`, `:85`, `api/mock/handlers.ts:27`)를 API가 준
  값으로 재배선한다.
- 진행도 상태(`ProgressContext`/`progress.ts`)가 하드코딩된 챕터 순서에 의존하는 부분을 API가 준
  순서로 바꾼다. localStorage 키 구조가 챕터 목록에 의존한다면 모르는 키는 무시하도록 방어한다.
- 카탈로그 로딩 상태·실패 처리를 캐릭터/챕터 선택 화면에 추가한다.
- 게이트: `npm run build`(`tsc -b && vite build`).

### 10.3 앱 import 시점 불변식

`tests/test_poc_app.py:28`이 `poc_api.app` import 직후
`module._store._pipeline_factory._factory is None`을 단언한다 — import가 파이프라인·프로바이더를
건드리지 않는다는 영구 불변식이다. 카탈로그 라우트와 콘텐츠 registry는 **요청 시점에 지연
구성**해야 하며, `_build_default_store()`에서 커넥션을 즉시 열지 않는다.

## 11. 마이그레이션

### 11.1 0001의 함정

`migrations/versions/0001_chat_schema.py:37`은 `metadata.create_all(op.get_bind())`이고, 이 metadata는
**호출 시점의 살아있는 `schema.py`**다. 그래서 `schema.py`에 새 테이블을 추가하면:

- **기존 DB**(`alembic_version=0001_chat_schema`): 0001은 다시 실행되지 않으므로 0002가 새 테이블을
  만든다. 정상.
- **새 DB**: 0001이 새 테이블까지 만들어 버리고, 뒤이은 0002의 `op.create_table`이
  DuplicateTable로 실패한다. `pg_engine` fixture가 매 세션 `upgrade("head")`를 돌리므로 **새
  컨테이너에서 pg 스위트 전체가 fixture 단계에서 죽는다.**

### 11.2 대응

1. **콘텐츠 테이블은 별도 MetaData에 둔다** — `adapters/storage/postgres/content_schema.py`에
   독립 `MetaData`를 만들고 두 테이블을 등록한다. 0001의 `create_all`은 chat metadata만 물질화하므로
   새 DB에서도 콘텐츠 테이블을 만들지 않는다. 0002가 명시적 `op.create_table`로 만든다. 양쪽 경로가
   동일해진다.
   함께: `migrations/env.py:14-17`의 `target_metadata = metadata`를 두 MetaData를 모두 포함하도록
   바꾸거나 `include_object`로 콘텐츠 테이블을 제외한다. 그러지 않으면 이후 누군가
   `alembic revision --autogenerate`를 돌릴 때 콘텐츠 테이블 DROP이 리비전에 찍힌다.
2. **`chapter_runs.content_revisions` 컬럼**은 chat metadata에 속하므로 위 방법으로 피할 수 없다.
   0002에서 `sa.inspect(bind)`로 컬럼 존재를 확인한 뒤 없을 때만 `op.add_column` 한다. NULL 허용으로
   추가하고 백필하지 않는다(§9.3의 기존 행 호환).
3. **fresh-path 테스트를 추가한다** — 빈 DB에서 `upgrade head`가 성공하는지 확인한다.
   **공유 `pg_engine`(session scope)을 쓰지 않는다.** 별도 스키마(`CREATE SCHEMA` + `search_path`)
   또는 별도 데이터베이스에 function-scope 엔진을 만들어 그 안에서 처음부터 돌린다. 공유 엔진에
   `downgrade base`를 거는 형태는 **금지**한다 — 같은 세션의 나머지 pg 테스트 74건이 실행 순서에
   따라 깨진다.

### 11.3 테스트 격리

`tests/conftest.py:201-213`의 `pg_clean`은 chat `metadata.sorted_tables`만 `TRUNCATE ... CASCADE`
한다. 콘텐츠 테이블이 **별도 metadata**에 있으므로 자동으로 제외되는데, 이는 양날이다 — 발행된
콘텐츠가 테스트마다 날아가지 않는 대신 **어떤 테스트도 비우지 않아** 테스트 간 오염이 생긴다.
서로 다른 픽스처가 같은 revision 문자열을 쓰면 두 번째 테스트가 §7.2-4a의 hash 불일치로 실패하고,
"빈 DB에서 빈 목록" 계열 테스트는 실행 순서에 따라 결과가 갈린다.

대책 두 가지를 둔다.

1. **콘텐츠 전용 정리 fixture `pg_content_clean`** — `content_pointers` → `content_definitions`
   순으로 비운다(FK 방향). "빈 DB" 계열 테스트와 합성 픽스처 실증(§12.4-2)이 이 fixture를 명시적으로
   요구한다. §5.1의 "UPDATE·DELETE 없음"은 애플리케이션 규약이며 테스트 하네스에는 적용되지 않는다.
2. **픽스처 revision 네임스페이스 분리** — 픽스처가 만드는 revision 문자열에 `fixture-` 접두사와
   테스트별 유일 토큰을 붙여 실 자산과 겹치지 않게 한다.

`tests/test_chat_schema_migration.py`의 `EXPECTED_TABLES <= set(get_table_names())` 단언은 부분집합
비교라 테이블 추가로 깨지지 않는다.

## 12. 검증 전략

### 12.1 베이스라인

2026-08-12 기준 커밋 `3145bee` + 현재 워킹 트리에서 직접 측정한 값이다.

- `uv run pytest -q` → **1204 passed, 74 skipped**(7.3s). 74건은 `pg` 마커 테스트로
  `RQC_DATABASE_URL` 미설정 시 skip된다.
- `uv run ruff check .` → **기존 오류 1건**. `docs/character-authoring/modern-women-100-v1/
  validate_portfolio.py:308`의 `I001`(import 정렬)이며 이 설계와 무관한 untracked 파일이다.

**기본 `pytest` 실행은 DB 작업을 전혀 검증하지 못한다.** §11의 위험(0001/0002 충돌, `pg_clean`
동작, FK 위반)은 전부 pg 갈래에서만 드러난다. 구현·리뷰 게이트는 `RQC_DATABASE_URL`을 설정한
상태의 전체 실행이어야 하며, compose로 DB를 띄운 뒤 확인한다.

워킹 트리가 dirty하므로, **구현 계획 문서의 Phase 0에서 베이스라인을 재측정해 계획서에 기록하고,
이후 모든 페이즈 게이트는 그 재측정값으로 판정한다.** 본 절의 수치는 설계 시점 참고치이며
게이트가 아니다.

### 12.2 거동 불변 안전망

1. **기존 테스트 전량 통과** — 평가·replay·Golden 경로는 파일 adapter를 쓰므로 영향받지 않아야 한다.
2. **컴파일 byte-일치 테스트** — 같은 revision을 파일 source와 pg source로 각각 해석해 조립한
   프롬프트가 byte-동일하고, digest를 싣는 세 kind는 `source_digest`도 동일함을 고정한다.
3. **publish hash 강제** — 서빙 콘텐츠가 git 정본과 다르면 publish 자체가 실패하므로 "DB로
   옮겼더니 내용이 달라졌다" 클래스가 구조적으로 차단된다.

### 12.3 신규 테스트

- **콘텐츠 저장소**: publish 멱등성(2회 → 전부 unchanged), 기존 revision 내용 변경 시 전체 중단,
  교차 참조 실패 시 무기록, 인코딩 위반(BOM/CRLF/NUL) 중단, 바이트 왕복 재확인, `verify`의 세 가지
  드리프트 검출과 "DB에만 있는 revision은 드리프트 아님", pointer upsert, 같은 characterId quest
  파일 2개 중단.
- **registry 계약 테스트**: 파일/pg 두 구현이 같은 revision에 같은 스펙 반환(5개 kind 전부).
  digest 동일성은 포트 반환값(`raw()`의 두 번째 요소) 기준으로 5개 kind 전부, 스펙 필드 기준으로는
  digest를 싣는 3개 kind만(§5.2).
- **런타임 배선**: quest 해석, `content_revisions` pin 기록과 읽기, **pointer를 옮긴 뒤에도 진행 중
  run이 pin된 revision을 계속 쓰는지**(파이프라인 캐시 키 포함), `content_revisions` NULL run의
  pointer 폴백, carryover 선행 검증의 quest 순서 유도, **quest 유도 선행 목록 ==
  `_REQUIRED_PREDECESSOR_CHAPTER_IDS`**, 알 수 없는 characterId 404 / 퀘스트 밖 chapterId 400 /
  publish 미실행 시 명확한 실패.
- **`test_serving_reads_no_files`** (§9.2).
- **fresh-path 마이그레이션 테스트** (§11.2-3).
- **카탈로그 API**: 응답 shape(`kernelReady` 포함), 결정론적 정렬, `pg_content_clean` 위에서 빈 목록,
  run DTO와 챕터 메타 문자열 일치.
- **모듈 registry**: `turn_limit`/`entry_stage` 리터럴 == 계약 값, `initial_state` == Golden pin.

### 12.4 실증 완료 기준

1. 한서윤·왕다경 quest JSON 저작 → publish → 서버가 `data/` 파일 참조 없이 두 캐릭터를 서빙하고
   기존 거동 유지.
2. **합성 픽스처 캐릭터**를 코드 무수정으로 publish → 카탈로그 등장 → run 생성까지 pg 테스트로 증명.
   이것이 "연결 = JSON 1개 + publish"의 기계적 증명이다. 픽스처는 테스트 전용 임시 디렉토리에
   저작해 테스트 DB에만 발행한다 — `data/`에 넣지 않고 저장소에 커밋하지 않으며, revision에
   `fixture-` 접두사를 붙인다(§11.3). 기존 챕터 모듈 3개를 그대로 쓰고 persona·프로필도 픽스처로
   생성한다.
3. poc-web 캐릭터·챕터 목록이 API에서 온다(하드코딩 삭제, `npm run build` 통과).
4. `RQC_DATABASE_URL` 설정 상태의 `uv run pytest -q` 전량 통과, `uv run ruff check .`이 §12.1
   기존 1건 외 새 오류 없음.
5. live provider smoke는 범위 밖이다 — 콘텐츠 byte-동일이 digest로 증명되고 구조 검증은 스텁·replay로
   충분하다. 필요하면 완료 후 별도 결정으로 1회.

## 13. 구현 페이즈

각 페이즈 끝에서 `pytest`(pg 포함) + `ruff`가 게이트다.

**Phase 0 — 베이스라인 재측정** (§12.1). 계획서에 기록한다.

**Phase 1 — 모듈 registry 수렴** (순수 리팩터, 파일 경로 유지, 거동 불변)
- `domain/chapter/module_registry.py` 신설, `poc_api/chapters.py`·`chapter_progression.py`가 읽음
- `split_serde.py:92`의 `poc_api.chapters` 역방향 import 해소(§8.4)
- 계약 빌더에 `assets` 키워드 옵션 추가

**Phase 2 — 콘텐츠 저장소** (서빙 배선은 아직 안 바꾼다)
- `content_schema.py`(별도 MetaData), `migrations/env.py` target_metadata 조정
- alembic 0002: 콘텐츠 테이블 2개 + `chapter_runs.content_revisions` nullable 컬럼(inspect 가드)
  + fresh-path 마이그레이션 테스트(§11.2-3)
- publish CLI(`relationship-quest-content`), 포트·파일/pg adapter, 로더 파싱 분리, 계약 테스트
- `pg_content_clean` fixture(§11.3)

**Phase 3 — quest 저작 + 서빙 배선 교체**
- quest JSON 2개, `R5_CHARACTER_PINS` 삭제, lazy 팩토리(§9.5)
- 자산 주입 seam 3곳 신설(§9.2), pin 쓰기·읽기 경로 전체(§9.3)
- carryover quest 순서(§9.4), 평가 arm parity 갱신(§9.5), `apiKeyEnv` 키 배선(§9.6)
- `test_serving_reads_no_files`

**Phase 4 — 카탈로그 API + 프론트 + 실증**
- `GET /v1/characters`(지연 구성, §10.3), 프론트 교체(§10.2), 합성 픽스처 캐릭터 실증(§12.4-2)

## 14. 알려진 함정

1. **content_hash는 publish 시점 파일 raw bytes로 한 번만 계산한다.** 저장 후 재직렬화로
   재계산하면 Golden·Langfuse parity가 정상 데이터에서도 전량 깨진다(§5.2).
2. **0001은 살아있는 `schema.py`를 물질화한다.** chat metadata에 테이블을 추가하면 새 DB와 기존
   DB의 경로가 갈라진다(§11.1).
3. **`_RUN_FIELD_COLUMNS`는 전이 화이트리스트가 아니다** — create 쓰기와 스냅샷 읽기가 공유한다.
   `content_revisions`를 넣으면 `create_run`이 KeyError로 깨진다(§9.3).
4. **`chapterAssetId`는 지금까지 값이 검증되지 않던 필드다.** revision으로 승격하는 순간 오타가
   pointer 불일치로 이어지는데, 이를 감지하는 지점은 publish 검증과
   `tests/test_chapter_template_assets.py:19,38` 두 곳뿐이다(§5.3).
5. **pointer 이동은 진행 중 run에 영향을 주면 안 된다.** pin 기반 rehydration + 파이프라인 캐시 키가
   그 보증이며, 둘 다 있어야 성립한다(§9.3).
6. **서빙 경로는 자산을 명시 주입하지 않는다** — seam을 만들기 전에 `test_serving_reads_no_files`를
   쓰면 반드시 실패한다(§9.2).
7. **`PocPipelineFactory`가 캐릭터를 기동 시 열거하면** 새로 publish된 캐릭터가 프로세스 수명 동안
   보이지 않는다(§9.5).
8. **기본 pytest는 DB를 검증하지 못한다.** pg 마커 74건이 조용히 skip된다(§12.1).
9. **`poc_api.app` import는 프로바이더·DB를 건드리면 안 된다**(§10.3).
10. **콘텐츠 테이블은 `pg_clean`이 비우지 않는다** — 전용 fixture와 픽스처 네임스페이스가 필요하다(§11.3).
11. **평가 arm과 서빙 arm의 프로필 pin 일치**를 잃지 않도록 테스트를 갱신한다(§9.5).
12. `.env`의 key를 로그·artifact·대화에 출력하지 않는다. publish 보고에 콘텐츠 본문을 덤프하지 않는다.
13. 기존 Golden·평가 run은 삭제·덮어쓰기 금지다. quest 도입이 그 자산의 pin을 바꾸지 않는다.
