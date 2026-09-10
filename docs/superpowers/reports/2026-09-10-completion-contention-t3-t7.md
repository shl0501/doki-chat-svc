# 완료 처리 경쟁 T3–T5 구현과 T6 미실행

[문제별 해결 계획](../plans/2026-09-10-completion-contention-remediation.md)의 T3–T5를 격리 소스에서 구현했다. T6 분리 부하 시험과 1,000명 혼합 재시험은 실행하지 않았다. 기존 normal-1000 FAIL은 그대로 보존한다. 원격 push·배포·실제 제공자 요청은 하지 않았다.

## 소스

- Chat 작업 시작: `d1d8bee9165826627638a7708e900a16f9e8e8d7`
- Chat 분기: `codex/completion-contention-t3-t7-20260910` at `276f47231994f1247f32d9a7e25a0148d94d2c20`
- API 작업 시작: `122261b70206050c33fb04a34f052c2d08c32327`
- API 격리 worktree: `/private/tmp/api-t3-t7-20260910`
- API HEAD: `79e544f`

API 커밋:

- `2869868` 같은 총량 역할 바닥값 (기본 OFF)
- `1f541cb` ACK 고정 워커를 apply와 분리
- `f45587a` APPLY_FAILED 로컬 재시도 커밋 뒤 원격 claim 반환
- `79e544f` 바닥값·HTTP/DB 총량 검사 보강

Chat 커밋:

- `276f4723` lifecycle/inline-db 같은 총량 역할 바닥값 (기본 OFF)

원본 Chat `24ab`와 API `/private/tmp/api-concurrency-v3-20260909`는 덮어쓰지 않았다.

## T3 같은 총량 배분

API control 실행 슬롯 총량은 `call_finalization_concurrency` 그대로다. 역할은 normal / completion / receipt / recovery. 예약 바닥값이 비어 있으면 다른 역할이 빌릴 수 있고, 실행 중인 작업은 회수를 위해 취소하지 않는다. 대기열은 전역 상한을 유지하되, 아직 줄을 서지 않은 바닥값 역할에게 대기 자리를 남겨 둔다. 실험용 4슬롯 바닥값 receipt=1, completion=1, normal=1, recovery=0은 테스트/설정 값이며 운영 권장값이 아니다. 플래그 `chat_execution_role_partition_enabled` 기본값은 OFF이며 기존 receipt 단독 예약 플래그와 함께 켤 수 없다.

Chat은 기존 lifecycle 러너 2칸과 inline-db 러너 8칸을 늘리지 않는다. receipt/lifecycle 바닥값과 renewal 바닥값은 각각 해당 러너 총량 안에서만 나눈다. API 프로세스의 lifecycle+inline-db 합은 DB pool+overflow를 넘지 못하게 `validate_api`에서 검사한다. 기본값 2+8=10, pool 5+5=10. 플래그 기본값은 OFF.

독립 검토는 API T3 spec pass, quality needs fixes였다. 바닥값 매핑과 동일 총량 HTTP/DB 비교 테스트를 후속 커밋에서 보강했다.

## T4 ACK 분리

run-event ACK는 더 이상 apply와 같은 permit 안에서 직렬로 돌지 않는다. apply 소비자 1개와 ACK 워커 1개가 같은 실행 총량을 사용한다. 이벤트별 unbounded task는 만들지 않는다. exact token/digest/version 펜싱과 배치 1..20 상한은 유지한다. 이 변경은 플래그 없이 항상 켜진다. lifecycle completion ACK는 아직 completion permit 안에 있다.

## T5 원격 임대 반환

`LIFECYCLE_APPLY_FAILED` 로컬 재시도가 RETRY로 커밋된 뒤에만, 행이 미반영·비소유·동일 operation/digest/attempt일 때 정확한 remote claim을 반환한다. 재시도 커밋이 불명이거나 lease lost이거나 다른 applier가 이미 반영했으면 반환하지 않는다. `claim is None` 전체에 release를 넣지 않았다. crash fallback 120초 임대 길이는 바꾸지 않았다. 이 변경은 플래그 없이 항상 켜진다.

## 검증

