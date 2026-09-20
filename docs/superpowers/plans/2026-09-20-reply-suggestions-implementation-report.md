# 추천 답변 구현 검증 보고서

## PR 분리 시점의 선행 의존성

이 PR은 기존 미커밋 locale 작업을 제외한 draft다. `0026_reply_suggestions`가 참조하는
`0025_release_chapter_locale` migration과 run/content의 locale 배선이 아직 main에 없다.
선행 locale 변경이 병합되기 전에는 이 PR 단독으로 배포하거나 병합할 수 없다.
PR checkout에서 Ruff는 통과했지만 `alembic heads`는 누락된 선행 revision 때문에 실패한다.
아래 전체 게이트 결과는 locale baseline을 포함한 원래 통합 worktree에서 얻은 결과다.
선행 변경 반영 후 본 PR에서도 serving·PostgreSQL 전체 게이트를 다시 실행해야 한다.


2026-09-20 기준, 서버·WEB 구현과 검증을 완료했다. iOS 변경은 사용자 요청으로 모두 되돌렸다. 격리 worktree에서 구현하고 controller가 계획·초안·변경 코드와 테스트를 직접 검토했다. GLM 실행 중단 후 사용자 지시에 따라 코딩 서브에이전트는 `opencode-go/deepseek-v4.1-flash`, effort `high`로 전환했다. 서비스 추론 모델은 `gemini-3.5-flash-lite`로 유지했다.

## 작업 위치와 검토 범위

변경은 `/Users/johnhuh619/.codex/worktrees/opening-reply-suggestions/` 아래의
`relationship-quest-chat`, `api-svc`, `frontend`, `backoffice` 네 checkout에 있다.
chat-svc와 frontend에는 시작 시 원본의 미커밋 변경을 복사한 baseline도 있으므로 전체
`git diff`를 전부 이번 기능 변경으로 해석하지 않는다. 작업 ledger의 baseline 목록·해시와
feature diff로 구분했다. 기존 versioned asset의 해시 변경은 0개다.

## 구현 범위

chat-svc가 추천 생성·프롬프트·모델 pin·저장·중복 방지를 소유한다. api-svc는 로그인 사용자와 기존 공개 `turnId`의 소유권을 읽기 전용으로 확인하고, 해당 turn의 확정 결과에서 기준 턴 번호를 구해 내부 요청을 전달한다. 추천 요청으로 대화방·run·새 사용자 턴을 만들지 않는다.

오프닝과 일반 응답, 한국어 FREE_CHAT에서 입력이 열려 있는 동안 추천 세 개를 제공한다. 10번째 게이트 턴처럼 입력이 닫힌 응답에는 추천을 만들지 않는다. WEB은 선택 문구를 입력창에 채우며 자동 전송하지 않는다. 전송·화면 전환·통화 종료 직후 이전 추천을 숨기고, 늦게 도착한 결과를 버린다. iOS는 사용자 요청으로 이번 구현에서 제외했다.

추천은 본 대화와 분리된 제한 용량을 사용하고, 정상 대화용 provider 용량을 남긴다. observer timeout이 생성 작업을 취소하지 않으며, 같은 run·기준 턴은 저장된 한 세트를 재사용한다. 다음 사용자 입력·finalize·run 종료 시 오래된 결과는 공개하지 않는다. SDK 취소 정리가 확인되지 않은 실행은 용량을 반환하지 않는다.

새 migration은 `0026_reply_suggestions`다. 새 frame·bundle·model config를 만들고 공식 `content_release bump`로 20개 chapter와 5개 quest를 발급했다. 기존 versioned asset과 실행 중 run의 pin은 유지한다. 역할이 없는 과거 profile은 `disabled`다. 새 optional role은 컴파일·저장·재수화 경계에서 일치 여부를 검증한다.

## 직접 리뷰와 회귀 검증

controller는 WEB에서 다른 turn 응답 수용, 동일 턴 중복 POST, 시간 예산 뒤 늦은 성공 수용을 실패 테스트로 재현한 뒤 수정했다. iOS 초안도 검토했으나 사용자 요청에 따라 해당 구현 전체를 되돌렸다. opening과 일반 응답의 취소·세대 검사를 보강했다. API에서는 잘못된 upstream 타입·bool 턴 번호·중복 항목·제어 문자를 거부하고, DB 조회를 포함한 2초 전체 예산을 검증했다.

서버 독립 리뷰 중 storage 용량 초과 분류와 저장된 실패 결과 반환을 보완했다. 점수 이력 10턴 제한은 현행 `CHAPTER_TURN_LIMIT=10`과 일치하므로 유효 이력을 누락하지 않는다. 구현은 공통 상수를 참조하도록 정리했다. SDK 정리 미확인 상태에서 종속 자원을 닫자는 제안은 실행 중 자원 해제 위험 때문에 채택하지 않았다.

## 검증 결과

| 대상 | 결과 |
|---|---|
| chat-svc 전체 serving gate | 3,739 passed, 3 skipped. 리뷰 보완 후 재실행 통과 |
| chat-svc 리뷰 회귀·아키텍처 | 70 passed, Ruff 통과 |
| 격리 PostgreSQL 전체 gate | 629 passed. 이후 실제 새 콘텐츠 pin→claim→finish 회귀 포함 28 passed. migration·publish·verify 통과, disposable DB 삭제 확인 |
| api-svc 전체 테스트 | 780 passed, 33 skipped |
| 공개 API 실제 route→service 연결 | 1 passed. 소유권·턴 binding·읽기 전용 확인 |
| api-svc 문서 gate | LLMWiki·agent skill 동기화 통과. 기존 문서 경고 3개 |
| WEB | 86 passed, build 통과, lint 오류 0개 |
| iOS | 사용자 요청으로 롤백. 수정 3개 복원·신규 2개 제거. 작업 전 iOS diff와 완전 일치 확인 |
| Backoffice eval-svc | 306 passed, 3 skipped, wheel 설치 검증 통과 |
| Backoffice authoring | 556 passed, Ruff 통과. 활성 5 quest·20 chapter import/검증 통과. controller 재실행 12 passed |

Gemini 합성 입력 live smoke 한 번에서 JSON schema와 추천 세 개를 확인했다. provider 1,394ms, 전체 1,400ms, input 260/output 26/total 286 tokens였다. 추천 원문과 키는 기록하지 않았다. 이 결과는 연결·구조화 출력 호환성 확인이며 품질이나 p95 측정 결과가 아니다.

## 남은 출시 검증

실제 대표 입력 300개 이상, 사람의 usable-set 판정, 동일 시작 상태의 후보별 독립 득점 검증, 배포 리전·동시성에서 cold/prefetch 지연 측정은 수행하지 않았다. eval-svc에 실패 표본과 provenance를 포함하는 검증·보고 도구와 rubric을 마련했다. 자동 테스트만으로 점수 개선·한국어 품질·목표 p95를 충족했다고 판단하지 않는다.

운영 migration·콘텐츠 발행·배포·기능 활성화는 수행하지 않았고, 두 서비스 플래그는 기본적으로 꺼져 있다. commit·push도 하지 않았다. 활성화와 rollback 절차는 [runbook](../../runbooks/reply-suggestions-rollout.md)을 따른다.
