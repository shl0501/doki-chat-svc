# 고부하 후보의 원격 전환 조건

이 문서는 로컬 코드와 기존 원격 추적 ref를 검토한 결과다. 현재 AWS 실행 상태를 확인한 기록이 아니며 원격 변경은 수행하지 않았다.

## 적용 대상과 호환성

| 저장소 | 비교한 main | 후보 migration head | 추가 변경 |
|---|---|---|---|
| api-svc | `1254eb1` | `065_turn_reconcile_schedule` | 정상 확인/장애 재시도 분리, 고정 session 요청, 영속 FREE_CHAT 종료, 복구 claim·backoff·접수 상한 |
| chat-svc | `4b3a84e` | `0013_session_aliases` | terminal index, admission credit, 평가 복구 기록, 재개 키 연결 |

신규 API는 session 재시도 시 같은 run을 되찾아야 한다. 이를 위해 모든 Chat replica가 원자적 session 생성과 재개 키 저장을 지원해야 한다. 새 API가 구·신 Chat을 번갈아 호출하는 전환은 지원하지 않는다. API의 기존 nullable writer를 읽을 수 있다는 사실만으로 구 runner가 새로운 session/end 상태를 이해하는 것은 아니다.

`0010_generation_terminal_index`의 transactional index 생성과 `0011_assessment_admission`의 테이블 잠금을 유지보수 시간에 포함한다. 기존 worker의 claim을 중지하고 실행 중 작업을 drain한 뒤 모든 구 replica/process가 실제로 0개인지 확인한다. 확인 후에만 새 worker를 시작하며 구·신 worker가 겹치는 rolling update는 지원하지 않는다.

API `064`와 `065`는 downgrade를 거부한다. `065`의 복구 예약·claim을 모르는 구 API/runner와 새 실행기를 혼합하지 않는다. Chat의 alias/recovery 테이블을 제거하면 재시도·복구 근거가 사라진다. 새로운 기록이 생긴 뒤에는 호환 API, alias를 읽는 Chat과 새 projector를 유지하고 forward recovery한다. 미반영 원본이 남아 있는 상태에서 구 image로 자동 복귀하지 않는다.

## 기존 CI에서 확인한 공백

`deployments/scripts/deploy.sh`는 migration/check 이후 rolling 서비스를 교체하고 worker drain을 수행한다. `.github/workflows/deploy.yml`의 서비스 정렬은 양쪽 변경 시 API를 Chat보다 먼저 처리할 수 있다. 현재 절차에는 API 신규 통화 차단, 실행 중 통화와 session/end runner의 drain, 두 서비스의 의존 순서를 함께 보장하는 단계가 없다.

worker 교체 helper가 구 task의 STOPPED, task-family 전체 0개, 새 task definition의 desired 0을 확인하는 절차는 유지한다. 다만 이 helper만으로 API/Chat 전체의 유지보수 전환이 완성되지는 않는다.

API scale-to-zero에는 ECS desired count뿐 아니라 autoscaling의 최소 용량과 재확장을 함께 통제해야 한다. 검토한 infra deploy-role policy에는 autoscaling 중지나 listener 유지보수 전환 권한이 없었다. 실제 원격 설정은 배포 직전에 다시 확인해야 한다.

## 전환 순서

1. 배포할 API/Chat commit과 image digest, 실제 schema head, 백업 지점과 합산 자원 예산을 고정한다.
2. 신규 통화 유입을 차단하고 이미 접수한 생성·이력·종료 작업을 drain한다. API 프로세스 안에서 자동으로 시작되는 runner도 통제한다.
3. 구 API/Chat 실행 주체와 구 assessment worker를 정지하고 실제 task/process가 0개임을 확인한다. autoscaling이 다시 올리지 않도록 유지한다.
4. 두 DB의 migration을 적용하고 content pin·재개 키·평가 원본의 보존을 검증한다.
5. 새 Chat API와 새 assessment worker를 기동한 뒤 신규 API/runner를 기동한다. 모든 consumer가 호환되기 전에는 admission을 enforce로 전환하지 않는다.
6. 동일 키 재시도, 정상 발화, 평가 반영, FREE_CHAT 종료·재진입, 이력 정합성을 canary로 확인한 뒤 신규 통화를 재개한다.

이 순서를 실행하는 CI 변경안과 검증 자료를 준비하고 최신 main과 대조한 뒤, 원격 push·CI·dev 배포 직전에 사용자 확인을 한 번 받는다. 전환 중 검증에 실패하면 유지보수 상태를 유지하며 구·신 실행 주체를 임의로 섞어 재개하지 않는다. 현재 CI를 그대로 실행해 이 후보를 배포할 수 있다고 간주하지 않는다.
