# 추천 답변 계획·초안 직접 검토

검토일: 2026-09-20. 서브에이전트를 사용하지 않고 현재 계획·설계, 격리 worktree의 초안 6개 파일, 기존 chat-svc/API/WEB/iOS의 연결 지점을 직접 읽었다. 이번 변경은 문서에 한정했다. 소스 초안은 수정하지 않았으며 아래 코드 지적은 미해결이다.

## 판단

chat-svc가 생성하고 api-svc가 소유권 검증과 중계를 담당하는 구조, 확정 응답별 세트 저장, 다음 발화 접수 시 무효화는 유지한다. 그러나 기존 계획에는 서로 충돌하는 계약이 있고 초안에는 검증과 입력 종료 판정 누락이 있어 그대로 구현을 이어가면 안 된다. 계획은 아래 방향으로 수정했다. Gemini 모델 선택은 유지하며 live 연동 성공과 실제 품질/지연은 아직 확인되지 않았다.

## 우선 수정 사항

### P1 — ACTIVE인 run도 입력이 이미 닫혔을 수 있다

초안 `ports/reply_suggestion_repository.py:327`의 eligible은 ACTIVE·현재 턴·다음 generation·응답 digest만 본다. 현행 `adapters/storage/postgres/run_execution.py:73`은 lifecycle command 존재와 turn limit도 admission_closed로 취급한다. finalize/end 명령이 접수된 동안 아직 ACTIVE인 run에서 초안은 추천 실행을 허용할 수 있다.

계획에 admission_closed를 추가하고 context/read/claim/finish 모두 같은 의미로 검사하도록 고쳤다. 종료 명령 접수와 추천 완료가 겹치는 PG 테스트가 필요하다. 초안 Context에는 아직 해당 필드가 없다.

### P1 — wait_for만으로 2.5초 종료를 보장할 수 없다

`adapters/llm/provider_budget.py:434`의 close_async_stream은 shield된 aclose가 끝날 때까지 취소도 받아 넘기며 기다린다. 이를 감싼 wait_for는 timeout 시 cancellation 완료를 기다린다. Event로 막은 가짜 aclose에 timeout=0.01을 주고 0.03초 뒤 검사했을 때 task.done()은 False였다. SDK 정리가 멈추면 단순 timeout wrapper로 실행 슬롯과 shutdown 시간을 제한할 수 없다.

결과 채택/HTTP 응답 제한과 cleanup 수명을 분리하고, registry가 cleanup을 소유하며 확인 전 permit을 반환하지 않도록 계획을 고쳤다. 늦은 성공 저장 방지와 미정리 shutdown 정책을 테스트해야 한다. 기존 정리 함수의 permit 보호 의도를 삭제하는 방식은 사용하지 않는다.

이전 live probe의 최소 HTTP deadline 10초 보고도 adapter가 config.timeout_seconds를 그대로 SDK에 전달하는 코드와 대조했다. 이번에는 실제 모델을 다시 호출하지 않았다. mock 성공은 live 검증 성공을 의미하지 않는다.

### P1 — 별도 추천 슬롯은 공유 provider 대기열을 격리하지 않는다

`adapters/llm/provider_budget.py:301`의 acquire_async는 모든 역할을 같은 budget으로 입장시키며 일반 waiter에 합류한다. 추천 전용 semaphore 4개만 추가하면 기본 전체 한도 4개를 추천이 차지하거나 대기열에 쌓일 수 있다. snapshot 확인 후 acquire도 원자적이지 않다.

추천용 원자적 nonblocking admission, 일반 waiter 우선, 최소 1개 동시성 여유, 중복 permit 획득 금지를 Task 4에 명시했다. 동시성 여유만으로 RPM/TPM까지 보호된다고 주장하지 않으며 quota 부하 검증도 남겼다.

### P1 — context 계약 충돌과 전체 run 재수화가 조회 경로에 섞였다

계획의 context(run,user,turn)와 port 초안의 context(...,pins,input_digest)는 서로 다르다. 후자를 그대로 따르면 GET에서도 prompt를 먼저 만들어야 한다. 기존 RunHandle.require는 load_run→rehydrate→lineage_archives_for→pipeline_for를 수행하므로 짧은 추천 조회에 필요 없는 전체 이력과 대사 pipeline까지 읽는다. 특히 턴 제한 없는 FREE_CHAT과 반복 polling에서 비용이 커진다.

