# 동시성 재설계 통합 상태

현재는 격리된 로컬 구현과 검증 단계다. 원격 push·배포·Terraform·실제 제공자 요청은 실행하지 않았다. 설정 상한, 실제 동시 SSE, 논리 통화 수와 실제 WebRTC 통화 수를 구분한다. 새 제품 기능 flag는 기본 OFF이며 이 문서는 출시 승인서가 아니다.

| 영역 | 구현 상태 | 확인한 범위 / 남은 검증 |
|---|---|---|
| Chat 실행 수명 C7 / API relay A0 | 통합 | 느린 observer를 생성 owner와 분리. 실제 TCP write 차단·연결 종료 후에도 lease 갱신과 PG 정본 완료. API 양쪽 hop·replica 장애 전체 조합은 별도 검증 필요. |
| Chat C1–C4 | 통합 | DB 대기 상한, scalar control, session heads, 얇은 실행 상태·증분 commit/projector. FREE_CHAT 전체 문맥 유지. |
| Chat C5–C6 | 통합, schema0021 | DB-owned lifecycle/assessment credit, generation/RUN_STATE receipt와 정확한 claim/ACK. 신규 DDL 잠금500ms·statement10초 제한, held-writer 실패 후 재실행 확인. |
| API A1–A3 | 통합, schema069 포함 | 로컬 binding 입장 판정, 멱등 receipt 반영, RUN_STATE와 종료 cursor fence. 첫 pinned terminal binding 오류를 실제 통합 시험에서 발견해 수정. |
| API A4–A5 | `cf572a5` 통합, schema070 | due≤20 복구, lease/backoff/quarantine, 정상 check·history 사전 복구 제거, HTTP/control/combined 역할. Root 독립 검토36개 통과. |
| API A6 / Chat C8 | A6/C8 통합 | 역할별 선언 예산과 실제 프로세스 설정 일치 검사. 선언된 배치 검증은 분산 실행 제어 또는 실제 배포 수 조회가 아니다. |
| iOS | 별도 frontend 변경 | 복구503와 영구FAILED 처리, 연결 종료·재연결 경합 수정, 최종 관련10개 Simulator 테스트 통과. 실제 음성 재생/대규모 단말 시험은 미검증. |
| 실제 동시 SSE 측정 | 28개 짧은 관측 실행 | 22 OBSERVED·6 실패. idle/stream1,000개3초 유지, heartbeat/mixed400개 이상에서 갱신 대기열 실패. C7 수정 후 동시 완료25건·heartbeat400개 재시험은 모두 READY였고 일시적 DB 대기열 거절도 복구했다. 수정본 전체 matrix는25 OBSERVED·3 접수 상한 실패였고 운영 용량은 미검증이다. |

## 최신 회귀 근거

Chat 통합 회귀: PostgreSQL **540 passed / 5 skipped**(437.27초), non-PG **3,254 passed**(141.74초). PG 실행은 제품 `cccb79eb` 기준으로 시작했고, 실행 중 추가된 변경은 별도 probe·문서·형식 정리다. non-PG 실행 기준은 `ae770079`다. 원본 로그는 `/tmp/rqc-concurrency-pg-final21.log`, `/tmp/rqc-concurrency-nonpg-final21.log`에 있다. 이후 변경에는 영향 범위에 맞는 검증을 추가한다.

API A4/A5 구현자 회귀: **1,207 passed / 87 skipped**, 관련 실제 PG13개 통과. 이 수치는 `cf572a5` checkpoint의 결과이며 이후 A6 결과로 재사용하지 않는다. Root는 A4/A5 코드와36개 별도 focused 테스트를 독립 확인했고, 신규070 DDL 무한 대기 및 완전히 drain한 뒤에도 downgrade를 막는 조건을 지적했다. 두 항목은 checkpoint 전에 실제 PG 테스트와 함께 수정됐다.

## 보존하는 실패와 미검증 범위

