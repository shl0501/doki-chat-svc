# 구 콘텐츠 경로 퇴역 설계

- 작성일: 2026-08-15
- 상태: Accepted — implemented 2026-08-15
- 대상: split 서빙·워커 재수화·챕터 진행·기본 테스트가 읽는 콘텐츠 정본
- 선행:
  - `docs/superpowers/specs/2026-08-13-content-schema-v2-design.md`
  - `docs/superpowers/plans/2026-08-13-content-runtime-definitions-db-v2.md`
  - `docs/superpowers/specs/2026-08-15-hexagonal-application-boundary-design.md`
    (이번 작업의 선행 조건은 아니다. 금지 import 목록만 나중에 맞춘다.)

## 1. 결론

제품 인스턴스의 정본은 이미 JSON revision이다. 문제는 같은 값이 파이썬 폴백에도
남아, 서빙·평가·진행이 서로 다른 길을 탄다는 점이다.

이번 작업은 그 폴백을 **삭제하지 않고 퇴역**한다.

- 살아있는 경로는 quest pointer → quest-v2 → `ChapterDefinition.to_contract()` +
  `split_prompt_bundle` + run pin만 본다.
- Golden v1~v4, 결합형 prompt 파일, quest-v1 JSON, 평가 문서는 git에 남긴다.
- 결합형 러너를 되살려 돌리지 않는다. 보관이지 재실행이 아니다.

커널 타입과 정산 알고리즘은 코드에 남는다. 바뀌는 것은 인스턴스를 어디서
읽느냐뿐이다.

## 2. 목표와 비목표

### 2.1 목표

- 카탈로그, `create`, 턴, 워커 재수화, 챕터 진행, 기본 pytest가 구 경로로 떨어지지 않는다.
- pin 없는 run, quest-v1 binding, `chapter_asset` 포인터 조회는 거절한다.
- 현재 pointer로 빈 pin을 채우지 않는다.
- 왕다경 팩이 한서윤 전용 `module_registry` 3 ID 없이 같은 커널로 돈다.
- 역사 콘텐츠 파일은 삭제·덮어쓰기 하지 않는다.

### 2.2 비목표

- Golden v1~v4와 결합형 `live.py`를 계속 실행 가능하게 유지하지 않는다.
- 진행 중 run의 pin된 콘텐츠를 publish로 바꾸지 않는다.
- 정산 순서, `ChapterContract`/`GateTable` 타입, 라우터 전략 구현을 JSON으로 옮기지 않는다.
- `frames.py` 결합형 문안을 제자리 수정하지 않는다. 제품이 호출하지 않으면 충분하다.
- 어드민 UI, pin 없는 run backfill, 헥사고날 패키지 rename을 하지 않는다.

## 3. 범위에 드는 잔여와 들지 않는 보관물

### 3.1 살아있는 경로에서 끊을 것

| 잔여 | 현재 역할 | 퇴역 후 |
|---|---|---|
| `chapter_assets_for_chapter()` | quest-v1 / pin 없는 run이 `chapter_asset` 포인터를 조회 | 호출 금지. 함수는 제품 import가 끊긴 뒤 삭제 |
| `first_meeting_contract()` / `first_date_contract()` / `some_date_contract()` | 한서윤 3챕터 게이트 리터럴 | 제품·기본 테스트가 `to_contract()`만 사용. 함수는 import가 끊긴 뒤 삭제 |
| `module_registry._MODULES` | 카탈로그·진행·serde 폴백 | 서빙이 읽지 않음. 모듈은 import가 끊긴 뒤 삭제 |
| `SplitPromptCompiler` bundle 없는 분기 | `_LEGACY_SERVICE_CONTRACTS` 등 한글 fallback | bundle 필수. fallback 본문은 컴파일 경로에서 제거 |
| `create` / `_rehydrate` / 워커의 pin 없는 폴백 | 현재 quest pointer로 빈 pin을 채움 | 실패 |
| `ChapterProgressionStore`의 `chapter_module()` | 한서윤 3 ID만 허용 | pin된 quest 배열의 선행 목록 |
| `_REQUIRED_PREDECESSOR_CHAPTER_IDS` 서빙·진행 호출 | 한서윤 고정 시퀀스 | `QuestSpec.predecessors`만. 테이블은 평가 보관용으로 남을 수 있으나 새 호출 금지 |
| 결합형 CLI 기본값 (`--bundle core-dating-...`) | 옛 러너 실행 | retired 종료 |

### 3.2 디스크에 남기고 제품이 읽지 않을 것