가벼운 context와 새 실행의 prompt 준비를 분리했다. pins/input_digest는 claim으로 옮기고 GET/READY replay는 renderer와 client factory를 호출하지 않는다. 새 실행도 bounded reader로 기준 응답·최근 두 쌍·carryover 두 쌍을 읽는다. 동기 SQL이 async event loop를 막지 않도록 thread/SQL timeout 경계를 Task 3에 넣었다. 기존 port 초안은 이 계약에 맞게 수정해야 한다.

### P2 — 초안 validator는 약속한 입력을 모두 거부하지 않는다

`domain/reply_suggestions.py:132`는 상한이 없어 2**31을 허용한다. PostgreSQL Integer와 내부 API의 32비트 계약을 벗어난다. 같은 파일 :98에서 strip을 먼저 하므로 앞뒤 개행을 지우고 성공 처리하며, :139의 Cc/Cf/Cs 집합에는 U+2028/U+2029가 없어 문자열 중간의 Unicode 줄바꿈도 통과한다. 세 입력 모두 직접 실행해 ACCEPTED를 확인했다.

저장 port의 별도 문구 validator도 ord<0x20만 검사해 domain과 규칙이 다르다. 계획에 원문 제어문자/줄바꿈 검사 후 trim, 정수 상한, 공통 domain 검증 재사용을 명시했다. 내부 reason-code 검사는 application에서 pinned 코드 집합으로 수행하도록 책임을 분명히 했다.

### P2 — 같은 턴의 늦은 평가가 복구 입력을 바꿀 수 있다

추천 세트 identity는 run×turn인데 prompt에는 평가 watermark/evidence가 들어간다. 일반 턴의 assessment가 뒤늦게 반영되면 같은 턴도 input_digest가 달라진다. crash attempt 2에서 최신 prompt로 호출하면서 첫 attempt의 digest를 유지하면 저장 provenance가 실제 입력과 달라진다.

READY는 재생성하지 않고, crash 복구 시 pins/input_digest가 같을 때만 재실행하도록 계약을 정했다. 달라졌으면 EXECUTION_LOST로 종료한다. 점수 문맥도 구 4축 감쇠표가 아닌 affinity.py의 pinned AffinityRules와 evidence 기준으로 명시했다. 미래의 assessment 완료를 기다리거나 점수를 추측하지 않는다.

### P2 — API와 클라이언트의 장애 계약이 서로 달랐다

설계 상태표는 flag off를 disabled 200으로, 배포 절은 404로 정의했다. POST timeout이면 GET으로 확인하라는 내용과 503이면 즉시 숨기라는 내용도 충돌했다. 매 턴으로 확장했는데 Task 5의 검증과 완료 조건은 opening만 다뤘다.

flag off는 소유권 확인 후 disabled 200, 구 배포의 route 404는 hide-only로 통일했다. POST 202/유실/timeout/503 이후 남은 최초 3초 안에서 GET만 허용하고 not_requested/unavailable에서 종료한다. 개별 HTTP 요청에도 남은 시간을 적용한다. 일반 턴 연속 진행·FREE_CHAT·마지막 턴·입력 접수 경합 검증을 Task 5/7에 추가했다.

## 직접 실행한 검증

- `uv run pytest tests/domain/test_reply_suggestions.py tests/adapters/llm/test_reply_suggestions_gemini.py -q`: 53 passed.
- 초안 소스/테스트 5개 대상 ruff: E501 3건. `scripts/reply_suggestions_smoke.py:181`, `ports/reply_suggestion_repository.py:114`, `:133`이다. 기존 보고의 ruff 통과를 전체 초안 통과로 해석하면 안 된다.
- 2**31, 문자열 중간 U+2028, 앞뒤 newline: 현재 validator가 모두 허용했다.
- cleanup이 지연되는 fake: wait_for deadline 후에도 task가 끝나지 않음을 확인했다. fake Event를 해제하고 정리까지 마쳤다.
- 이번 검토에서는 실제 모델 호출, PostgreSQL 통합 gate, 전체 serving gate, WEB/iOS build를 실행하지 않았다. 아직 연결 구현이 없어 전체 기능 검증으로 주장하지 않는다.

## 문서 변경과 다음 구현 순서

설계와 계획의 본문을 직접 수정하고 원본 저장소/격리 worktree 사본을 동기화했다. 이전 부록의 상충하는 계약은 제거했다. 초안 소스는 리뷰 대상으로 보존했다.

1. validator·port 계약·native timeout/cleanup 테스트부터 보완한다.
2. pinned 콘텐츠와 bounded reader·저장소를 연결한다.
3. 실제 provider budget의 nonblocking admission을 추가한 후 coordinator/API/클라이언트를 구현한다.
4. 매 턴 통합과 본 대화 지연을 검증한 뒤 Gemini 품질/속도를 평가한다.