- 기존 `normal1000-03`의 논리1,000통화/300active/15TPS 결과: 요청 실패292건·시작 누락32건, **FAIL 유지**.
- durable feed 두 번째 통합 시험: 기능 정합성 통과지만 server-added p95 **351.601ms >250ms**, **전체 FAIL 유지**. 호스트 동시 작업이 있었더라도 실패 결과를 통과로 바꾸지 않는다.
- 작은 로컬 시험의 단일 지연 수치로 개선률이나 운영 상한을 확정하지 않는다.
- 동일 코드/seed 반복, 실제1/2/4프로세스·replica loss/drain, 장기 soak, 실제 음성·외부 제공자 예산은 아직 모두 충족되지 않았다.

세부 근거: [TCP 연결 종료](2026-09-10-inline-tcp-closure.md), [durable feed 통합](2026-09-10-durable-feed-integration.md), [iOS](2026-09-10-ios-stream-contract.md), [음성 경로](2026-09-10-voice-path-contract.md), [배포 설정 읽기](2026-09-10-fleet-configuration-audit.md).

추가 통합 실패: API `cf572a5`의 control 응답 버전 ID 타입 불일치로10개 종료가 모두45초 후 실패했다. 생성22개와 receipt56개는 반영·ACK됐다. 실제 숫자 계약을 엄격히 적용한 `3c94c24`와 flag OFF 이후 후속 RUN_STATE 발견을 유지하는 `d9c98c8`로 수정했다. 아래 새 paired 재시험은 통과했다. [원본 집계](2026-09-10-a4-integration-failure.json)는 FAIL로 보존한다.

## C7/A6 후속 검증

API `ca88c21` 전체 회귀는 **1,261 passed / 87 skipped**(135.07초)다. A6는 실제 DB pool 설정, 준비·활성 스트림별 입장 상한, 역할별 fleet 예산과 보호된 capacity 조회를 추가한다. 준비 중 지표는 binding을 포함하므로, 배타적인 단계 합계에는 `preparing_without_binding`을 사용한다.

동일한 새 기능을 모두 켠 Chat `30ccddab` / API `ca88c21` paired `normal-10` 재시험은 기능·지연 gate를 통과했다. 논리 사용자10명 / active3명 /0.15 TPS /80초에서 예정12건을 모두 시작했다. 통화 생성·오프닝·종료·최종 이력은 각각10건, 메시지는12건 모두 성공했다. 서버 추가 지연 p95는184.510ms, 종료 p95는1,789.374ms였다. 정본 감사 차이0건, drain 후 활성 credit·미완료 작업0건, 대상 프로세스 종료와 disposable DB 정리도 확인했다. 두 사본의 추적 소스는 고정됐고 미추적 `.venv` 심볼릭 링크만 있었으며 manifest에 그대로 남겼다. 단일 소규모 실행이므로 개선률·운영 용량·장기 안정성은 확정하지 않는다. [비식별 집계](2026-09-10-a6-paired-smoke.json)를 참고한다.

C7의 일시적 DB 접수 포화 재시도는 실제 TCP 재시험에서 commit 거절1회와 renewal 거절14회를 복구했다. 동시 완료25건과 heartbeat400건 모두 동일 attempt1의 READY와 정본이 확인됐고, 종료 후 실행·대기·lease가 남지 않았다. [시험 조건과 원본 근거](2026-09-10-fixed-capacity-reruns.md)는 이전 실패를 보존하며 짧은 관측과 검증된 용량을 구분한다.


## 독립 복원 및 프로세스 구성 검증

위 paired 시험이 남긴 DB 백업을 별도 PostgreSQL17.6 컨테이너에 복원했다. 서비스·consumer를 실행하지 않은 상태에서 통화10건과 run10건의 정본·이력·종료 정합성을 다시 확인했다. API receipt66개와 Chat ACK tombstone66개의 event ID·digest·schema가 서로 일치했고, 원본 백업에서 독립적으로 읽은 전체 집합과도 일치했다. 미전달 event·활성 예약·publisher·assessment credit은 모두0건이었다. 복원 컨테이너는 감사 후 제거했다. [복원 감사 결과](2026-09-10-a6-restored-audit.json)에는 원본 백업·manifest와 감사 도구의 해시를 남겼다.

