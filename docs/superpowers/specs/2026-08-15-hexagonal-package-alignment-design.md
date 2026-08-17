# chat-svc 헥사고날 패키지·이름 정렬

- 작성일: 2026-08-15
- 상태: 구현 완료 — A~E 전부 main 착지(2026-08-16, `b55fde3`…`cff6707`). §16에 실행 결과·편차
- 선행: `docs/superpowers/specs/2026-08-15-hexagonal-application-boundary-design.md`
  (`poc_api` → `adapters/http`는 `46b8074`로 착지)
- 전제 코드: `main` @ `46b8074`. 계층 골격은 있고, 포트가 application
  스냅샷을 보며, 이름에 `split_` / `Poc` / `chat_worker` / `internal`이 남아 있다.

구현 플랜(페이즈당 하나):

| 페이즈 | 플랜 |
|---|---|
| A | `docs/superpowers/plans/2026-08-15-hexagonal-package-alignment-a-snapshot.md` |
| B | `docs/superpowers/plans/2026-08-15-hexagonal-package-alignment-b-names.md` |
| C | `docs/superpowers/plans/2026-08-15-hexagonal-package-alignment-c-split-prefix.md` |
| D | `docs/superpowers/plans/2026-08-15-hexagonal-package-alignment-d-legacy.md` |
| E | `docs/superpowers/plans/2026-08-15-hexagonal-package-alignment-e-observability.md` |

## 1. 목표

패키지와 심볼이 **현재 제품**을 말하게 하고, 헥사고날 화살표의 남은 역방향을 끊는다.

한 줄: **포트는 application을 보지 않고, 이름은 역할을 말한다.**

성공 조건은 새 기능이 아니라 금지 import와 이름 표가 잠기는 것이다. 공개 HTTP·DTO·SSE·
정산·엔진 알고리즘은 그대로다.

## 2. 범위

### 포함 (전 프로그램, 다섯 페이즈)

| # | 항목 | 페이즈 |
|---|---|---|
| 1 | `SplitChapterSnapshot` 등 스냅샷 타입을 domain으로 이동. 포트·storage가 application을 보지 않음 | A |
| 2 | domain의 `load_*` 파일 IO를 `adapters/content`로 이동 | A |
| 3 | `Poc*` / `DEFAULT_POC_*` / FastAPI title | B |
| 4 | `chat_worker` → `assessment_worker` | B |
| 5 | `adapters/internal` → `adapters/outbound` | B |
| 6 | HTTP 비석 (`chapters.py`, `generation.py`) 삭제 | B |
| 7 | 현행 경로의 `split_` 접두사 제거 | C |
| 8 | 결합형 Core 경로를 `legacy/`로 격리 | D |
| 9 | `adapters/observability`를 `evaluation/`로 이동 | E |

### 제외

- 공개 HTTP 경로, DTO 키, 상태 코드, SSE 이벤트 어휘
- 정산·관계 엔진·라우터·프롬프트 본문
- `apps/poc-web` 디렉터리·패키지명
- `tests/test_poc_*` 파일명 (본문 import만 페이즈를 따라간다)
- `docs/superpowers/**` 역사 스펙/플랜의 옛 경로 개명
- `evaluation/` 러너 파일명(`split_chapter_live.py` 등) — C에서 타입만 따라가고 파일명은 유지
- Langfuse 원격 prompt/dataset 이름
- `split_`를 콘텐츠 revision 문자열에서 제거 (`first-meeting-dialogue-writer-v1` 등은 불변)

## 3. 목표 계층

