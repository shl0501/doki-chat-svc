# 완료 처리 계측과 부하 시험 기록 보완

[문제별 해결 계획](../plans/2026-09-10-completion-contention-remediation.md)의 T1/T2를 구현했다. 자원 배분·ACK 실행 분리·원격 claim 반환 수정과 후속 용량 시험인 T3–T7은 계획 상태다. 기존1,000 사용자 시험의 FAIL을 유지한다. 새 도구로 실제 부하 시험을 다시 실행하거나 배포하지 않았다.

## API 계측

API 통합 소스는 `122261b70206050c33fb04a34f052c2d08c32327`이며, 격리된 `/private/tmp/api-concurrency-v3-20260909`에 있다. 보호된 `/internal/capacity`의 `completion_phases`에서 permit 접수 전 거절, ACK/claim/readiness/apply/retry/release 단계, 실제 backoff 시간을 구분한다. 슬롯 대기와 보유 시간은 별도 의미로 기록한다. 고정12개 phase×7개 outcome과 최근64개 scalar 기록을 사용하며 포화 여부를 표시한다. 사용자·run 식별자와 예외 본문을 운영 지표에 담지 않는다. 기존 실행 순서·배분·lease·release는 유지했다.

구현자·독립 리뷰·root에서 관련60개 시험이 통과했다. Root 실행은3.64초였으며 기존 SQLite FK-drop 경고35개가 있었다. 필수 LLMWiki 검증과 skill 동기화 검사는 통과했고 기존 문서 최신성 경고3개가 남았다.

## 부하 시험

Chat 통합 소스는 `dce9baa7`이다. `progress.jsonl`에 예정 action, 요청 시작·완료·취소, phase, synthetic identity, HTTP response context의 열림·닫힘을 제한된 형식으로 기록한다. 로그는 비공개 파일이며 토큰·본문·대화 segment는 저장하지 않는다. append/flush를 사용하므로 프로세스 종료 뒤 복원을 지원하지만 정전 내구성을 주장하지 않는다.

`partial-summary.json`은 기록된 완료, 명시적 취소, 완료 기록이 없는 right-censored 요청, 아직 관측되지 않은 예정 action을 구분한다. 원래 응답 로그를 먼저 flush한 뒤 진행 완료를 기록한다. 두 파일의 기록이 원자적이라고 주장하지 않는다. 마지막 UTF-8/JSON 줄이 찢어진 경우를 표시하고, 중간 손상·중복·모순 기록은 유효한 증거로 처리하지 않는다.

혼합 driver는 기록이 없거나 불완전하면 정상 종료 코드0만으로 성공할 수 없다. 기존 free-chat·장애·reconciliation fixture에는 혼합 시험 gate를 적용하지 않는다. 첫 실패·기존 성공 조건·1,200초 제한·cleanup 동시성4는 유지했다. workload request/schedule, cleanup, audit와 전체 판정을 구분한다.

현재 normal1000은 논리 통화1,000개/활성 actor300개/15 scheduled action per second의 `mixed_lifecycle`로 표시한다. `open_then_message`와 오프닝만 재시도하는 action을 구분하며, 실제 message POST 시작 수는 별도다. Client HTTP response context 수를 server SSE 수로 표시하지 않는다. 이번 변경에서는 새 server SSE 표본을 수집하지 않아 해당 필드는 null이다.

## 검증

Root 통합 소스에서 관련97개 시험이30.56초에 통과했다. 기존 Starlette 테스트 클라이언트 경고1개가 있었다. 실제 작은 자식 Python 프로세스의 timeout/error와 정상 종료 후 손상된 기록을 포함했으며, PostgreSQL·서비스·부하 실행은 포함하지 않았다. 독립 최종 리뷰에서도 ledger/measure15개 시험이 통과했다.

원본 로그: `/private/tmp/rqc-progress-ledger-final-tests-20260910.log`

SHA-256: `5e20037752dad8253bb6078110087e2963e60401d35d1d32e68c84c910d1c6f9`

```sh
PYTHONPATH=src:. /private/tmp/rqc-concurrency-a6-smoke-20260910/.venv/bin/python -m pytest tests/capacity/test_progress_ledger.py tests/capacity/test_measure.py tests/capacity/test_driver.py tests/capacity/test_evidence_gates.py tests/capacity/test_replica_fixture.py tests/capacity/test_api_role_wrapper.py -q
```

[기록 형식과 한계](../../concurrency/capacity-progress-ledger.md)를 참고한다. 다음 제품 변경의 효과는 수정된 도구로 별도 검증해야 한다.
