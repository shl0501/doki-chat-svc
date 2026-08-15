# application 협업 객체 분리 설계

- 작성일: 2026-08-15
- 상태: DRAFT — 사용자 검토 대기. 구현 플랜
  `docs/superpowers/plans/2026-08-15-application-collaborator-split.md`
- 선행: `docs/superpowers/specs/2026-08-15-hexagonal-application-boundary-design.md`
- 전제 코드: `feat/hexagonal-application-boundary`. 계층 화살표는 잠겼고,
  `PocRunStore`는 위임 껍데기다. 남은 결합은 `ContextBound`와 turn/close 교차 호출이다.

## 1. 목표

파일 분할 뒤에 남은 **능력 공유**를 끊는다. 카탈로그가 정산 메서드를 보지 않고,
턴 접수가 close의 private을 부르지 않는다.

한 줄: **핸들은 `RunHandle`, 정산 대기는 close, 재시도는 공개 메서드.**

공개 HTTP·DTO·SSE는 그대로다. 동작은 옮기기만 한다.

## 2. 남은 묶임 백로그 (4개)

이 문서가 네 항목의 정본이다. **이번 사이클은 1+2만** 한다. 둘은 같은 문제다.

| # | 묶임 | 증상 | 사이클 |
|---|---|---|---|
| 1 | `ContextBound` (~900줄) | 재수화·파이프라인 캐시·배리어·정산이 모든 서비스에 보임. `CatalogService`도 `_resume_settlement`를 부를 수 있음 | **이번** |
| 2 | `TurnIntake` ↔ `ChapterClose` | `bind_turns` 뒤 `_replay` / `_handle_final` 교차 호출. 한쪽을 빼먹으면 `assert` | **이번** (1과 동일) |
| 3 | `poc_api/app.py` ~1100줄 | 라우트마다 같은 예외→envelope 복붙. 계층 결합은 아님 | **이번** (`2026-08-15-http-exception-system-design.md`) |
| 4 | 테스트가 `PocRunStore`만 탐 | 서비스 단위 테스트가 거의 없음. 1+2 뒤에 자연스럽게 follow | **다음** (`2026-08-15-application-service-tests-design.md`) |

3은 HTTP 표면 정리, 4는 1+2로 공개 메서드가 생긴 뒤에 껍데기를 우회하면 된다.
이번 사이클에 `app.py`를 줄이거나 `test_poc_*`를 일괄 이전하지 않는다.

## 3. 이번 사이클이 푸는 것

지금:

```text
CatalogService  ──┐
JourneyService  ──┤
TurnIntake      ──┼── ContextBound  (require, rehydrate, quest, pipeline,
ChapterClose    ──┤                 barrier, resume_settlement)
RunQuery        ──┘

TurnIntake.send_message
  → ChapterClose._handle_final / _retry_final / _resume_no_proposal_settlement
ChapterClose.finalize
  → TurnIntake._replay / _retry_pending_assessment
```

목표:

```text
RunHandle          load / rehydrate / quest / pipeline cache
  ↑ 생성자 주입
Catalog / Journey / Query / Intake / Close

TurnIntake  --공개-->  ChapterClose.handle_final
                       ChapterClose.retry_final
                       ChapterClose.resume_no_proposal
                       ChapterClose.await_barrier
                       ChapterClose.resume_settlement

ChapterClose --공개--> TurnIntake.replay
                       TurnIntake.retry_pending_assessment
```

`bind_turns`와 `assert self._turns is not None`은 없앤다. 생성자가 상대를
프로토콜로 받는다.

## 4. 모듈

| 모듈 | 이번 변경 |
|---|---|
| `application/run_handle.py` (신설) | `RunHandle`: `_require`, `_record`, `_sync`, `_rehydrate`, `_records_for`, `_quest*`, `_binding`, `_pipeline_for`. `AppContext`는 여기 또는 `run_support.py`에 남김 |
| `application/run_support.py` | `RunRecord`, `PendingAssessment`, 순수 헬퍼(`history_from_turns`, `axes`, meeting context). **`ContextBound` 삭제** |
| `application/chapter_close.py` | `_await_assessment_barrier`, `_resume_settlement`를 이 클래스 메서드로 이전. `finalize`는 `turns.replay` / `turns.retry_pending_assessment` 공개 호출 |
| `application/turn_intake.py` | `_replay`, `_retry_pending_assessment`를 공개 `replay` / `retry_pending_assessment`로. pending final은 `close.retry_final` 등 공개 호출 |
| catalog / journey / run_query | `ContextBound` 대신 `RunHandle` 필드를 들고, 쓰던 메서드만 호출 |

프로토콜 (같은 파일 또는 `application/collaborators.py`):

```text
class TurnRecovery(Protocol):
    def replay(self, rec: RunRecord, client_message_id: str | None) -> dict | None: ...
    def retry_pending_assessment(self, rec: RunRecord) -> None: ...

class ChapterSettlement(Protocol):
    def handle_final(...) -> dict: ...
    def retry_final(...) -> dict: ...
    def resume_no_proposal_settlement(...) -> dict: ...
    def await_assessment_barrier(...) -> None: ...
    def resume_settlement(self, rec: RunRecord) -> None: ...
```

`TurnIntake.__init__(..., settlement: ChapterSettlement)`
`ChapterClose.__init__(..., recovery: TurnRecovery)`

조립은 `PocRunStore.__init__`가 한다. 순환 생성: close를 먼저 만들고
`recovery=`를 나중에 넣거나, close에 `set_recovery` 한 줄. **private 교차 호출은 금지.**
`set_recovery`는 조립 전용이고 `finalize`는 이미 주입된 공개 메서드만 부른다.

카탈로그는 `RunHandle` 전체가 아니라 quest 조회만 있으면 된다. 이번엔
`RunHandle`을 그대로 주입한다(핸들이 정산 API를 갖지 않으므로 카탈로그가
settle을 볼 수 없다). Quest-only 포트로 더 줄이는 것은 다음이다.

## 5. 하지 않는 것

- `PocRunStore` 공개 시그니처 변경
- HTTP 계약, DTO, SSE
- `app.py` 에러 매핑 축소 (백로그 3)
- `test_poc_*`를 서비스 직접 호출로 일괄 이전 (백로그 4)
- 정산·배리어 알고리즘 변경
- `poc_api` rename
- 콘텐츠 승격

## 6. 완료 정의

- `ContextBound` 클래스가 없음
- `await_assessment_barrier` / `resume_settlement`가 `chapter_close.py`에만 있음
- `_replay` / `_handle_final` 같은 underscore 교차 호출이 없음
- `bind_turns` 없음
- `application` → `poc_api` / `adapters` 금지 테스트 유지
- 기존 `tests/test_poc_*`, 워커, 왕다경 팩, 헥사고날 테스트 통과
- 공개 HTTP 불변

## 7. 다음 사이클 (이 스펙이 기억만 함)

3. `app.py` — 예외 표는 `poc_api/http_errors.py`로 옮겼다. 라우트는 유스케이스 예외를 잡지 않는다.
4. 서비스 공개 메서드를 `application`에서 직접 부른다. 정본
   `docs/superpowers/specs/2026-08-15-application-service-tests-design.md`.
