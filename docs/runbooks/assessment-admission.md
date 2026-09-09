# Assessment admission

## Policy and lifecycle

평가 대상 턴을 접수할 때 생성 작업과 예약을 같은 PostgreSQL 트랜잭션에 저장한다. `assessment_admission_credits`의 `(run_id, turn_no)`가 작업 단위이고, `reservation_id`, `generation_job_id`, `generation_attempt`가 현재 생성 시도를 식별한다. 생성 재시도는 같은 턴의 반환된 예약을 새 시도로 갱신한다. 동일 시도 재생은 예약을 추가하지 않는다.

대사와 assessment job이 커밋되면 예약은 `RESERVED`에서 `ASSESSMENT`로 이전한다. `output_ready`, raw result 저장, 모델 실행 완료는 반환 조건이 아니다. `assessed_through_turn`이 해당 턴에 도달하거나 무정산 `ABANDONED`가 확정될 때만 반환한다. 앞선 FAILED gap 뒤에 저장된 결과도 계속 계산한다. 생성 실패는 아직 평가로 이전하지 않은 동일 job/attempt 예약만 반환한다. coroutine 취소가 예약을 직접 반환하는 API는 없다. 접수 직후 API가 종료되어 만료된 inline 시도는 현재 assessment worker의 별도 제어 루프가 batch 단위로 찾아, 현재 시도인지 재확인한 후 FAILED로 전환한다. 클라이언트가 돌아오지 않아도 회수하며 이미 커밋된 평가 원본은 보존한다.

예약·이전·반환은 DB trigger가 관리하므로 마이그레이션 후 구 API가 저장한 assessment job도 집계한다. 마이그레이션은 기존 실행 중 생성과 FAILED를 포함한 미반영 평가를 보완한다. 이미 수락한 작업의 저장은 새 예약 한도로 거절하지 않는다. FREE_CHAT 및 turn0 오프닝은 평가 예약에서 제외한다.

## Atomicity and bounds

잠금 순서는 기존 `generation job → run → admission policy`이다. projector는 기존 aggregate/run 잠금 이후 같은 policy를 잠근다. 실패 trigger도 해당 run을 먼저 잠가 상태를 다시 읽고, 이후 policy를 잠근다. 여러 만료 작업은 작업별 트랜잭션에서 정리한다. policy 잠금을 가진 작업이 다른 job/run을 잠그는 역순 경로는 추가하지 않는다. 기존 제한의 cohort 판단과 새 예약은 같은 policy 잠금을 유지해 정책 전환 중 서로 다른 version을 섞지 않는다. 단일 policy 행을 잠근 동안 활성 예약을 집계하고 같은 트랜잭션에서 예약하므로 조회와 INSERT 사이에 다른 접수가 끼어들어 한도를 초과할 수 없다.

새 접수의 policy 잠금 대기는 250ms로 제한하고, 경합·총량 초과는 `503 ASSESSMENT_CAPACITY_EXCEEDED`, `retryable=true`, `Retry-After: 1`로 응답한다. 이 임계구역에는 provider 호출이나 전체 run 재수화가 없다. 활성 예약의 partial index를 사용하며 100/1,000 사용자 실제 용량을 입증하는 수치는 별도 부하 시험에서 확인한다.

## Modes and rollout

- `off`에서도 예약 수명은 기록하지만 새 전체 한도로 거절하지 않는다. 기존 run별 3개 제한은 유지한다.
- 기본 `shadow`에서는 새 한도를 넘었을 접수를 집계하고 기존 run별 3개 제한을 유지한다. 기본 global200/member10은 검증용 후보이며 provider 할당량이 아니다.
- `enforce`에서는 모든 새 평가 대상 접수에 전체·회원 한도를 적용한다. 명시한 `enforce_members`의 회원만 기존 run별 3개 제한을 대체한다. 나머지 회원에게는 기존 제한도 함께 적용한다. 새 한도의 보호 밖에서 다른 회원의 작업이 무한히 늘지 않도록 한다.

정책은 DB의 단일 version으로 관리하며 replica별 환경변수로 켜지 않는다. 설정 갱신에는 이전 version, 처리자, 이유가 필요하고 정책 전문을 감사 테이블에 저장한다. 이미 수락된 작업은 정책 변경으로 삭제하지 않는다. 한도를 현재 적체보다 낮추면 기존 작업을 유지하고 새 접수부터 거절한다.

```bash
# 기본 동작은 원문/회원 목록을 노출하지 않는 집계 조회다.
python -m relationship_quest_chat.operations.admission
# policy JSON의 mode/global_limit/member_limit/enforce_members를 명시한다.
python -m relationship_quest_chat.operations.admission \
  --policy-file /secure/path/admission-policy.json \
  --expected-version 0 --actor operator --reason 'verified cohort rollout'
```

C3 실패 복구, 실제 provider 한도와 지표를 확인한 뒤 검증 회원을 대상으로 전환한다. API는 신규 코드와 Retry-After 전달을 먼저 지원해야 한다. 기존 iOS 성공 응답을 처리 중 200으로 바꾸지 않는다.

## Observe and rollback

`GET /internal/operations`의 `assessmentAdmission`은 mode, reserved, unprojected, oldestSeconds, shadowRejected를 반환한다. DB CLI는 outstanding, byState, mode, version, shadowRejected를 출력한다. 지표에 원문이나 회원 ID를 넣지 않는다. provider/DB 대기 지표와 함께 보고, raw 저장 완료를 cursor 수렴으로 오인하지 않는다.

문제가 생기면 정책을 shadow로 되돌리고 원본·projector·호환 API를 유지한다. 0011 upgrade는 source 테이블 쓰기를 먼저 잠근 후 backfill과 trigger 설치를 원자적으로 수행한다. downgrade 역시 source 쓰기를 먼저 잠근 후 미반영 예약을 검사하고, 남아 있으면 거절한다. 이 DDL 잠금은 5초 안에 얻지 못하면 전체 트랜잭션을 취소하므로, 트래픽이 낮은 때에 배포를 재시도한다. worker 교체는 기존 drain/실제 STOPPED 확인 절차를 지키며 구·신 worker를 겹쳐 실행하지 않는다. 이 문서와 단위·PG 시험 통과만으로 원격 배포나 실제 통화 100명 지원을 선언하지 않는다.
