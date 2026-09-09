# 통화 생성·종료와 메시지 이력 조회 개선 설계

작성일: 2026-09-09

상태: **제안된 수정 계획입니다. 이번 작업에서는 제품 코드를 구현하거나 부하 시험·원격 배포를 수행하지 않습니다.**

우선순위 보완: [통화·이력 개선 우선순위](../../call-history-improvement-priorities-20260909.md)를 따릅니다. 이력 호출 증폭과 준비/stream 수명 분리를 먼저 구현하며, 아래 claim·HTTP 가중 배정은 측정 뒤 선택할 조건부 후보입니다. 두 계층의 scheduler를 함께 구현하는 것을 기본 범위로 잡지 않습니다.

## 목표와 근거

통화 시작 후 오프닝 준비, 통화 종료, 메시지 이력 조회가 동시에 몰릴 때 작업이 서로 밀어내는 현상을 줄입니다. 기존 iOS 계약과 DB에 보존된 처리 의도를 유지하면서 실행 순서와 조회 단위를 바꿉니다.

검토 기준은 Chat 후보 `60f76c517f69add99fec94d0402f597ab4c46137`과 API 후보 `aadc44e73fdce756a25a78cfccb1ce0fe69f3fcc`입니다. Chat 제품 소스는 `a8366a4`, 부하 도구는 `282e6e1` 기준입니다. 이번 읽기 전용 fetch에서 Chat main `4b3a84ed655bd422149e85cb053619811e5b3276`, API main `1254eb11403d2d8ed1d58858ecce0ddd1c2dae2e`에 추가 변경이 없음을 확인했습니다. 구현 시작 때 다시 비교합니다.

[최신 결과](../../high-load-results-20260909.md)의 `normal1000-v2-03`은 실패했습니다. 오프닝 58건, 종료 43건, 이력 198건, 메시지 21건이 실패했고 서버 추가 지연 p95는 1,424.414ms였습니다. 정본·재시도·최종 이력 검사는 통과했습니다. 따라서 이번 목표는 이미 검증된 정합성을 유지하며 처리량과 가용성을 개선하는 것입니다.

앞선 실행에서 통화 종료 관련 적체와 REST admission 거절은 관측됐습니다. observer와 stream 슬롯의 실제 점유는 직접 측정하지 않았으므로, 그 포화를 확정된 원인으로 표현하지 않습니다. assessment나 HTTP connection pool의 증설 근거도 없습니다.

## 현재 책임과 바뀌는 경계

| 처리 | 현재 책임 | 이번 수정 |
|---|---|---|
| 통화 생성 | API가 call과 생성 의도를 DB에 저장하고 201을 반환합니다. | 이 계약을 유지합니다. |
| Chat run 준비 | 오프닝 또는 첫 메시지가 고정된 session 요청을 준비하고 API 프로세스의 `FinalizationWorker`가 실행합니다. | 목적별로 계측하고 확인된 작업 간 간섭에 필요한 실행 정책을 적용합니다. |
| 통화 종료 | API가 종료 의도를 commit하고, worker가 Chat close/finalize와 API 정산 반영을 진행합니다. HTTP는 완료를 관찰합니다. | 주기 확인이 종료를 밀어내는 근거가 남으면 해당 경계의 실행 정책을 조정합니다. |
| 오프닝 대기 | run 연결을 기다리는 동안 stream lease를 점유합니다. | 유한한 준비 단계와 실제 stream 단계를 구분합니다. |
| 메시지 이력 | API가 커서로 페이지를 고른 뒤, 서로 다른 turn마다 Chat 정본을 GET합니다. | 선택한 페이지의 정본을 최대 20개씩 묶어 조회합니다. |

**HTTP 관찰과 영속 작업 실행은 이미 분리돼 있습니다.** 이번 변경은 그 구조를 새로 만드는 작업이 아닙니다. worker를 별도 서비스로 배포하거나 통화 생명주기 전체를 재작성하지 않습니다.

## Global Constraints

