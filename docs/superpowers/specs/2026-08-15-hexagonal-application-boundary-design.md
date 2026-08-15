# chat-svc 헥사고날 애플리케이션 경계 설계

- 작성일: 2026-08-15
- 상태: APPROVED — 2026-08-15 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-15-hexagonal-application-boundary.md`
- 선행: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`,
  `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`,
  `docs/deployment/chat-svc-internal-api.md`
- 전제 코드: `poc_api/service.py`(`PocRunStore` ~2600줄)가 카탈로그·세션·턴·정산을
  한 클래스로 소유하고, `chat_worker` / `chat_generation_worker`가 `poc_api`를
  import한다. 공개 HTTP 계약은 바꾸지 않는다.

## 1. 목표

배포되는 조립층을 헥사고날 화살표에 맞춘다. 동작·계약·스키마는 그대로다.

한 줄: **워커와 HTTP는 `application` + `ports`만 보고, `poc_api`는 어댑터다.**

성공 조건은 파일 줄 수가 아니라 금지된 import가 사라지는 것이다.

```text
허용
  adapters/http (poc_api.app)     → application, ports
  adapters/worker (__main__, loop) → application, ports, adapters(자기 조합만)
  application                      → domain, ports
  domain                           → domain만
  adapters/storage|llm|content     → ports, domain
  tests                            → 피험 모듈. 워커 테스트는 poc_api를 안 본다

금지
  domain            → application | poc_api | adapters
  application       → poc_api | adapters.*
  chat_worker       → poc_api
  chat_generation_worker → poc_api
  adapters/storage|llm|content → poc_api
```

`application → adapters` 금지가 이 스펙의 핵심이다. 지금 `PocPipelineFactory`가
`adapters.llm.factory.build_author_client`를 직접 부르는 누수를 여기서 끊는다.

## 2. 범위

### 포함

- `PocRunStore` 유스케이스를 `application/` 서비스로 분할
- 파이프라인 조립의 **포트/구현 분리** (콘텐츠 해석은 application, provider 키/클라이언트는 adapter)
- 워커가 쓰던 `poc_api.service` / `poc_api.generation` 심볼을 `application`으로 이동
- HTTP는 얇은 매핑만 남김. `PocRunStore`는 한 주기 위임 껍데기
- 위 금지 import를 고정하는 테스트(아키텍처 테스트)

### 제외

- `poc_api` 패키지 rename (`chat_api` 등)
- 공개 HTTP 계약, DTO 키, 상태 코드, SSE 이벤트 어휘 변경
- 콘텐츠를 코드에서 DB로 승격 (오프닝 인사, `차성우`, `preset/cafe`,
  `module_registry` 한서윤 3 ID, `transcript.py` 선행 맵)
- 정산·관계 엔진·라우터를 콘텐츠화
- TTS/VOD 실어댑터
- `send_message` 인라인 경로 삭제 (평가가 씀. HTTP는 계속 `accept_message`만)
- `apps/poc-web` 변경

콘텐츠 하드코딩은 이번 주제가 아니다. §8이 왜 코드에 남는지와, 이 작업이
새 `chapter_id == "..."` 를 애플리케이션에 추가하지 않는다는 규칙만 적는다.

## 3. 계층

```text
[Platform]
    │ HTTP
[adapters/http]   poc_api/app.py, readiness.py
    │ 메서드 호출
[application]     catalog, journey, turn_intake, chapter_close, run_query,
                  assessment_input, pipeline (포트만)
    │ 포트
[domain]          SplitChapterRuntime, 정산, 엔진, 계약, 프롬프트 컴파일
[ports]           SplitRunRepository, ContentDefinitionSource,
                  StructuredAuthorClient, RoleClientFactory, TtsClient, MediaClient
    │ 구현
[adapters]        postgres, file/pg content, llm factory, worker loops
```

조합 루트(누가 구현을 꽂는가)는 프로세스 엔트리뿐이다.

| 프로세스 | 조합 루트 |
|---|---|
| API | `poc_api/__main__.py` → `app.py`의 store/factory 조립 |
| assessment-worker | `chat_worker/__main__.py` |
| generation-worker | `chat_generation_worker/__main__.py` |

엔트리가 `adapters.llm`으로 클라이언트를 만들고, `application` 생성자에 넘긴다.
`application`은 env, `.env`, `GEMINI_API_KEY`를 읽지 않는다.

## 4. application 모듈

한 모듈 = 한 유스케이스 묶음. 서로 도메인 객체를 넘겨도 되지만, HTTP dict를
만들어 순환 import 하지 않는다. 공유가 필요하면 `application/run_support.py` 한
곳에만 둔다(핸들 재수화, 히스토리 변환, 오프닝 조회).