```text
허용
  adapters/http                  → application, ports, adapters(자기 조합만)
  assessment_worker /
  chat_generation_worker         → application, ports, adapters(자기 조합만)
  content_cli                    → ports, domain, adapters(자기 조합만)
  evaluation                     → application, ports, domain, adapters, legacy
  application                    → domain, ports
  domain                         → domain만
                      예외: domain/content/resolvers.py → ports.content_registry
  ports                          → domain만
  adapters/storage|llm|content|
           outbound              → ports, domain
  adapters/http                  → application, ports, adapters(조합)

금지
  domain            → application | adapters | evaluation | legacy
                      (ports는 resolvers.py만 허용)
  application       → adapters.* | evaluation | legacy
  ports             → application | adapters | evaluation
  adapters/storage|llm|content|outbound → application | evaluation | adapters.http
  assessment_worker / chat_generation_worker → adapters.http
```

`domain → ports`는 이번 프로그램에서 **끊는다.** 지금 `domain/content/resolvers.py`가
`ContentDefinitionSource`를 보는 것은 유지한다 — 리졸버는 포트 위의 순수 해석이라
예외로 남긴다. 그 외 domain 모듈은 포트를 import하지 않는다.

`LocalPersonaRegistry` 파일 읽기는 A가 아니라 **D**다. A는 `load_chapter_assets`와
계약/컴파일러의 파일 폴백만 옮긴다.

## 4. 별칭 규약

큰 rename은 **한 주기 별칭**을 남긴다.

```text
# 새 정본
class RunStore: ...

# 한 주기
PocRunStore = RunStore
```

규칙:

1. 정본은 새 이름이다. 새 코드는 새 이름만 import한다.
2. 별칭은 같은 모듈에 둔다. 패키지 이동은 구 패키지에 `__init__.py` re-export를 한 주기 둔다.
3. 별칭을 지우는 커밋은 이 프로그램의 다음 사이클이다. 같은 페이즈에서 만들지 않는다.
4. CLI 엔트리포인트는 새 이름을 추가하고 구 이름을 같은 함수에 묶어 둔다.
5. 아키텍처 테스트는 별칭 모듈의 import를 허용한다. 금지 대상은 **새 코드의 역방향**이다.

## 5. 페이즈 A — 스냅샷 화살표와 domain 파일 IO

### 5.1 스냅샷 타입

`application/split_runtime.py`에서 아래를 `domain/chapter/snapshot.py`로 옮긴다.
**이름은 A에서 바꾸지 않는다** (C의 일감).

```text
DialogueTurn
AssessmentSubmission
FinalProposal
BeatResolution
SplitChapterSnapshot
```

`SplitChapterRuntime`과 `SplitRuntimeViolation`은 application에 남긴다.

`SplitChapterRuntime.start()`의 “빈 스냅샷 조립”은 엔진을 쓰지 않는다. 그 본문을
`domain/chapter/snapshot.py:initial_snapshot(...)`로 추출하고, `start()`와
`adapters/storage/split_serde.py:snapshot_from_rows`가 둘 다 그걸 부른다.

```python
def initial_snapshot(
    run_id: str,
    *,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    template: CoreChapterTemplate | None = None,
    initial_state: RelationshipState | None = None,
    opening_dialogue: str | None = None,
) -> SplitChapterSnapshot: ...
```

검증 규칙(ch1만 암시적 STRANGER, 그 외는 entry stage 일치)도 이 함수가 소유한다.
serde는 `SplitChapterRuntime()`을 생성하지 않는다.

### 5.2 import 이동

| 모듈 | A 이후 import |
|---|---|
| `ports/split_run_repository.py` | `domain.chapter.snapshot.SplitChapterSnapshot` |
| `adapters/storage/split_serde.py` | snapshot 타입 + `initial_snapshot` (application 없음) |
| `adapters/storage/split_in_memory.py` | `domain.chapter.snapshot` |
| `adapters/storage/postgres/repository.py` | `domain.chapter.snapshot` |
| `application/split_runtime.py` | 같은 패키지 타입을 domain에서 재export하거나 직접 import |
| 워커·evaluation·application 서비스 | snapshot은 domain, runtime은 application |

application은 한 주기 동안 `split_runtime.py`에서 스냅샷 이름을 re-export한다.
기존 `from application.split_runtime import SplitChapterSnapshot`는 A에서 깨지지 않는다.