Chat 프로세스 강제 종료 후 같은 키 재시도는 실제 PG에서12개 검증 항목을 통과했다. 이전 attempt가 재시도 중인 attempt의 결과를 덮어쓰지 못했고, 대화 본문이 정확히 한 번 저장됐다. [강제 종료 근거](2026-09-10-inline-process-loss.md)는 정상 종료를 강제 종료의 증거로 대신하지 않는다.

API HTTP 프로세스1·2·4개와 control1개 구성은 각각8통화의 시작·메시지·종료·이력 감사를 통과했다. 모든 구성에서 HTTP 프로세스의 영속 consumer는0개였고 control에서만4개 finalization·4개 completion·1개 receipt·1개 recovery 작업이 실행됐다. API의 DB 총량은 정상14개, 선언한 HTTP surge까지 포함하면22개이며 다른 역할의 예약58개를 더한 최대값은80개다. [고정 예산 구성 시험](2026-09-10-api-replica-smoke.md)은 연결 분산·장애 중 잔여 처리량이나 운영 부하 시험을 대신하지 않는다.

수정된 단일 Chat 프로세스의 전체28개 SSE 조건에서는25개가 목표를 유지했다. heartbeat800개는701개, heartbeat1,000개는989개, mixed1,000개는578개에서 DB 호출 접수 상한에 도달했다. 수락된 작업은 모두 READY와 정본 저장을 완료했고 실행·lease·대기 자원은 남지 않았다. 이 시험은 실제 TCP지만 저장소는 메모리이며 각 목표 유지 시간은3초다. [전체 결과와 원본 파일](c7-fixed-full28-2026-09-10/README.md)을 운영 용량으로 해석하지 않는다.

## 100명 고부하 후속 실행

같은 고정 소스 Chat `30ccddab` / API `ca88c21`에서 기존 `high-100` 조건(100명 모두 active,6.667 TPS,120초,메시지800건)을 변경 없이 실행했다. 예정800건을 모두 시작했고 메시지·clip800건,통화 생성·오프닝·종료100건이 모두 성공했다. 정본·최종 이력 감사 차이는0건이었으며 기능·기존 지연 gate를 통과했다. 서버 추가 지연 p95는211.065ms였다. 샘플링한 Python 프로세스 전체 RSS 최대값은약793.7MiB,DB 연결 최대값은29개였다. 대상 프로세스와 disposable 컨테이너는 모두 정리했다.

통화 종료 p95는6,127.938ms로 추가 목표 후보3초에는 못 미쳤다. 기존 gate의 PASS와 이 미달 사실을 함께 보존한다. 단일 짧은 합성 제공자 시험이므로 성능 개선률·100명 실제 음성 출시·장기 안정성은 확정하지 않는다. [비식별 결과](2026-09-10-a6-high100.json)를 참고한다.


## 1,000명 후속 실행과 독립 복원

같은 고정 소스 Chat `30ccddab` / API `ca88c21`에서 `normal-1000-probe`를 끝까지 실행했다. 논리 사용자1,000명 중300명이 활성 상태이고15 TPS를300초 동안 제공하는 조건이다. 예정4,500회 중4,129회를 시작했고, 통화 교체 처리 때문에 해당 사용자가 계속 바쁜371회는 시작하지 못했다. 초기 통화 생성과 오프닝1,000건은 모두 성공했지만 전체 HTTP 요청 시도604건이 실패했다. 메시지59건, 재오프닝110건, 종료435건이며 같은 통화에 대한 재시도가 포함되므로 실패 사용자 수가 아니다. 서버 추가 지연 p95는1,186.341ms로250ms 기준을 넘었다. 기능·지연 gate 모두 **FAIL**이다. [실패를 보존한 비식별 집계](2026-09-10-a6-normal1000.json)를 참고한다.