- `data/evaluation/core-chapter-golden-v1` ~ `v4.0.0` 및 `core-seed-*`
- `data/prompts/core-dating-*.json` 18개
- `data/quests/han-seoyun-quest-v1.json`, `data/quests/wang-dagyeong-quest-v1.json`
- `data/quests/wang-dagyeong-quest-v2.json` (포인터가 v3를 가리키는 불변 이력)
- `docs/evaluations/`의 결합형·구 pin live 기록
- `src/.../application/author_turn.py`, `prompting/builder.py`,
  `evaluation/live.py`, `evaluation/chapter_live.py`,
  `adapters/observability/langfuse_prompt.py` — 파일을 지우지 않는다. 기본 CLI와
  제품 조립이 호출하지 않는다.

### 3.3 정본으로 남는 것

- quest pointer (`han-seoyun` → `han-seoyun-quest-v2`, `wang-dagyeong` →
  `wang-dagyeong-quest-v3`)
- `data/chapter_definitions/*`, `data/split_prompt_bundles/*`,
  `data/chapters/*` (자산 **본문**. 자산 **포인터**가 아니다)
- 현행 split Golden (`core-split-chapter-golden-v5.3.1` 이후,
  `core-first-date-golden-v0.2.0` 이후, `core-some-date-golden-v0.2.0` 이후)
- `ChapterDefinition.to_contract()`, 정산기, JSON 스키마 검증

`data/pointers`의 `chapter_asset` 세 줄은 읽히지 않으면 해롭지 않다. 이번 작업에서
포인터 manifest를 꼭 편집할 필요는 없다. 새 코드가 `pointer("chapter_asset", …)`를
호출하지 않으면 충분하다.

## 4. 소유권과 데이터 흐름

| 대상 | 정본 | 변경 방식 |
|---|---|---|
| 캐릭터의 현재 플레이북 | quest pointer | publish로 화살표 이동 |
| 챕터 게이트·장면·번들 binding | chapter definition revision | 새 revision 파일 |
| writer/assessor/final 문안 | split prompt bundle revision | 새 revision 파일 |
| 장면 사실·관계 정본 | chapter asset **definition** | 새 revision 파일 |
| 이미 열린 run의 콘텐츠 | `chapter_runs.content_revisions` | create 때 한 번 기록 |
| 정산 알고리즘·닫힌 타입 | 코드 | 코드 배포 |

```text
pointer(quest, characterId)          # 새 run·카탈로그만
  → quest-v2
  → chapter definition + bundle + chapter_asset 본문
  → ChapterContract + SplitPromptCompiler(bundle=...)
  → run pin
  → 이후 턴·워커·진행은 pin과 그 quest revision만
```

재실행 규칙:

- 카탈로그와 `create`는 현재 quest pointer를 본다.
- 이미 열린 run은 pointer를 다시 보지 않는다.
- ch1 PASS 뒤 ch2 `create`는 **새 run**이므로 그때의 pointer를 본다.
- pin 없는 행을 현재 pointer로 채우면 대화 도중 콘텐츠가 바뀐다. 금지.

## 5. 실패 동작

| 상황 | 동작 |
|---|---|
| 새 run인데 quest binding에 `chapterRevision`이 없다 | 기존 `create` 오류 매핑으로 4xx. `chapter_module` 폴백 없음 |
| pin 없는 run 재수화 (API 또는 워커) | 실패. 현재 pointer / `chapter_assets_for_chapter`로 채우지 않음 |
| compiler에 `SplitPromptBundle`이 없다 | `ValueError`. 레거시 문안으로 컴파일하지 않음 |
| 결합형 live CLI | 종료 코드 ≠ 0, 메시지는 retired. provider를 호출하지 않음 |
| 진행 대상 챕터가 pin된 quest 배열에 없다 | 진행 거부. 글로벌 한서윤 테이블로 통과시키지 않음 |

정산 결과 어휘(PASS/HOLD/FAIL, act)는 그대로다. HTTP 공개 계약의 성공 경로 DTO도
그대로다. 바뀌는 것은 구 경로로 조용히 성공하던 호출이 실패하는 것이다.

로컬/운영 DB에 pin 없는 옛 run이 있으면 이 작업 이후 읽을 수 없다. backfill은
범위 밖이다. POC에서 그 run을 다시 열려면 새 run을 만든다.

## 6. 단계

한 설계, 세 번의 검증 가능한 절단이다. 다음 단계로 넘어가기 전에 그 단계의
테스트가 기본 스위트에 있어야 한다.

### 6.1 1단계 — 런타임 차단

서빙과 워커가 폴백을 타지 않게 한다.