| 모듈 | 책임 | 가져올 현재 심볼 |
|---|---|---|
| `catalog.py` | 발행 팩 목록·단건 | `list_characters`, `character_catalog` |
| `journey.py` | 여정, 세션 open/resume, carryover, playthrough 조회 | `character_journey`, `resume_or_create_session`, `create`의 세션 부분, `carryover_options`, `playthrough_*` |
| `turn_intake.py` | 일반 턴 접수(202)와 평가용 동기 `send_message` | `accept_message`, `send_message`와 그 복구 가지 |
| `chapter_close.py` | `/finalize`와 정산 배리어 | `finalize`, `_handle_final*`, `_resume_settlement` |
| `run_query.py` | run 조회, generation events, 공개 DTO | `get`, `generation_events`, `_dto` |
| `assessment_input.py` | 커밋된 턴 → assessor 입력 | `build_assessment_prompt_input`, `pass_archive_of` |
| `pipeline.py` | revision → `SplitModelPipeline` (이미 받은 클라이언트) | `PocPipelineFactory.make`의 순수 조립 |
| `run_support.py` | `RunRecord` 핸들, `_rehydrate`, `_history_from_turns`, `opening_line_for` | 동명 심볼 |
| `errors.py` | 유스케이스 예외 | `PocGenerationFailure`, `PocFinalBarrierTimeout`의 정본 |

클래스 이름에서 `Poc`를 뺀다. HTTP 껍데기는 옛 이름을 한 주기 re-export한다.

```text
GenerationFailure          구 PocGenerationFailure
AssessmentBarrierTimeout   구 PocFinalBarrierTimeout
PipelineFactory            구 PocPipelineFactory의 조립 절반
RunStore                   구 PocRunStore 위임 껍데기 (아래 §6)
```

`create`(챕터 run INSERT)는 세션 유스케이스에 둔다. 카탈로그가 run을 만들지 않는다.

## 5. 파이프라인 조립 — 포트로 자른다

지금 `poc_api/generation.py`는 두 일을 한 클래스가 한다.

1. quest revision으로 persona·프로필·번들·컴파일러를 묶는다 (application)
2. `load_dotenv` + `apiKeyEnv`로 LLM 클라이언트를 만든다 (adapter)

자를 포트:

```text
ports/author.py 에 추가 (새 파일 남발 금지, 기존 author 포트에 둔다)

@dataclass
class RoleClients:          # dialogue / assessor / final
    ...

class RoleClientFactory(Protocol):
    def clients_for(self, bundle: SplitPromptBundle | None) -> RoleClients: ...
```

`RoleClients` 정본은 포트다. application과 adapter가 같은 타입을 쓴다.

- 구현은 `adapters/llm/factory.py` 근처. 현행 `build_role_clients`를 이 프로토콜에 맞춘다.
- `application/pipeline.py`는 `ContentDefinitionSource` + `RoleClientFactory`만 받는다.
  표시 이름 상수는 생성자 인자로 주입한다.
- 워커 `__main__`과 `poc_api.app`이 `RoleClientFactory` 구현을 생성해 넘긴다.

`DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"`는 이번에도 상수로 남는다. 옮기는
위치만 `application/pipeline.py` (또는 조합 루트가 factory에 주입)다. 프로필
서비스 연동은 범위 밖이다.

## 6. HTTP 어댑터와 껍데기

`poc_api/app.py`는 라우트·헤더·예외→envelope·SSE 인코딩만 한다. 유스케이스
분기를 새로 넣지 않는다.

`poc_api/service.py`는 한 주기 **위임 껍데기**다.

- 공개 메서드 시그니처는 유지한다. 기존 `tests/test_poc_*`가 한 번에 안 깨진다.
- 본문은 해당 `application` 서비스 호출이다.
- 새 로직을 껍데기에 추가하지 않는다.
- 워커는 껍데기를 import하지 않는다. 테스트 중 HTTP가 아닌 유스케이스 테스트는
  점진적으로 `application`을 직접 부른다. 강제 일괄 이전은 하지 않는다.

`poc_api/generation.py`는 `PipelineFactory` / `RoleClients` re-export만 남기거나
삭제한다. 워커가 여기를 보면 실패다.

`poc_api/chapters.py`는 이미 `module_registry` 별칭이다. 이번 작업에서 삭제하지
않는다. HTTP/application이 새 코드에서 `poc_api.chapters`를 추가 import하지 않으면
된다.

`poc_api/readiness.py`는 프로브 어댑터로 둔다. application으로 올리지 않는다.

## 7. 워커

assessment-worker가 바꿔야 하는 import:

```text
poc_api.generation.PocPipelineFactory
  → application.pipeline.PipelineFactory
    + adapters의 RoleClientFactory를 __main__에서 주입

poc_api.service.build_assessment_prompt_input
poc_api.service.pass_archive_of
  → application.assessment_input
```

generation-worker:

```text
poc_api.generation.PocPipelineFactory
  → 동일

poc_api.service.DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS
poc_api.service.FINAL_BARRIER_POLL_SECONDS
poc_api.service.PocFinalBarrierTimeout
poc_api.service._history_from_turns
poc_api.service.pass_archive_of
  → application.errors / run_support / assessment_input
```

배리어 숫자 상수는 application에 둔다. 워커가 HTTP 패키지의 매직넘버를 읽지 않는다.

## 8. 코드에 남는 데이터 (이번 이관 대상 아님)

콘텐츠 정본은 git `data/` → `publish` → `content_definitions` / `content_pointers`다.
런타임 상태(전사, 장부, 잡)는 `runtime` 스키마다. **알고리즘은 코드다.**

의도적으로 코드인 것:

- 정산 해석기, 관계/토픽/목표 엔진, JSON 스키마, CAS 쓰기 분할
- 터미널 라우터 정규식 (오탐을 Golden 없이 넓히지 않음)

콘텐츠인데 코드에 남은 것 — **알고 남긴다. 이번 스펙이 옮기지 않는다:**

| 값 | 이유 |
|---|---|
| `module_registry` 한서윤 3 ID | quest-v1 / 평가 폴백. 왕다경은 definition 경로 |
| `CHAPTER_OPENING_LINE` | revision 제자리 수정이 publish를 중단시켜 모듈 메타로 둠 |
| `차성우` | 유저 프로필 조회 없음 |
| `preset/cafe` | 미디어 스텁 |
| `transcript.py` 한서윤 선행 맵 | quest 배열이 정본. 레거시 평가 경로 |
| `policy.meeting_context_fact` 카페 문장 | 정의 override가 없는 레거시 폴백 |

이 작업의 규칙: **application에 새 챕터 ID 리터럴을 추가하지 않는다.**
소개/우연은 이미 정의의 `meetingContexts`를 읽는다. 그 분기를 카페 ID로 되돌리지 않는다.

## 9. 테스트

동작 회귀: 기존 `tests/test_poc_*`, 워커 테스트, 왕다경 팩 테스트를 그대로 통과시킨다.
껍데기 때문에 대부분 경로가 유지된다.

새로 넣는 아키텍처 테스트 하나 (`tests/test_hexagonal_boundaries.py`):

1. `chat_worker` / `chat_generation_worker` 소스에 `relationship_quest_chat.poc_api` 문자열이 없다
2. `domain/` 소스에 `application` / `poc_api` / `adapters` import가 없다
3. `application/` 소스에 `poc_api` / `adapters` import가 없다
4. `adapters/storage`, `adapters/llm`, `adapters/content`에 `poc_api` import가 없다

조합 루트(`poc_api/app.py`, `poc_api/__main__.py`, `poc_api/generation.py`가 남는다면
그 파일, 워커 `__main__.py`)는 3의 검사에서 제외하지 않는다 — `app.py`는
`application`을 호출하고 `adapters`로 조립할 수 있으므로, 검사 3은
`application/` 패키지 트리만 대상으로 한다. `poc_api/app.py`는 application이 아니다.

유스케이스를 `application`에서 직접 부르는 테스트는 옮겨도 되고 껍데기를 통해도
된다. 계약(202, finalize, 왕다경 `meetingContext`)이 깨지지 않으면 충분하다.

## 10. 이전 순서

한 방향, 동작 유지.

1. 예외·상수·`build_assessment_prompt_input` / `pass_archive_of` / `_history_from_turns`를
   `application`으로 옮기고, `poc_api.service`는 re-export. 워커 import를 돌린다.
   아키텍처 테스트 1번이 여기서 초록이 된다.
2. `RoleClientFactory` 포트 + adapter 구현. `PipelineFactory`를 `application/pipeline.py`로
   옮긴다. `application`에서 `adapters.llm` import가 사라진다.
3. 유스케이스 모듈로 `PocRunStore` 본문을 옮기고 껍데기가 위임한다.
4. `app.py`가 새 서비스를 직접 호출해도 되고, 껍데기를 유지해도 된다. 새 분기를
   `app.py`에 넣지 않는다.
5. 아키텍처 테스트 전체 + 기존 스위트.

1에서 워커가 이미 `poc_api`를 안 보면, 3이 커져도 워커는 안전하다.

## 11. 실패·에러

예외 타입과 `stage` / `turn_unchanged` 의미는 그대로다. HTTP 매핑 표는
`app.py`에 남는다. application은 HTTP 상태를 모른다.

배리어 타임아웃은 계속 application 예외다. 워커와 finalize가 같은 타입을 쓴다.

## 12. 완료 정의

- §1 금지 import가 아키텍처 테스트로 빨강/초록이 갈린다
- `uv run pytest -q` (기본 스위트) 통과
- 공개 계약 문서 변경 없음
- `PocRunStore`에 신규 유스케이스 본문이 없다 (위임만)

구현 플랜: `docs/superpowers/plans/2026-08-15-hexagonal-application-boundary.md`
