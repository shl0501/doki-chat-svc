# 통화 생성·종료와 메시지 이력 개선 우선순위

작성일: 2026-09-09

상태: **현재 구현 상태를 반영한 우선순위 문서입니다.** 제품 구현과 로컬 검증은 진행되었고, 원격 반영은 시작하지 않았습니다. 최종 출시 판정은 [durable lifecycle 결과 문서](durable-lifecycle-results-20260909.md)에 기록합니다. 현재 구현 기준은 [durable call lifecycle 계획](superpowers/plans/2026-09-09-durable-call-lifecycle.md)의 Task 3 및 Task 5입니다.

API가 사용자 통화와 비즈니스 진행을 관리하고 Chat이 대화 run을 관리하는 책임 분담은 유지합니다. 기존 영속 의도·멱등키·정확한 attempt·lease/fencing을 보존합니다. durable finite execution과 같은 예산의 병렬 completion receiver 경로를 선택했으므로, weighted claim/HTTP scheduler 후보는 조건부 미구현 상태로 남깁니다. 같은 worker가 여러 종류의 작업을 처리한다는 사실만으로 전면 재작성이나 분리 배포를 결정하지 않습니다.

과거 기준 근거는 [normal1000-v2-03 결과](high-load-results-20260909.md)입니다. 이후 첫 묶음에서 history batch Task 1–4, lifecycle 계측, 준비/stream 분리, capacity 계측과 보충 archive 감사 준비가 구현되었습니다. 원격 호환성 조사와 legacy 48KiB 확인은 아직 남아 있습니다. 최종 후보는 Chat `675e56d`와 API `4873632` 기준으로 Chat 일반 회귀 2858, Chat PG 459(b9), API 1047, capacity/tooling 383을 통과했습니다. FREE 12/100, backlog, faults 100, overload 100도 PASS했고, 특히 `high100-02`는 800/800 성공, 0 실패, server added p95 196.216ms, end p95 2120.986ms였습니다. 최종 4개 archive의 1501개 lifecycle command 감사도 PASS했습니다. 다만 `normal1000-03`은 예정 4500턴 중 4468턴 시작, 32회 누락, 292회 실패한 attempt로 1,000 논리 통화 자격 판정이 FAIL입니다. 실패한 attempt는 opening 145회, message 14회, end 133회였고, server added p95는 1301.429ms, end p95는 17027.803ms였습니다. 실제 observer/stream 점유는 새 계측으로 분리해 보며, 이전 실패의 포화 원인을 소급 단정하지 않습니다.

이번 문서 점검 중 API HEAD가 `aadc44e`에서 `0009a06`으로 이동한 것을 확인했습니다. 차이는 `tests/test_chat_stream_persistence.py`의 사용하지 않는 import 한 줄 제거이며 제품 소스는 같습니다. 기존 부하 결과의 source pin은 그대로 보존합니다.

## 우선순위와 완료 조건

| 순서 | 개선할 내용 | 우선하는 이유와 완료 조건 |
|---|---|---|
| 1. 제품 의미를 먼저 정리합니다. | 사용자의 통화 종료, 추가 발화 차단·run close, 평가·정산 완료를 구분하고 각 상태의 책임과 화면 전환을 정리합니다. | 정산이 끝나야 종료 화면으로 갈 수 있는지에 따라 필요한 서버·iOS 작업이 달라집니다. 현재 API 201·opening SSE·정산 완료 후 end 200 계약은 유지하며, 계약 변경 구현은 6번에서 별도로 다룹니다. |
| 2. 원인을 구분할 계측을 추가합니다. | 생성·종료·주기 확인의 due age·점유·대기, REST admission, observer, binding 준비와 active stream, history의 reconciliation과 hydration을 따로 측정합니다. | 어느 단계가 작업을 막는지 확인합니다. 공통 request correlation과 누락 검사를 갖추되 무제한 로그·고카디널리티 지표를 만들지 않습니다. 계측의 정상·취소 후 회수를 확인하고 명확한 구조 개선을 계속 진행합니다. |
| 3. 이력의 호출 증폭을 제거합니다. | 메시지 페이지에 필요한 정본을 최대 20개씩 집합 조회합니다. 요청·응답·DB 실행을 유한하게 제한합니다. | 코드에서 확인한 turn별 GET을 직접 줄입니다. 100개 서로 다른 정본은 hydration 최대 5회로 읽고, 기존 cursor·owner·attempt·본문·순서를 보존해야 합니다. 선행 reconciliation 호출은 별도 집계합니다. |
| 4. 연결 준비와 실제 stream의 자원 수명을 분리합니다. | run 연결 대기는 유한한 준비 quota를 사용하고, 실제 stream 시작 때 같은 소유권을 전환합니다. | 준비 대기자가 stream 자리를 장시간 점유하는 경로를 제거합니다. 준비+stream 총량, 취소·늦은 bind·동시 end·정확한 재시도를 검증합니다. 이것이 과거 503 전부의 원인이었다고 단정하지 않습니다. |
| 5. 남아 있는 작업 간 간섭만 줄입니다. | 3·4번 이후 생성·종료가 Check 등에 밀리는 근거가 남으면 해당 실행 경계에 최소한의 admission·공정성 정책을 적용합니다. | 같은 총량에서 점유시간·대기 원인이 개선되는지 검사합니다. claim 정책부터 검증하고, HTTP 배정의 독립적인 간섭이 확인될 때만 HTTP 정책도 변경합니다. 두 계층의 가중 스케줄러를 함께 도입하는 것을 기본 공수로 잡지 않습니다. |
| 6. 종료 완료와 정산 완료의 공개 계약을 분리할지 결정해 구현합니다. | 1번에서 제품 방향이 정리되고 iOS와 서버의 호환 계약이 준비되면, 통화 종료 뒤 결과 준비 상태를 별도로 제공하는 흐름을 구현합니다. | 사용자 종료 동작이 정산 완료를 기다리지 않아도 되는 경우에 적용합니다. durable 종료 의도·추가 입력 차단·run close 확인·정산 실패/재시도·앱 재실행·반복 end를 구분해야 합니다. 아직 닫히지 않은 run을 완료로 보고하거나 기존 200의 의미를 조용히 바꾸지 않습니다. |
| 7. 첫 오프닝의 run 준비 지연을 줄입니다. | 계측에서 실제 session 준비가 오프닝 지연의 주요 부분으로 남으면 call 생성 직후 준비를 시작하는 방식을 검토합니다. | 같은 멱등키와 영속 의도를 사용하고, 생성 후 미사용 call·즉시 종료·요청 폭주에 대한 자원 비용과 지연 개선을 비교합니다. 단순히 병목을 더 앞 단계로 옮기면 채택하지 않습니다. |
| 8. lifecycle worker를 독립 배포합니다. | API와 worker의 CPU·DB·이벤트 루프 경쟁, 독립 증설 또는 장애 격리의 필요성이 측정되면 배포 단위를 분리합니다. | 공유 DB에서 다중 실행기의 claim·crash·중복 방지와 전체 connection/provider 예산을 먼저 검증합니다. 별도 서비스가 된다는 사실을 처리량 개선의 증거로 쓰지 않습니다. |

