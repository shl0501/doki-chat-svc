# 로컬 용량 검증

이 도구는 실제 API→Chat HTTP/SSE, 별도 assessment worker 프로세스, PostgreSQL 원장과 projector를 실행한다. 모델 응답만 loopback fixture로 제공한다. Chat 생성·평가는 실제 SDK/adapter를 통과하며 API clip은 0.1초 지연 client와 실제 capacity budget을 사용한다. iOS·WebRTC·음성 또는 실제 provider quota 검증은 포함하지 않는다.

두 저장소의 `.venv`와 Docker가 필요하다. 실행 경로는 새 디렉터리여야 한다. 기존 개발 컨테이너를 재사용하거나 종료하지 않는다.

```sh
.venv/bin/python -m scripts.capacity.run --profile high-100 --check
.venv/bin/python -m scripts.capacity.run --profile high-100 \
  --api-source /private/tmp/api-capacity-1-5-20260908 \
  --output /private/tmp/chat-capacity/high-100-001
```

`--check`는 외부 요청 없이 실행 슬롯·DB·provider fleet 예산을 검증한다. `high-100 --workers 1`은 처리량이 부족해 실패한다. 모든 quota는 합성 수치이므로 `--require-confirmed`에서도 실패하는 것이 정상이다. 실제 배포에는 운영 fleet gate와 실제 계정 quota가 필요하다.

| 프로필 | 열린 통화 / 발화 사용자 | 발화 도착률 | 부하 시간 | 평가 worker |
|---|---:|---:|---:|---:|
| normal-10 | 10 / 3 | 0.15턴/초 | 80초 | 1×4 |
| normal-30 | 30 / 9 | 0.45턴/초 | 80초 | 1×4 |
| normal-100 | 100 / 30 | 1.5턴/초 | 120초 | 1×4 |
| high-100 | 100 / 100 | 6.667턴/초 | 120초 | 3×4 |
| overload-100 | 100 / 100 | 20턴/초 | 30초 + drain + 복구 30초 | 3×4 |
| faults-100 | 100 / 100 | 1.5턴/초 | 429·재접속·느린 읽기 시나리오 | 3×4 |
| reconciliation-backlog | 1 / 1 | 처리량 측정 아님 | 미완료 참조 64개·연결 단절·동일 키 재시도·종료 | 1×4 |
| normal-100-30m | 100 / 30 | 1.5턴/초 | 30분 | 1×4 |
| high-100-30m | 100 / 100 | 6.667턴/초 | 30분 | 3×4 |
| normal-100-2h | 100 / 30 | 1.5턴/초 | 2시간 | 1×4 |
| free-chat-12 | 별도 fixture 회원 1명 | 순차 발화 | 12턴→종료→재진입→1턴 | 1×4 |
| free-chat-long | 별도 fixture 회원 1명 | 매 발화 1024바이트 | 100턴→종료→재진입→1턴 | 1×4 |

생성 0.5초·평가 1초, worker polling 0.25초를 고정한다. 고부하 평가 슬롯은 최악 polling 간격을 더한 1.25초 서비스 예산과 70% 이용률로 산정해 12개를 둔다. 생성 슬롯은 8개다. worker당 DB는 6개, 추가 연결은 0개이며 생성 API는 6+2개, 외부 API는 기존 5+10개를 유지한다. 관리 여유 8개를 포함한 총 DB 할당은 고부하에서 49개로, 시험 예산 80개 이내다.

DB admission 정책을 fixture 회원 전체에 실제 `enforce`로 적용한다. 일반·고활동은 미완료 global 200/member 10개, 과부하는 global 24/member 4개다. 과부하에서도 이미 접수한 요청의 실패를 숨기지 않는다. 지정된 capacity 코드와 retryable, Retry-After를 갖춘 접수 전 429/503만 예상 거절로 구분한다. 부하 중단 후 30초 이내 적체가 없어지고 이어지는 1.5턴/초 복구 구간이 성공해야 한다.

실행기는 전용 PG에 migration/content/fixture를 적용하고 서비스별 기동 검사를 수행한 뒤 부하를 시작한다. source SHA와 dirty 상태, 모든 PID, 유한 pool/slot과 예정 도착률을 manifest에 기록한다. 각 요청의 총 SSE deadline을 45초로 제한하므로 heartbeat만 계속 오는 스트림도 실패로 남는다. 예정 발행과 busy 누락은 성공 요청 분모에서 제거하지 않는다.

`report.json`의 `functional_passed`는 원장 정합성·누락/오류·provider/DB/메모리 한도·회수 검사의 결과다. 일반/고활동 최종 `passed`에는 요청별 서버 추가 지연 p95≤250ms, 원본 결과 준비 이후 projection과 API 이력 반영 상한 p95≤1초가 함께 필요하다. 실패나 계측 누락을 0으로 채우지 않는다. 과부하는 별도 거절·회수 계약으로 판정하며 응답 지연은 그대로 보고한다.