- `PocRunStore.create` / `_rehydrate`는 `binding.chapter_revision`과 pin의
  `chapter_definition`·`split_prompt_bundle`이 있을 때만 파이프라인을 연다.
- `chat_worker` / `chat_generation_worker`의 `_pins()`가 빈 `content_revisions`를
  pointer로 채우는 분기를 제거한다.
- 카탈로그는 이미 definition이 있으면 그걸 읽는다. definition이 없는 quest 항목은
  `module_registry`로 채우지 않고 그 캐릭터/챕터를 빼거나 생성 불가로 표시한다.
  현행 ACTIVE pointer는 둘 다 quest-v2이므로 카탈로그가 비면 안 된다.

### 6.2 2단계 — 평가·테스트를 definition으로

기본 테스트와 진행이 파이썬 빌더를 정본으로 쓰지 않게 한다.

- `first_meeting_contract()`를 기대값으로 읽는 테스트를
  `data/chapter_definitions` + `to_contract()`로 옮긴다.
- `ChapterProgressionStore`는 `chapter_module` 대신 해당 playthrough가 pin한
  `QuestSpec.predecessors` / `entry_stage`를 읽는다.
- `modular_frames`의 선행 검증이 글로벌 `_REQUIRED_PREDECESSOR_CHAPTER_IDS`를
  쓰면 왕다경 챕터가 거부된다. 서빙·모듈러 컴파일이 quest 선행을 받게 한다.
- 결합형 CLI 엔트리는 retired로 거절한다. `evaluation/live.py` 파일은 남긴다.

### 6.3 3단계 — 제품 import에서 폴백 제거

이중 정본이 다시 못 붙게 한다.

- `SplitPromptCompiler`는 `bundle`이 없으면 생성 또는 컴파일이 실패한다.
- `_LEGACY_SERVICE_CONTRACTS`, `_r5_assessor_contract`의 레거시 본문 조립,
  `SHOW_BEGINS_TURN_BLOCKS` 기본값은 컴파일 경로에서 제거한다. beat 문안은
  bundle `beatInstructions`만 쓴다.
- `application/`, `poc_api/`, `chat_worker/`, `chat_generation_worker/`가
  `first_meeting_contract`, `chapter_module`, `chapter_assets_for_chapter`를
  import하지 않는다. 아키텍처 테스트로 고정한다.
- 위 심볼을 `src/`의 제품 모듈이 더 이상 쓰지 않으면 함수/모듈을 삭제한다.
  역사 JSON은 삭제하지 않는다.

## 7. 테스트

단계마다 기본 스위트(`uv run pytest -q`, 도커 없는 경로)가 초록이어야 한다.

1단계:

- 한서윤·왕다경 quest-v2 create → 턴 → 정산은 기존과 같다.
- `chapterRevision` 없는 quest로 create하면 4xx.
- pin 없는 persisted run 재수화는 실패하고, 현재 pointer 값으로 채워지지 않는다.
- 워커 재수화가 같은 pin 규칙을 쓴다.

2단계:

- 한서윤 게이트 숫자는 chapter definition JSON에서 읽힌다.
- 왕다경 `WANG_FIRST_MEETING_NIGHT_STORE` 진행이 레지스트리 없이 quest 배열로 통과한다.
- 결합형 CLI는 provider 없이 retired 종료한다.

3단계:

- 금지 import 아키텍처 테스트.
- bundle 없는 `SplitPromptCompiler` 실패.
- `uv run ruff check .`와 `uv run pytest -q` 통과.

기존 Golden v1~v4 파일 바이트는 이 작업이 바꾸지 않는다. 그들을 로드하는 테스트가
기본 스위트에 있으면, 로드만 하고 제품 컴파일러에 넣지 않거나, 그 테스트를 역사
마커로 옮긴다. 시나리오 본문을 고쳐서 통과시키지 않는다.

## 8. 완료 조건

1. 새 플레이와 워커가 definition / bundle / pin만 본다.
2. 구 경로로 떨어지는 제품 import가 없다.
3. 역사 콘텐츠 파일은 git에 남아 있다.
4. 왕다경 팩이 한서윤 레지스트리 없이 같은 커널로 돈다.

## 9. 이번 작업이 아닌 것

- 헥사고날 경계 이동 (`poc_api` → `application`). 별도 승인 설계.
- assessor topic 문안을 `FROM_CHAPTER_PREREQUISITE`로 일반화하는 일. 한서윤
  번들의 `MUSICAL` 문장은 그 챕터 콘텐츠로 허용한다. 공통 프레임/컴파일러에
  새 활동명을 넣는 것만 금지한다.
- pin 없는 운영 run backfill.
- Langfuse 옛 dataset 삭제.