1번은 설계 결정이며 기존 계약을 유지하는 2–5번 구현을 기다리게 하지 않습니다. 6번의 공개 계약 변경은 제품·iOS 결정이 완료된 뒤의 별도 구현 범위입니다. 7·8번 역시 조건부 후속 항목이며 이번 우선순위 문서가 실행 승인을 뜻하지 않습니다.

## 실행 순서와 검증

첫 구현 묶음은 **계측 → 이력 batch와 준비/stream 분리 → 같은 부하 조건의 검증**으로 진행했습니다. 이력과 준비/stream 변경은 독립 개발할 수 있으며, 5번의 정교한 scheduling을 선행 조건으로 만들지 않습니다. 기존 checklist의 pseudocode와 명령 예시는 당시 검토 순서를 보존하기 위한 것이며, 현재 실행 여부는 durable lifecycle 계획과 결과 문서의 상태 매핑을 따릅니다. Task 5의 실행과 증거 수집은 완료되었지만, 1,000 논리 통화 자격 판정은 별도의 FAIL 결과로 남깁니다.

각 구현 단계에서 데이터 유실·중복·정확한 attempt·재시도·장애 복구·자원 회수 회귀를 통과시킵니다. 통합 후보는 기존 FREE 12/100·fault·overload·reconciliation 시험과 1,000 logical calls·300 actors·15TPS·300초·동기화된 8턴 교체 조건을 그대로 사용합니다. 정상 요청 오류와 예정 시작 누락 0, 기존 지연·정합성·회수 기준을 요구합니다. 재시도 성공으로 최초 실패를 가리지 않습니다.

첫 묶음 이후에도 실패하면 계측이 가리키는 원인을 보고합니다. 5번의 진입 조건이 없으면 scheduler를 추가하지 않으며, generation·CPU·provider 등 범위 밖 병목이 원인이면 별도 개선 범위로 제시합니다. 1,000 논리 통화 합성 시험은 실제 iOS·음성·gateway·provider·원격 topology의 출시 검증과 구분합니다.

RSS v2와 기존 실패 기록은 유지합니다. 작은 증가만으로 다른 필수 검증을 중단하지 않고 절대량·안정화 후 증가·완료 작업 수와의 관계·독립 재현을 함께 봅니다. 완료 객체의 무제한 보존이 확인되면 수치와 관계없이 차단합니다.

## 기존 계획에서 바뀐 부분

- [공통 설계](superpowers/specs/2026-09-09-call-lifecycle-history-capacity-design.md)의 우선순위를 이 문서에 맞췄습니다.
- [통화 계획](superpowers/plans/2026-09-09-call-lifecycle-capacity.md)의 Task 2·3은 측정 근거가 필요한 조건부 설계 후보로 남깁니다. `End → Session → End → Check`와 Check 1개 제한은 검증할 후보이며, 현재 후보에서는 durable finite execution과 같은 예산의 병렬 receiver가 선택되어 미구현입니다.
- [이력 계획](superpowers/plans/2026-09-09-history-batch-read.md)의 Task 1–4는 lifecycle scheduler 변경 없이 구현되었습니다. 원래 checklist는 보존하고 현재 상태는 durable lifecycle 결과 문서로 연결합니다.
- API–Chat 소유권 통합, 전체 재작성, 이름 변경만을 위한 대규모 수정은 우선 작업에 포함하지 않습니다. `CallLifecycleWorker`로의 명칭 정리는 해당 코드 수정 때 작은 정리로 할 수 있지만 성능 개선으로 집계하지 않습니다.

원격 최종 반영 전에는 준비된 코드·시험 결과·호환 배포와 복구 절차를 제시하고 사용자의 확인을 한 번 받습니다. 이 문서는 기존 C2 drain 및 호환 API/projector 유지 제약을 변경하지 않습니다.