### 5.3 `load_chapter_assets`

`domain/chapter/template_assets.py`에 남는 것:

- `ActivityCandidate`, `ChapterPromptAssets`
- `parse_chapter_assets` (순수)

`adapters/content/chapter_files.py`로 옮기는 것:

- `load_chapter_assets`
- 파일 스캔·`_DEFAULT_CHAPTER_ASSET_DIRECTORY`

domain은 `load_chapter_assets`를 re-export하지 않는다 (adapters를 보면 화살표가 깨진다).

호출부:

| 지금 | A 이후 |
|---|---|
| `first_date_contract()` / `some_date_contract()` 파일 폴백 | `assets` 필수. 폴백 삭제 |
| `domain/prompting/split.py` 파일 폴백 | `assets` 필수. 폴백 삭제 |
| `split_serde.snapshot_from_rows` 파일 폴백 | 호출자가 `assets`를 넘긴다. serde는 파일을 열지 않는다 |
| evaluation / tests | `from adapters.content.chapter_files import load_chapter_assets` |

`first_meeting_contract()`는 원래 자산을 읽지 않으므로 시그니처를 바꾸지 않는다.

### 5.4 A의 아키텍처 테스트

`tests/test_hexagonal_boundaries.py`에 추가:

1. `ports/` → `application` import 없음
2. `adapters/storage`, `adapters/llm`, `adapters/content`, `adapters/internal`(또는 B 이후 outbound) → `application` import 없음
3. `domain/`에 `load_chapter_assets` 정의·import 없음
4. `domain/`에 `data/chapters` 경로 상수 없음

기존 금지(application → adapters, domain → application/adapters, 워커 → http)는 유지.

## 6. 페이즈 B — 역할 이름

동작 없이 이름만. 별칭 한 주기.

| 지금 | 정본 | 별칭 |
|---|---|---|
| `PocRunStore` | `RunStore` | `PocRunStore = RunStore` (`adapters/http/service.py`) |
| `DEFAULT_POC_USER_ID` | `DEFAULT_LOCAL_USER_ID` | 구 이름 = 새 이름 |
| `POC_WRITER_REGISTER` | `WRITER_REGISTER` | 구 이름 |
| `POC_ASSESSOR_VOCABULARY` | `ASSESSOR_VOCABULARY` | 구 이름 |
| `POC_MODEL_CONFIGS` | `MODEL_CONFIGS` | 구 이름 |
| `poc_response_context` | `response_context` | 구 이름 |
| FastAPI `title` | `Relationship Quest Chat API` | 없음 |
| `chat_worker` 패키지 | `assessment_worker` | `chat_worker`가 `assessment_worker`를 re-export |
| CLI `relationship-quest-chat-worker` | `relationship-quest-assessment-worker` | 구 CLI 유지 |
| `adapters/internal` | `adapters/outbound` | `adapters/internal` re-export |
| `adapters/http/chapters.py` | 삭제 | 없음 |
| `adapters/http/generation.py` | 삭제 | 테스트는 `application.pipeline.PipelineFactory` |

`PocPipelineFactory` / `PocRoleClients`는 이미 별칭이다. generation.py를 지울 때
테스트 import만 `PipelineFactory` / `RoleClients`로 돌린다. 새 별칭을 만들지 않는다.

`PocFinalBarrierTimeout` / `PocGenerationFailure`는 이미 application 별칭이다.
service.py re-export는 한 주기 더 둔다.

워커 패키지 이동 후 compose/Dockerfile/README/CLAUDE 라이브 경로는 새 CLI를 가리키고
구 CLI가 같은 엔트리임을 한 줄로 남긴다.

## 7. 페이즈 C — `split_` 접두사

현행 제품 경로만. 레거시 Core와 evaluation **파일명**은 건드리지 않는다.
`in_memory.py` 파일명은 D가 Core를 옮긴 뒤에만 쓸 수 있으므로 C는 뺏지 않는다.