- 공개 계약은 통화 생성 HTTP 201, 오프닝 POST/SSE, 완료된 동일 call의 종료 HTTP 200을 유지합니다. 공개 202 응답은 도입하지 않습니다.
- 생성·종료 의도, 고정 session 요청과 멱등키, 정확한 run/job/attempt/terminal 연결, DB lease와 fencing을 유지합니다.
- API에는 새 대화 원문을 저장하지 않습니다. 원문 조회 결과는 해당 HTTP 요청이 끝나면 해제합니다.
- 실행 슬롯은 기본 2개·기존 1,000명 probe 4개, lifecycle REST 4개, REST pool 20개, lifecycle REST 대기자 32개·대기 0.25초, observer 총 128개를 유지합니다.
- 준비와 stream의 요청 소유권 합계는 기존 100개를 유지합니다. 연결 대기 준비 상한 32개는 새 검증 후보입니다.
- batch는 최대 20개, 요청 64KiB, 결과 항목 48KiB, 응답 1MiB를 새 검증 후보로 둡니다. 페이지 최대 100개와 기존 커서를 유지합니다.
- DB pool, generation·assessment·provider 예산, replica 수를 이 변경의 통과를 위해 늘리지 않습니다.
- 기존 실패 기록과 [출시 검증 기준](../../release-verification-20260909.md)을 유지합니다. 재시도 성공으로 정상 부하의 최초 실패를 상쇄하지 않습니다.

## A. 통화 생성·종료

사용자의 종료 동작, 서버의 추가 입력 차단·run close, 정산 완료는 구분합니다. 이번 계약 유지 범위에서는 기존 end 200 의미를 바꾸지 않습니다. iOS가 정산과 독립적으로 종료 화면을 제공할 수 있는지 설계 결정은 먼저 진행할 수 있으며, 공개 계약 변경은 별도 호환 계획과 구현 범위로 다룹니다.

### 조건부 실행 정책을 위해 영속 작업을 세 종류로 구분합니다

먼저 이력 batch와 준비/stream 분리 후의 due age·실행 점유·REST 대기를 확인합니다. 아래 claim 분리와 promotion은 다른 종류의 작업이 생성·종료를 밀어내는 경계에 적용할 후보이며, 이미 검증된 claim을 목적 없이 재작성하지 않습니다.

| 종류 | 선택 조건 |
|---|---|
| Session | 요청이 준비됐고 run이 아직 없으며, 완료되지 않았고 종료 요청도 없는 intent를 선택합니다. |
| End | bound run의 명시적 종료·강제 정산·무정산 close와, 외부 생성이 시작됐을 수 있는 unbound 종료 intent를 선택합니다. |
| Check | 다음 확인 시각이 도래한 run 중 End 조건에 해당하지 않는 작업을 선택합니다. |

End-before-dispatch는 기존처럼 원격 생성을 생략하고 종료합니다. 생성 요청 후 응답을 잃었거나 bind 전에 종료 요청을 받은 경우에는 **같은 키와 같은 요청**으로 run을 회수하고, 연결한 뒤 닫습니다. 새 run으로 대체하거나 불확실한 생성을 없었던 일로 처리하지 않습니다.

Check가 종료 필요 상태를 발견하면 기존 DB 필드에 End 의도를 fencing 조건으로 보존하고 실행 슬롯을 반환합니다. Check 슬롯을 잡은 채 End 슬롯을 추가로 기다리지 않습니다. 동시에 들어온 명시적 종료 요청을 덮어쓰지 않습니다.

### 측정된 간섭에 한해 슬롯 배정을 변경합니다

claim의 작은 공정성 정책 후보는 `End → Session → End → Check` 순환과 Check 동시 실행 최대 1개입니다. 정확한 비율·상한은 채택 전에 효과를 검증하며, 단순한 정책이 기준을 만족하면 추가 가중치를 도입하지 않습니다. 비어 있는 종류는 건너뛰고 Session과 End는 남는 슬롯을 사용할 수 있습니다. 슬롯 선택과 짧은 claim 트랜잭션만 조정하며 원격 요청 동안 scheduler 잠금을 유지하지 않습니다.

실행 자리를 확보한 뒤 claim합니다. claim을 받은 채 다른 실행 semaphore를 기다리는 경로는 만들지 않습니다. 관리용 `run_one_due`도 같은 controller를 사용합니다. 실제 작업의 원장은 PostgreSQL이며, 메모리의 순환 위치나 알림이 사라져도 재시작 후 작업을 찾을 수 있어야 합니다.

lifecycle HTTP는 먼저 기존 총 4개·대기자 32개·대기 0.25초를 유지하며 목적별로 측정합니다. claim 정책만으로 충분하면 HTTP 대기열은 재작성하지 않습니다. HTTP에서 독립적인 작업 간 간섭이 남는 것이 확인될 때만 목적별 유한 queue와 Check HTTP 상한 등의 최소 정책을 추가합니다. 고정된 Session 1개 배정은 생성 burst의 처리량을 제한하므로 사용하지 않습니다. 같은 task의 재진입은 중복 차감하지 않지만 자식 task의 HTTP 요청은 별도 차감합니다.