생성 실행 한도16에 도달한 거절은 로그에서 확인했다. 평가 관련503은 기존 코드가 SQL 잠금 시간 초과도 같은 오류로 매핑하므로 실제 대기 한도 초과라고 단정할 수 없다. 관측된 assessment credit 최대값은200개 한도 중32개였고, 평가 시작 대기 p95는287ms였다. 새 진단은 한도 초과와 잠금 시간 초과를 구분하며 응답·한도·재시도 의미를 바꾸지 않는다. 프로세스 분산 효과는 아직 미확정이다.

실패한 부하 시험에서도 수락된 생성4,723건(오프닝1,300건과 메시지3,423건)의 정본 감사는 통과했다. 별도 PostgreSQL17.6에 백업을 복원하고 서비스나 consumer를 실행하지 않은 채 다시 감사했다. 전체 통화·run1,300개와 원본 백업의 전체 집합이 일치했고, receipt8,470개와 ACK tombstone8,470개의 ID·digest·schema가 일치했다. 활성 예약·publisher·assessment credit·미전달 event는 모두0개였다. [독립 복원 결과](2026-09-10-a6-normal1000-restored-audit.json)는 데이터 정합성의 증거이며 부하 시험의 FAIL을 변경하지 않는다.

100명 고부하 백업도 같은 방식으로 복원해100개 통화·run,receipt2,541개와 tombstone2,541개의 정합성을 확인했다. [100명 독립 복원 결과](2026-09-10-a6-high100-restored-audit.json)를 남겼다. 두 복원 컨테이너와 원래 시험 프로세스는 모두 정리했다. 모든 시험은 로컬 합성 제공자를 사용했으며 실제 음성1,000통화·고정 CPU 용량·운영 배포 검증을 대신하지 않는다.


## 분산 구성의 첫 100명 시험

Chat `37c8f529` / API `4247c6c`를 고정하고 HTTP2개·control1개·Chat2개·평가 worker3개로 `high-100`을 실행했다. 예정800건을 모두 시작했고 메시지·clip800건,통화 생성·오프닝·종료·최종 이력100건에서 HTTP 오류가 없었다. 정본·이력·전체 run 감사가 통과했고 모든 프로세스의 자원 회수와 disposable DB 정리를 확인했다. 서버 추가 지연 p95는197.291ms,종료 p95는4,958.754ms였다.

종합 원본 결과는 **FAIL**이다. 시험 도구가 HTTP 역할에 없는 control 전용 lifecycle completion·execution budget·finalization 기록을 각 HTTP 프로세스에서 요구해6개 검증 오류가 발생했다. [최초 분산 시험 원본 판정](2026-09-10-fleet-high100-first.json)을 보존하고 역할별 검증을 수정한 뒤 별도 판정을 남긴다. 기존 combined 프로세스와는 API 소스·control 실행 수·DB 구성이 달라 이 숫자만으로 개선률을 단정하지 않는다. 고정 CPU 시험도 아니다.

실제 API 클라이언트가 응답을 읽지 않는 시험에서는 내부 relay 자원이 해제된 뒤에도 외부 ASGI sender가 남는 경로를 발견했다. 두 `BaseHTTPMiddleware`가 중간 응답 채널을 만들어 실제 소켓 전송을 내부 timeout 범위 밖으로 옮겼다. API `9a50d3f`는 요청 기록·보안 헤더 미들웨어를 직접 ASGI 전달로 바꿔 기존 송신 제한이 실제 send를 감싸도록 한다. 구현자59개,독립 검토17개,통합 검토7개 회귀가 통과했으며 실제 소켓 닫힘은 후속 TCP 시험으로 별도 확인한다. 첫 시험의 합성 응답8,000자는 실제 생성 계약500자를 넘었으므로 실패 원본을 보존하고 올바른 계약 검사와 정상 읽기 대조군을 추가했다.