| 지금 | 정본 | 파일 |
|---|---|---|
| `SplitChapterSnapshot` | `ChapterSnapshot` | `domain/chapter/snapshot.py` |
| `SplitChapterRuntime` | `ChapterRuntime` | `application/split_runtime.py` → `application/chapter_runtime.py` |
| `SplitRuntimeViolation` | `ChapterRuntimeViolation` | 위와 동일 |
| `SplitRunRepository` | `ChapterRunRepository` | `ports/split_run_repository.py` → `ports/chapter_run_repository.py` |
| `SplitRepositoryError` 및 하위 | `ChapterRepositoryError` 등 | 같은 파일 |
| `InMemorySplitRunRepository` | `InMemoryChapterRunRepository` | `split_in_memory.py` **파일명 유지** |
| `split_serde` 모듈 | `chapter_serde` | `adapters/storage/chapter_serde.py` |
| `application/split_generation.py` | `application/chapter_generation.py` | 클래스 `SplitModelPipeline` → `ChapterModelPipeline` |
| `domain/split_contracts.py` | `domain/chapter_output_contracts.py` | 스키마 상수 이름은 콘텐츠 계약이라 유지 |

`ports/split_managed_prompt.py`는 D가 `ports/managed_prompt.py`(레거시)를 옮긴 뒤에
이름을 가져갈 수 있다. C에서는 파일명·클래스명을 유지한다.

application/ports는 구 이름을 한 주기 re-export한다.

평가 모듈 `evaluation/split_*.py`는 import만 새 타입을 쓰고 파일명은 남긴다.

## 8. 페이즈 D — 레거시 Core 격리

결합형 런타임은 평가 회귀 자료다. 삭제하지 않고 `relationship_quest_chat/legacy/`로 모은다.

옮길 것:

| 지금 | D 이후 |
|---|---|
| `application/author_turn.py` | `legacy/author_turn.py` |
| `application/replay.py` | `legacy/replay.py` |
| `ports/managed_prompt.py` | `legacy/managed_prompt.py` |
| `ports/repository.py` | `legacy/repository.py` |
| `adapters/storage/in_memory.py` (`InMemoryCoreRunRepository`) | `legacy/in_memory.py` |

`application/__init__.py`는 `replay_core_chapter`를 export하지 않는다.
루트 `__init__.py`도 레거시를 공개 API로 내보내지 않는다.

evaluation의 `live.py` / `chapter_live.py`만 `legacy`를 import한다.
서빙 패키지(`application` 현행, `adapters/http`, 워커)는 `legacy` 문자열이 없다.

D 이후 `ports/managed_prompt.py` 자리가 비면, 같은 페이즈에서
`split_managed_prompt.py` → `managed_prompt.py`로 옮길 수 있다. 강제하지 않는다.
비우기만 하고 이름 승격은 별도 커밋이어도 된다.

`LocalPersonaRegistry` 파일 IO는 이 페이즈에서 `legacy/`로 따라간다. 현행 서빙은
`ContentDefinitionSource`만 쓴다.

## 9. 페이즈 E — observability는 평가 도구

`adapters/observability/`의 Langfuse prompt mirror는 서빙 driven adapter가 아니다.
evaluation CLI만 부른다.

| 지금 | E 이후 |
|---|---|
| `adapters/observability/langfuse_*.py` | `evaluation/observability/langfuse_*.py` |

서빙 `adapters/llm`의 `langfuse_tracing` 플래그는 그대로 둔다. 그건 provider
어댑터 옵션이지 prompt mirror가 아니다.

아키텍처 테스트: `adapters/http|storage|llm|content|outbound` → `evaluation` import 없음.

## 10. 테스트

동작 회귀: 각 페이즈 끝에 `uv run ruff check src tests`와 `uv run pytest -q`.
공개 계약 테스트(`test_poc_api_*`, `test_async_turn_output_api`)는 파일명을 바꾸지 않고
통과해야 한다.