이미 실행 중인 요청은 선점하지 않습니다. 이 정책은 슬롯이 반환된 뒤의 공정성을 보장하며, 느린 요청 뒤의 즉각적인 종료 응답이나 15TPS 처리 능력을 보장하지 않습니다. 종류별 실제 점유시간과 대기시간으로 효과를 판정합니다.

### 준비 요청과 열린 stream의 수명을 구분합니다

기존 `StreamCapacity`를 총 소유권과 단계별 소유권을 함께 관리하도록 확장합니다. 총 소유권은 100개이며 별도의 100+32 대기열을 추가하지 않습니다. run 연결을 기다리는 준비 소유권은 최대 32개입니다. 이미 연결된 call은 연결 대기 quota를 거치지 않습니다.

준비 완료 시 같은 소유권을 stream lease로 원자적으로 전환합니다. 새 semaphore를 기다리면서 준비 자리를 계속 잡는 방식은 사용하지 않습니다. 연결 대기자는 active stream으로 계산하지 않으며, 준비 상한에 도달하면 기존 형식의 재시도 가능한 capacity 오류를 반환합니다.

연결을 기다린 뒤 call의 종료 여부, run 정체성과 target attempt를 기존 pair/turn fencing 경계에서 재검사합니다. 오프닝뿐 아니라 첫 메시지의 unbound 경로도 같은 원칙을 적용하되, 기존 turn admission 순서와 PostgreSQL `clock_timestamp()`를 유지합니다. 중간 취소는 관찰·준비 자리를 반환하고, commit된 session/end 의도는 남깁니다. 이미 원격에 접수된 turn을 취소 때문에 삭제하지 않습니다.

## B. 메시지 이력의 정본 일괄 조회

새 내부 읽기 API는 `POST /v1/generation-results:batchGet`입니다. 기존 내부 인증과 `X-User-Id`를 사용하고 body에는 owner를 받지 않습니다. POST지만 조회만 하며 generation admission, retry, reconcile, finalize를 실행하지 않습니다.

```json
{"references":[{"runId":"run-id","clientMessageId":"message-id","generationJobId":"job-id","attempt":1,"terminalEventId":42,"executionMode":"inline"}]}
```

성공 응답 `{"results":[...]}`는 요청 순서대로 정확히 하나씩 반환하며 각 항목은 기존 point-read의 정본 결과 형태를 사용합니다. owner, run, client ID, job ID, attempt, execution mode, READY 상태와 `output_ready` terminal의 ID·attempt가 모두 일치해야 합니다. 요청 중복은 거절합니다. 누락·타인 소유는 같은 일반 오류로 처리합니다. 하나라도 실패하면 batch 전체가 실패합니다.

Chat은 요청 본문을 64KiB까지 읽은 뒤 JSON을 해석합니다. Content-Length만 믿지 않습니다. PostgreSQL에서는 한 번의 짧은 `REPEATABLE READ, READ ONLY` 트랜잭션으로 두 번의 집합 조회를 합니다. 첫 조회는 owner·정체성·상태와 JSON의 UTF-8 바이트 크기만 반환합니다. 모든 참조가 통과한 뒤 같은 snapshot에서 필요한 payload만 가져옵니다. 전체 run 재구성이나 행 잠금, N번의 point query는 사용하지 않습니다.

SQL 사전 크기 검사에는 JSON escaping을 반영한 user text·terminal payload와 envelope 여유 4KiB를 포함하며 항목당 48KiB 이하를 요구합니다. 최종 직렬화 결과도 검사합니다. 기존 4,000자 입력·500자 대사 제한만으로 과거 JSON까지 안전하다고 가정하지 않습니다. 기능 활성화 전 과거 자료의 크기를 payload 출력 없이 조사하고, 큰 항목이 있으면 활성화를 막고 별도 호환 결정을 받습니다. 원문을 잘라 성공 처리하지 않습니다.

API는 기존 DB 페이지와 커서를 확정한 뒤 DB를 반환하고, retained page의 완전한 참조 tuple만 중복 제거합니다. 최대 20개씩 **순차적으로** 조회하므로 100개의 서로 다른 참조는 최대 5회 요청입니다. lookahead 행은 조회하지 않습니다. 이 상한은 hydration에만 해당하며 선행 reconciliation의 호출은 별도입니다.

API는 httpx stream으로 응답을 최대 1MiB까지 읽은 뒤 JSON을 해석합니다. 기존 SSE 256KiB 제한을 REST 응답 제한으로 간주하지 않습니다. 전체 hydration은 5초, 각 요청은 남은 시간과 기존 3초 중 작은 값으로 제한합니다. explicit history lane을 사용합니다.