상관 계측은 API ASGI 입구부터 마지막 응답 body까지의 시간에서 같은 job/attempt에 속한 실제 provider 실행 구간의 합집합을 뺀다. 비동기 평가나 clip 시간, 서로 다른 요청의 p95를 차감하지 않는다. 모델 호출의 시작/종료는 같은 호스트의 monotonic 시계를 사용한다. 하위 반영은 전용 fixture trigger의 같은 PostgreSQL 시계로 기록한다. 원본 삽입 시각이 commit보다 앞서므로 이 차이는 원본이 실제 보인 이후 지연의 보수적인 상한이다. fixture schema는 제품 migration에 포함되지 않는다.

30분 시험은 첫 5분을 제외하고 5분 구간별로, 2시간 시험은 첫 10분을 제외하고 20분 구간별로 자원을 비교한다. RSS 중앙값, 미완료 작업·커서 차이·가장 오래된 작업의 나이 p95가 세 차례 연속 증가하면 조사가 필요하므로 불합격 처리한다. CPU는 같은 구간별 중앙값을 보고한다. 종료 후 적체가 사라져도 실행 중 증가를 지우지 않는다. 5초 표본의 안정성만으로 메모리 누수가 없다고 단정하지 않는다.

같은 구간에서 이벤트 루프 지연과 DB 연결 획득, HTTP 연결 풀·API 조회 실행 슬롯·provider admission 대기의 표본 수와 p95를 비교한다. DB 획득 시간에는 새 연결과 pre-ping도 포함되며 SQL 실행 시간은 포함되지 않는다. 적용되지 않는 역할의 지표는 명시하고, 필요한 계측이 없는 구간은 통과시키지 않는다. 이 계측은 동일 호스트의 로컬 시험용이며 제품 코드나 여러 호스트의 시계 동기화를 대체하지 않는다.

결과 디렉터리는 0700, runtime·JWT seed·DB dump는 0600으로 남긴다. 실행 후 자신이 생성한 자식 프로세스와 PG 컨테이너만 정리하고 DB archive와 cleanup 결과를 보존한다. runtime, seed, 비밀번호, dump 또는 원문 로그를 저장소에 추가하지 않는다. 공유할 때는 검토한 집계 보고서만 복사한다.

FREE_CHAT은 선행 PASS 세 단계를 repository/settlement 서비스로 준비한 뒤 실제 HTTP 흐름을 검증한다. 선행 단계 모델·평가를 처음부터 통과한 시험으로 표현하지 않는다. 무정산 종료, 두 통화의 서로 다른 고정 생성 키, 12턴 이후에도 이어지는 대화와 계보를 검사한다.

`free-chat-long`은 전체 이력을 페이지 끝까지 읽고 실제 SDK 요청의 JSON 바이트와 입력 텍스트 바이트를 기록한다. token 수치는 fixture의 `wire bytes / 4` 추정치이며 tokenizer 결과나 실제 과금량이 아니다. 100턴은 시험 길이이며 제품의 턴 상한이 아니다.

`faults-100`은 실패한 첫 요청도 보존한 채 같은 ID 재시도를 검증한다. 생성 진행 중 실제 소켓 단절, 지정 발화의 20% 재접속, 합성 429와 복구를 포함한다. 느린 읽기는 작은 SSE 응답의 읽기를 잠시 미루는 시험이므로 지속적인 TCP backpressure를 입증하지는 않는다. 실제 SIGKILL·lease 만료와 PostgreSQL 연결 강제 종료는 별도 PG 회귀 테스트로 검증한다.

`reconciliation-backlog`는 실제 생성 하나를 12초간 유지한 채 63개의 서로 다른 요청을 보내 `GENERATION_IN_PROGRESS`로 거절되게 한다. API의 미완료 참조가 64개에 도달하면 다음 새 요청이 Chat까지 전달되지 않고 용량 오류로 끝나야 한다. 뒤에 있는 요청을 재시도해 접수한 다음 실제 소켓을 끊고, 앞에 32개가 넘는 미접수 참조가 남아 있어도 유한 결과가 복구되는지 확인한다. 동일 키 재시도의 작업·attempt, 기존 이력 조회, 정산·종료 후 미접수 참조 정리와 자원 회수를 검사한다. DB 행이나 만료 시각을 조작하지 않으며, 실패한 모든 요청을 결과에 보존한다. 이 시나리오는 처리량이나 지속적인 TCP backpressure를 측정하지 않는다.