아키텍처 테스트는 페이즈마다 **한 줄씩만** 늘어난다. 한 페이즈에서 다음 페이즈의
금지를 미리 넣지 않는다.

| 페이즈 | 새로 잠그는 것 |
|---|---|
| A | ports↛application, driven storage/llm/content↛application, domain에 load_chapter_assets 없음 |
| B | `chat_worker` 소스는 별칭 껍데기만, 본문은 `assessment_worker`. `adapters/internal`는 별칭 |
| C | 새 코드가 `SplitChapterRuntime` / `SplitRunRepository`를 정본 이름으로 쓰지 않음 — 별칭 모듈 제외. 강제 방법은 “정본 파일에 구 클래스 정의가 없다” |
| D | 서빙 패키지에 `legacy` import 없음. `application/__init__.py`가 replay를 export하지 않음 |
| E | driven adapters → evaluation 없음. `adapters/observability` 디렉터리 없음 |

## 11. 이전 순서

한 방향. 다음 페이즈는 이전 페이즈가 main에 착지한 뒤에만 시작한다.

```text
A 스냅샷·파일 IO
  → B 역할 이름 (Poc / worker / outbound / 비석)
    → C split_ 접두사
      → D legacy 격리
        → E observability 이동
```

C가 D보다 앞인 이유: 현행 이름을 먼저 바르고, 죽은 Core를 나중에 치운다.
`in_memory.py` 파일명 충돌을 C가 만들지 않는다.

B가 A보다 뒤인 이유: 화살표가 틀린 채로 패키지를 옮기면 두 번 고친다.

## 12. 실패·에러

예외 타입의 HTTP 매핑은 바꾸지 않는다. 이름을 바꿔도 `http_errors.py` 표는
별칭을 포함해 같은 타입을 가리킨다.

serde가 `assets` 없이 호출되면 A 이후 `SplitSerdeError`(또는 기존 타입)로 거절한다.
파일을 열어 복구하지 않는다.

계약 빌더에 `assets`를 안 넘기면 `TypeError`다. 테스트가 먼저 깨지도록 시그니처를
필수 인자로 바꾼다.

## 13. 문서

라이브 경로만 페이즈마다 고친다: `README.md`, `CLAUDE.md`, `apps/poc-web/README.md`,
`compose.yaml`, `docker/chat-svc.Dockerfile`, `docs/deployment/*`의 현행 엔트리.

제품 PRD(`docs/product/relationship-quest-character-chat-prd.md`)는 게임플레이
SSOT이므로 이 프로그램이 개명 표를 집어넣지 않는다. 계층 한 줄이 이미 있다.

## 14. Key Decisions

1. **제품 PRD가 아니라 superpowers 스펙.** 동작이 안 바뀐다.
2. **한 스펙, 다섯 플랜.** 페이즈는 독립 머지 단위다.
3. **별칭 한 주기.** 같은 페이즈에서 별칭을 지우지 않는다.
4. **스냅샷은 domain, 런타임은 application.** serde는 `initial_snapshot`만 본다.
5. **`load_chapter_assets`만 A에서 옮긴다.** `Local*` 파일 레지스트리는 D.
6. **`test_poc_*` 파일명과 `apps/poc-web`은 안 바꾼다.**
7. **`in_memory.py`는 D 전에 안 뺏는다.**
8. **evaluation 러너 파일명의 `split_`는 남긴다.**

## 15. PR Plan

| PR | 제목 | 의존 | 산출 |
|---|---|---|---|
| 1 | `refactor(domain): move chapter snapshot off application` | 없음 | A |
| 2 | `refactor(http): rename Poc and worker packages` | 1 | B |
| 3 | `refactor(runtime): drop split_ prefix from serving types` | 2 | C |
| 4 | `refactor(legacy): isolate combined core runtime` | 3 | D |
| 5 | `refactor(eval): move langfuse mirrors out of adapters` | 4 | E |