완전한 참조 tuple, 순서·개수, 사용자 입력 fingerprint와 segment index를 API에서 재검사하고 검증된 본문만 응답 DTO에 반영합니다. 앞선 chunk가 성공했어도 뒤 chunk 실패 시 공개 페이지 전체를 기존 typed history-unavailable 오류로 반환합니다. 부분 페이지, 자동 point-read 폴백, 공유 캐시는 만들지 않습니다.

Chat 읽기 실행은 기존 DB engine과 `BoundedCallRunner`의 future 수명 규칙을 재사용하며, batch 전용 실행 2개·대기자 8개·대기 250ms를 초기 후보로 둡니다. 요청 읽기 1초, 실행·응답 준비 2.5초, SQL statement는 남은 시간과 1.5초 중 작은 값으로 제한합니다. HTTP timeout이 발생해도 동기 DB future가 실제 끝날 때까지 실행 permit을 유지합니다. 완료 future를 무제한 보관하지 않습니다.

이번 batch 적용 대상은 **`list_messages`의 페이지 hydration**입니다. 미완료 턴의 선행 reconciliation, 종료 확인용 point read와 페이지가 없는 채팅방 목록의 미리보기 조회는 기존 동작을 유지합니다. 이를 전체 이력 관련 비용이 제거됐다고 표현하지 않습니다.

## 대안과 선택 이유

| 대안 | 판단 |
|---|---|
| 슬롯·timeout만 늘립니다. | DB·CPU·provider 수요와 대기 메모리도 늘고 호출 증폭은 남으므로 선택하지 않습니다. |
| lifecycle worker를 지금 별도 서비스로 분리합니다. | 배포와 장애 경계가 커집니다. 우선 현재 프로세스 안에서 claim과 실행 정책을 명시하며 분리 배포는 이번 범위에서 제외합니다. |
| API가 정본을 복사하거나 캐시합니다. | 원문 소유권과 무효화·재시도 정합성의 새 부담이 생겨 선택하지 않습니다. |
| API에서 point GET을 더 병렬화합니다. | 호출·DB 작업 수가 줄지 않으므로 집합 조회를 선택합니다. |

## 실행 순서와 완료 기준

1. 종료·정산의 제품 의미를 정리하고, lifecycle 목적별 대기·실행·관찰 지표와 history의 reconciliation/hydration 지표를 추가합니다. 공개 계약 변경 결정이 기존 계약 유지 개선을 막지 않게 합니다.
2. [이력 계획](../plans/2026-09-09-history-batch-read.md)에 따라 Chat batch 계약을 구현하고 API 페이지에 연결합니다.
3. [통화 계획](../plans/2026-09-09-call-lifecycle-capacity.md)의 준비/stream 수명 분리를 구현합니다. 2번과 독립 개발할 수 있으며 claim·HTTP 가중 배정은 선행 조건이 아닙니다.
4. 각 단계의 실제 PostgreSQL 경합·취소·재시작·초과 응답 회귀와 기존 정합성 gate를 통과시키고, 통합 후보로 기존 단기 필수 시험과 동일한 1,000 논리 통화 probe를 실행합니다. 정상 부하 실패·missed 시작 0과 기존 지연 상한을 요구합니다.
5. 작업 간 간섭이 남는 근거가 있으면 해당 claim 또는 HTTP 경계의 최소 실행 정책을 적용하고 재검증합니다. 별도 worker 배포와 조기 run 준비, 종료 공개 계약 변경은 우선순위 문서의 조건에 따라 후속 결정합니다.

소유 프로세스·연결·future·claim·observer는 정해진 복구 기한 안에 회수돼야 합니다. RSS는 기존 v2의 절대량·안정화 후 증가·작업 수 대비 증가·독립 재현 기준을 유지합니다. 짧은 probe는 장시간 메모리 증거로 쓰지 않습니다.

구현과 검증 결과는 따로 기록합니다. 이 두 수정으로도 generation 16슬롯, CPU, 실제 provider·iOS·오디오·gateway·원격 및 다중 replica의 1,000 통화 수용 능력은 자동 입증되지 않습니다. 같은 probe가 실패하면 실패 지표와 다음 원인을 보고하고 기준을 낮추지 않습니다.

배포 시 Chat endpoint를 먼저 준비하고, API batch 사용은 임시 rollout flag로 분리합니다. endpoint 미지원·실패 때 요청별 자동 폴백은 하지 않습니다. flag를 끄는 명시적 rollback을 제공하고 호환 전환이 검증된 뒤 flag 제거를 별도 변경으로 합니다. 기존 target-aware API/projector와 C2 drain·rollback 제한을 유지합니다. 원격 최종 반영 직전에 코드·검증·절차를 제시하고 사용자의 확인을 한 번 받습니다.