1,000명 원본의 종료 지연을 별도로 분석했다. 종료 실패435건 중345건은1초 미만의 빠른 거절이고90건은44초 이상이었다. 종료 관찰자 최대128개와394회 관찰자 접수 거절,공용 control의373회 queue-full·234회 대기 시간 초과,2,693회 generation-pending 완료 보류가 기록됐다. 이들은 호출·재시도 단위 관측 수이며 서로 더해 실패 사용자 수로 해석하지 않는다. 성공한 completion 실행 p95는153ms로,45초 종료 대기가 단일 completion 작업의 실행 시간이라는 근거는 없다. 평가 대기 p95는287ms,projection p95는72.7ms였고,API CPU 샘플 p95는한 코어 기준93.3%였다. 장기 평가 적체보다는 종료 대기·공용 제어 접수·프로세스 처리 여유가 부족한 상태가 관측됐다. 개별 generation-pending의 원인은 cutoff·receipt 시각을 연결하기 전에는 확정하지 않는다.

구성 비교의 수치를 정정한다. 원래 combined API의 `normal-1000`은 control 실행 슬롯4개였고,`high-100`은2개였다. 새 분산 fixture는 두 profile 모두control4개다. 따라서1,000명 비교에서 control 슬롯 자체를2개에서4개로 늘렸다고 설명하면 안 된다. combined API의 DB15개와분산 API 총14개 차이,역할 분리와 CPU 제한 부재를 각각 기록한다.


## 실제 송신 중단과 프로세스 간 재연결 후속 검증

유효한 500자 생성 응답을 사용하는 TCP 시험에서 정상 읽기 대조군은 통과했다. 응답을 읽지 않는 조건도 운영체제 수신 버퍼에 전부 들어가 실제 송신 차단이 발생하지 않았으므로 `NOT_EXERCISED`로 남겼다. 이후 시험 전용 SSE 주석 바이트를 추가한 조건에서 실제 송신 차단과 5초 제한은 관측됐지만, 일반적인 소켓 close가 남은 버퍼를 비우려고 기다려 45초 안에 `connection_lost`가 발생하지 않았다. 이 결과는 FAIL로 보존하며, 주석 추가 조건을 정상 응답 크기나 처리 용량의 증거로 사용하지 않는다.

API `cd0b2234`는 실제 HTTP 프로토콜이 현재 요청에만 유효한 송신 중단 콜백을 제공하도록 한다. relay의 송신 제한이나 비정상 관찰 종료 시 실제 transport를 중단하며, 요청 세대 검사를 통해 이전 요청의 콜백이 재사용된 연결을 끊지 못하게 한다. 설치된 환경의 기존 h11/httptools 선택을 유지한다. 구현자 70개, 통합 검토 11개, 독립 검토 18개 테스트가 통과했고, 두 처리 방식에서 연속 요청의 오래된 콜백이 무효임을 추가 확인했다. 이 테스트는 실제 읽기 중단 TCP 검증을 대신하지 않으며 후속 실행이 남아 있다.

새 프로토콜을 사용하는 실행 진입점은 API 이미지와 자체 Compose에 반영했다. 별도 deployments 저장소의 로컬 실행 명령 수정은 격리 사본 `/private/tmp/deployments-api-protocol-entrypoint-20260910`의 `2b85b99`에 보관했다. 원래 저장소의 미커밋 변경은 유지했고 배포는 실행하지 않았다. 시험 도구도 실제 API 프로토콜을 상속하고 사용 여부를 기록하도록 했다.

고정된 Chat `f38e04e5` / API `9a50d3f`의 HTTP 2개·control 1개·Chat 2개 `normal-1000-probe` 실행은 후반 통화 교체 구간에서 종료 503과 생성 용량 초과를 관측했다. 전체 판정·수치와 정합성 감사는 실행 종료 후 별도 보존한다. 실행 도중 소스·부하·상한은 변경하지 않았다. 위 소켓 중단 수정은 이 고정 부하 실행의 API 소스에 포함되지 않는다.