각 PR은 기본 스위트 초록이어야 머지한다. 라이브 생성·Golden 재실행은 요구하지 않는다.

## 16. 실행 결과 (2026-08-16)

| 페이즈 | 커밋 | 게이트 |
|---|---|---|
| A | `d3a337c` | 1733 passed |
| B | `3eef4b0` `a681f1d` `33c4f7b` `7650267` `3304d4d` | 1739 passed |
| C | `2c7d5f6` `6845937` `4294347` `ddc262c` | 1743 passed |
| D | `ea64ab7` `64d8207` `ce86b0e` `20932e2` | 1748 passed |
| E | `8e838ab` `cff6707` | 1751 passed |

스펙 본문과 다르게 결정한 것(다음 사이클이 재논의하지 않도록 기록):

1. **`Local*Registry` 4종은 `legacy/`가 아니라 `adapters/content/local_registries.py`.**
   §8의 "legacy로 따라간다"는 `LocalPersonaRegistry`가 author_turn 전용이라는 전제였는데,
   현행 평가 러너·Langfuse mirror·테스트가 쓴다. §5.3의 `chapter_files.py`와 같은 자리에
   두고 domain은 `PersonaParser`/`parse_*`만 남겼다. domain 경로 별칭은 없다(§5.3과 같은 이유).
2. **C 표 밖 두 이름도 함께 개명**: `PostgresSplitRunRepository → PostgresChapterRunRepository`,
   `SplitSerdeError → ChapterSerdeError`(별칭 유지). 같은 파일·같은 계층에서
   `InMemoryChapterRunRepository`만 바꾸면 비대칭이라서다.
3. **C 표 밖 `Split*`는 남겼다**: `SplitOutputValidationIssue/Error`,
   `SplitOutputInvalidAfterRepair`, `R5SplitGenerationContext`, `SplitCompiledPrompt`/
   `SplitPromptCompiler`/`SplitPromptKind`. `SplitPromptBundle`은 콘텐츠 kind라 대상이 아니다.
4. compose 서비스명 `chat-worker`는 유지(§6은 command만 새 CLI).
5. E 게이트에서 §3의 남은 세 행(domain↛evaluation|legacy, domain→ports는 resolvers.py만,
   application↛evaluation|legacy, ports↛adapters|evaluation)을 테스트로 잠갔다.

**별칭 삭제 사이클 완료(실행일 2026-08-16, 플랜
`docs/superpowers/plans/2026-08-16-hexagonal-alias-removal.md`, 커밋 `5c639b5`…`0951ed1`
— 코드 커밋 범위, 문서 마감 커밋은 그 다음).** 아래 목록은 그때 지운 것이다.

다음 사이클(별칭 삭제) 목록: `PocRunStore`·`DEFAULT_POC_USER_ID`·`POC_*`·
`poc_response_context`/`_poc_response_context`·`PocFinalBarrierTimeout`/`PocGenerationFailure`
re-export, `chat_worker/` 패키지·`relationship-quest-chat-worker` CLI, `adapters/internal/`,
`SplitChapterSnapshot`·`SplitChapterRuntime`·`SplitRuntimeViolation`·`split_runtime.py`,
`SplitRunRepository`·`SplitRepositoryError`·`split_run_repository.py`, `split_serde.py`·
`SplitSerdeError`, `InMemorySplitRunRepository`·`PostgresSplitRunRepository`,
`SplitModelPipeline`·`split_generation.py`, `split_contracts.py`, `split_managed_prompt.py`.
그때 `split_in_memory.py → in_memory.py` 파일명 승격도 함께 한다.

> **개정 (2026-08-17)**: `evaluation/`(observability 포함)과 `legacy/`는 서빙 distribution
> 밖 uv workspace 멤버 `packages/relationship-quest-eval`(import `relationship_quest_eval`)로
> 이동했다. 위 표의 두 행은 그 패키지를 가리킨다. 정본:
> `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md`.
