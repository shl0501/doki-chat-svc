# Durable finalization 라이브 검증 — 2026-09-07

변경한 api-svc와 chat-svc를 새 이미지로 빌드하고, 격리된 로컬 컨테이너에서 실제 Gemini 호출과 장애 주입을 포함한 5개 시나리오를 검증했다. 모두 통과했으며, 최종 DB·작업 상태 확인 72개 항목에서도 실패가 없었다. 이번 실행에서 애플리케이션 코드를 추가 수정하지 않았다.

| 시나리오 | 실제 결과 |
| --- | --- |
| 10턴 정상 대화 → 자동 정산 → 명시적 종료 | 실제 생성·평가 후 PASS로 정산했다. 자동 정산 직후 통화는 active였고, 명시적 종료 때만 종료 기록이 생겼다. 원장은 1개였으며 종료와 재요청 후에도 판정·관계 수치가 유지됐다. |
| 접수된 종료 요청 중단 + API 강제 재시작 | 평가 worker를 잠시 멈춘 상태에서 1턴을 생성하고 종료를 접수했다. HTTP 클라이언트를 취소하고 API를 강제 재시작한 뒤, 새 종료 요청 없이 기존 의도로 완료했다. DB 종료 접수부터 완료까지 165.168초가 걸렸고 원장과 종료 기록은 각각 1개였다. |
| 최초 종료 요청 3개 동시 접수 | 생성 메시지가 없는 authored opening 통화에서 chat-api를 잠시 정지하고 최초 요청 3개가 모두 대기하는 것을 확인했다. 재개 후 모두 같은 200 응답을 받았으며 원장과 종료 기록은 각각 1개였다. |
| chat-api 중단 중 abandon + API 재시작 | abandon은 204로 접수됐고 정리 작업이 DB에 남았다. 재시작 후 정리가 완료됐으며 다른 call/run으로 새 opening을 열 수 있었다. 이전·새 테스트 run 모두 chat-svc DB에서 ABANDONED로 확인했다. |
| 공개 종료 대기 제한 초과 | chat-api를 정지한 상태에서 45.020초 뒤 503, `CHAT_SETTLEMENT_UNAVAILABLE`, `Retry-After: 1`을 받았다. 응답 후에도 종료 의도가 남았으며, chat-api 재개 후 추가 종료 요청 없이 접수 시점으로부터 165.084초에 완료됐다. |

정상·강제 재시작·503 시나리오는 완료 후 각각 5개의 동일한 종료 응답을 확인했다. 각 5개 중 3개는 동시에 보낸 완료 결과 재조회였다. 최초 종료 요청의 동시성은 별도 세 번째 시나리오로 검증했다.

정상 PASS 이후 공개 `POST /api/v1/conversations/2/calls`는 새 call에 `mission_stage=2`를 반환했다. 이 확인은 기존 격리 테스트 게스트의 토큰을 애플리케이션 서명기로 재발급한 후 수행했으며, 토큰은 저장하지 않았다. 새 통화는 바로 abandon했다. 2단계 대화나 영상 재생까지 수행한 것은 아니다.

실제 provider 호출은 Gemini 생성 11회와 평가 11회였다. 로그에서 성공 이벤트 22개와 Google provider HTTP 200 응답 22개를 확인했고 provider 실패 이벤트는 없었다. 정상 시나리오의 10개 메시지에서 HTTP 요청 시작부터 첫 `output_ready` 수신까지 걸린 시간은 최소 1.480초, 중앙값 1.702초, 최대 2.512초였다. 단일 캐릭터·챕터의 작은 표본이므로 서비스 성능 보장 수치로 해석하지 않는다.

최종 DB 대조에서는 API 통화 8개가 모두 ended였고, 연결된 chat run 7개는 COMPLETED 4개와 ABANDONED 3개였다. API 원장과 chat-svc 정산은 각각 4개, 명시적 종료 기록은 4개였으며 중복은 없었다. API pending/running 작업과 실패·미완료 stream turn은 0개였다. chat-svc의 평가 11개와 terminal 전달 18개는 모두 DONE이었다. 생성 작업 18개는 authored opening 7개와 실제 메시지 11개를 포함하며 모두 inline/READY였다. 레거시 generation-worker 실행 행은 0개였다.

**실측으로 남은 개선점은 장애 시 결과 복구 지연이다.** 현재 165초 lease가 남은 실행을 보호하므로 API 강제 재시작과 HTTP 대기 제한 초과 모두 접수 후 약 165초에 완료됐다. 503 응답을 받은 뒤에는 약 120초를 더 기다린 셈이다. 정산 유실이나 중복은 발견하지 않았지만, 즉시 복구되는 사용자 경험은 아니다. 대기·재시도 안내와 복구 지연 목표를 정한 뒤 개선 여부를 판단해야 한다. lease만 임의로 줄이는 변경은 이번 검증에서 하지 않았다.

실행 프로젝트는 `durable-finalization-live-20260907`이다. API `8979835`와 chat-svc `6807d0f` 작업 공간에서 빌드했고 이미지 태그는 각각 `dokilabs-api:finalization-8979835`, `relationship-quest-chat:finalization-6807d0f`다. 컨테이너 내부 API `app/services/conversation/finalization_worker.py`와 CHAT `src/relationship_quest_chat/adapters/storage/postgres/repository.py`의 SHA-256이 작업 공간 파일과 일치함을 확인했다. 이 해시 확인은 해당 두 파일에 대한 검증이다.

최종 시점에 api, chat-api, assessment worker, terminal delivery worker와 전용 DB 2개가 실행 중이며 paused 컨테이너는 없다. 마이그레이션·seed·콘텐츠 publish 서비스 4개는 exit 0으로 완료됐다. 테스트 스택은 API `http://127.0.0.1:28000`, CHAT `http://127.0.0.1:28010`에서 계속 실행 중이다. 기존 8000/8010 스택은 교체하지 않았다.

이번 검증은 실제 모델을 호출한 로컬 백엔드 HTTP 통합 테스트다. 원격 배포, iOS 화면·음성·영상 재생, 결제, 대규모 동시 사용자 부하, 대화 품질 전반은 검증하지 않았다. 최초 종료 경합은 0메시지 경로였으며 생성 중인 턴과 종료 요청의 경합을 라이브로 주입하지는 않았다. SSE reader는 첫 `output_ready`에서 수신을 끝내므로 전체 SSE 프로토콜 적합성 검사도 아니다. generation은 inline으로 유지했고 평가 및 전달 worker만 실행했다.

[검증 근거 JSON](./2026-09-07-durable-finalization-live-evidence.json)에는 5개 시나리오, 최종 대조 결과, provider 집계와 출처 해시를 보존했다. 원본 하네스와 실행 로그는 `/private/tmp/durable-finalization-live-20260907`에 있다. 인증 정보·provider key·대화 본문을 보고서에 포함하지 않았다.
