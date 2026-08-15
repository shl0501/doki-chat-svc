# application 서비스 직접 테스트 설계 (백로그 4)

- 작성일: 2026-08-15
- 상태: DRAFT — 구현 플랜
  `docs/superpowers/plans/2026-08-15-application-service-tests.md`
- 선행: `docs/superpowers/specs/2026-08-15-application-collaborator-split-design.md` §2 #4
- 전제 코드: `feat/hexagonal-application-boundary` (`8475a24` 이후).
  계층 화살표·RunHandle·HTTP 예외 표는 잠겼다. 테스트는 아직 껍데기만 탄다.

## 1. 문제

유스케이스는 `CatalogService` / `JourneyService` / `TurnIntake` / `ChapterClose` /
`RunQuery`에 있다. 테스트는 거의 전부 `PocRunStore(...)`로 들어간다.

```text
tests/test_poc_*  ──▶  PocRunStore.create / send_message / finalize
                         └─ 위임만 함 ──▶ application 서비스
```

껍데기를 지나는 동작 테스트는 이미 많다. 빠진 것은 **파사드 없이 서비스를
조립하고 공개 메서드를 부를 수 있다는 증명**이다.

지금 조립 20줄은 `poc_api/service.py`에만 있다. 테스트를 옮기려면 그 배선을
복제하거나 `store._turns`를 뚫어야 한다. 전자는 조립이 둘, 후자는 파사드에
계속 묶인다.

공개 메서드 `TurnIntake.replay` / `ChapterClose.handle_final`은
`send_message` / `finalize` 안에서만 호출된다. 프로토콜이 생긴 뒤에도 직접
호출 테스트가 없다.

## 2. 목표

한 줄: **조립은 application이 하고, 테스트는 서비스를 직접 부른다.
`test_poc_*`는 지우지 않는다.**

```text
tests/test_application_services.py
  FileContentSource + InMemorySplitRunRepository   (테스트가 adapter를 꽂음)
  assemble_application(...)                        (application, adapter 모름)
  catalog.list_characters()
  journey.create(...)
  turns.send_message(...) / turns.replay(...)
  close.finalize(...)
```

`PocRunStore`는 같은 `assemble_application`을 호출하는 HTTP 껍데기로 남는다.
`_repository` / `_runs` 별칭은 기존 `test_poc_*`가 깨지지 않게 유지한다.

## 3. 고르지 않은 것

| | 방법 | 버리는 이유 |
|---|---|---|
| A | `store._turns.replay(...)` | 파사드가 있어야 한다. 4번을 풀지 못함 |
| B | 테스트 헬퍼가 배선을 복제 | 조립 정본이 둘 |
| **C** | **`assemble_application`을 application에 둔다** | 테스트와 파사드가 한 배선을 씀. adapter 기본값은 파사드에 남김 |

application은 `InMemorySplitRunRepository`를 import하지 않는다. 기본
in-memory 저장소는 `PocRunStore`의 adapter 정책이다. `assemble_application`은
`repository`를 필수로 받는다.

## 4. 모듈

| 모듈 | 역할 |
|---|---|
| `application/assembly.py` (신설) | `ApplicationServices` + `assemble_application` |
| `poc_api/service.py` | 기본 source/repo 선택 후 `assemble_application` 호출. 공개 메서드 시그니처 불변 |
| `tests/test_application_services.py` (신설) | 파사드 없이 서비스 공개 메서드 |
| `tests/test_hexagonal_boundaries.py` | 새 테스트 파일이 `poc_api`를 import하지 않는지 고정 |

`ApplicationServices` 필드:

```text
ctx: AppContext
handle: RunHandle
catalog: CatalogService
journey: JourneyService
query: RunQuery
turns: TurnIntake
close: ChapterClose
```

`assemble_application(*, pipeline_factory, content_source, repository,
assessment_mode=inline, final_barrier_timeout_seconds=..., include_debug=True)`

배선은 지금 `PocRunStore.__init__`과 같다. close를 만들고 turns에 넣은 뒤
`close.set_recovery(turns)`.

## 5. 추가하는 테스트 (몇 개, 전부가 아님)

기존 시나리오를 옮기지 않는다. 아래만 새로 고정한다.

1. `assemble_application`으로 `CatalogService.list_characters` — `han-seoyun`,
   `wang-dagyeong`. `PocRunStore` import 없음.
2. `JourneyService.create` 후 `characterId`/`chapterId`가 DTO에 있다.
   없는 캐릭터는 `CharacterNotFound` (`KeyError` 하위).
3. `TurnIntake.send_message(..., client_message_id=)` 뒤 **같은 rec로**
   `turns.replay(rec, id)` — 대사 동일, `debug` 경로가 아니라 DTO
   `characterDialogue` 동일, 관계 delta 전부 0. 없는 id는 `None`.
4. `ChapterClose.finalize` — 스크립트된 user-final + final dialogue로 한 번
   닫히고, 같은 `clientActionId` 재호출은 `replay`로 동일 결과(턴을 더 쓰지
   않음).

헬퍼 `application_services(...)`는 테스트 파일 안에만 둔다. production
테스트 팩토리를 `tests/` 밖으로 빼지 않는다.

`ScriptedPipeline` / `ScriptedPipelineFactory` / `simple_assessment`는
`tests/test_poc_live_generation.py`에서 재사용한다. 더블을 옮기지 않는다.

## 6. 하지 않는 것

- `test_poc_*` 일괄 이전·삭제
- `PocRunStore` 공개 시그니처 변경
- HTTP·DTO·SSE 변경
- 정산·배리어·replay 알고리즘 변경
- `set_recovery` 제거 (조립 전용으로 남김)
- Quest-only 포트로 `RunHandle` 더 줄이기
- `poc_api` rename

## 7. 완료 정의

- `PocRunStore.__init__`에 서비스 생성 로직이 없고 `assemble_application`만 호출
- `application/assembly.py`가 `poc_api`·`adapters`를 import하지 않음
- `tests/test_application_services.py`가 `poc_api`를 import하지 않음
- 위 4개 동작 테스트 통과
- 기존 `test_poc_*` · 워커 · 헥사고날 테스트 통과
- 공개 HTTP 불변