API focused: 역할 배분·fleet·receipt/ACK·completion retry release 포함 관련 시험 통과. 기존 SQLite FK-drop 경고는 유지. `python scripts/llmwiki validate`와 `python scripts/sync-agent-skills --check` 통과, 기존 문서 최신성 경고 3개.

Chat focused: bounded runner, lifecycle HTTP, run-events HTTP, inline commit capacity, progress ledger/measure 관련 시험 통과.

실제 PostgreSQL 부하, 1,000 동시 SSE, 생성 처리량 단독, 종료 처리량 단독, normal-1000 혼합 재시험은 이번 실행에 없다. 이전 FAIL 산출물은 덮어쓰지 않았다.

## T6/T7 남은 제약

연결 수용·생성 처리량·종료 처리량·혼합 시험을 분리해 다시 돌리기 전에는 1,000 통화 지원을 선언하지 않는다. T3 플래그를 켠 부하는 별도 실험이다. T4/T5는 기본 경로를 바꾸므로 다음 혼합 시험의 기준 소스는 API `79e544f` / Chat `276f4723`이다. 기존 1,200초 driver 제한과 cleanup 동시성 4는 유지해야 한다. 같은 호스트 결과를 multi-host/WebRTC/provider 용량으로 해석하지 않는다.


## T6 분리 실측

도구는 Chat `25f702d8`에 넣었다. 기존 FAIL 산출물은 덮지 않았다. timeout·슬롯·성공 조건을 늘려 통과시키지 않았다.

### 연결 수용

합성 loopback SSE 1,000개를 8초 동안 동시에 유지했다. peak 1,000, sustained 1,000, 오류 0. 판정은 TRANSPORT_OBSERVED이며 제품 생성·혼합 용량이 아니다. 클라이언트 RLIMIT_NOFILE soft 1,048,575. 산출물 `/private/tmp/rqc-t6-connection-hold-20260910/connection-hold.json` SHA-256 `eb7c02d63aceb3f2c6d6db34de8ba506f940b0810264ad733594b55fd4a008b2`.

### 생성 처리량

`generation-throughput-100`: 예정 메시지 90건을 모두 시작했고 HTTP 200 90건, busy 0, lifecycle retry로 대체하지 않았다. 기능 경로는 통과했고 혼합 시험의 서버 추가 지연 250ms 기준은 실패(메시지 p95 1,066.9ms)로 남겼다. SHA-256 `92a1d0d2511e250e82bf2346b9186b97700d023540a64470a477b4a70de6eb22`.

첫 시드 실패 `API_ENV accepts capacity settings only` 로그는 `/private/tmp/rqc-t6-generation-100-20260910`에 보존했다.

### 종료 처리량

`end-throughput-100`: 준비된 100통화에 독립 end 도착 60건이 모두 200이었다. 재시도(repeat_end)는 없었다. 첫 요청 p95 2,558ms. cleanup에서 나머지 40건도 200. 혼합 기능 판정은 FAIL로 남겼다. SHA-256 `98b0d4cf15367c4fc27d2560b4fd6bcb3e3ea5e741c65f23462d4d08d1077354`.

### 혼합 1,000

기존 `normal-1000-probe`를 API `79e544f`(T4/T5 포함, T3 OFF) / Chat `25f702d8`에서 실행했다. drain 30초 제한으로 TimeoutError. 예정 4,500 중 시작 4,178, busy 322. 메시지 실패 1,926(생성 용량 1,375, 평가 용량 509, 저장 용량 42). 종료 258건 중 성공 17, CHAT_SETTLEMENT_UNAVAILABLE 193, DRIVER_CANCELLED 48. 전체 판정 FAIL. 감사는 완료되지 않았다. partial SHA-256 `1008670f3085af2172340f034c14a16fc6bf14ba07d8f88726680d036aa6030f`. fatal SHA-256 `edb1c3b698367b7cb4178493bb070d7b6d3d7fbb9c893f81117fb3275162287e`.

1·2·4 프로세스 비교와 T3 플래그를 켠 혼합 시험은 실행하지 않았다. 1,000 통화 지원을 선언하지 않는다.
