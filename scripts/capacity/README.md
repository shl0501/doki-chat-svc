# 로컬 용량 검증

이 도구는 실제 API→Chat HTTP/SSE, 별도 assessment worker 프로세스, PostgreSQL 원장과 projector를 실행한다. 모델 응답만 loopback fixture로 제공한다. Chat 생성·평가는 실제 SDK/adapter를 통과하며 API clip은 0.1초 지연 client와 실제 capacity budget을 사용한다. iOS·WebRTC·음성 또는 실제 provider quota 검증은 포함하지 않는다. 이 범위와 출시 필수 증거의 차이는 [출시 검증 기준](../../docs/release-verification-20260909.md)에 기록한다.

두 저장소의 `.venv`와 Docker가 필요하다. 실행 경로는 새 디렉터리여야 한다. 기존 개발 컨테이너를 재사용하거나 종료하지 않는다.

```sh
.venv/bin/python -m scripts.capacity.run --profile high-100 --check
.venv/bin/python -m scripts.capacity.run --profile high-100 \
  --api-source /private/tmp/api-capacity-1-5-20260908 \
  --output /private/tmp/chat-capacity/high-100-001
```

`--check`는 외부 요청 없이 실행 슬롯·DB·provider fleet 예산을 검증한다. `high-100 --workers 1`은 처리량이 부족해 실패한다. 모든 quota는 합성 수치이므로 `--require-confirmed`에서도 실패하는 것이 정상이다. 실제 배포에는 운영 fleet gate와 실제 계정 quota가 필요하다.

`python -m scripts.capacity.command_stage_hops RUN_DIR [--buckets] [--json]`은 실행 디렉터리의 `api.command-stages.jsonl`만 읽어 종료 요청을 통화 단위로 다시 이어 붙이고 hop별 지연(intent_commit, claim 대기, http_send, Chat 실행·완료 수거, completion settlement, observer 기상, 합계)의 건수·p50·p95·max를 낸다. call_id만 있는 span과 run_id만 있는 span은 observer_wait의 대응으로 묶는다. session 명령은 readiness의 `due_age_ms`로 claim 대기를 내고, `--buckets`는 10초 구간별 도착·claim 건수와 dispatch_claim·http_send·settlement_commit p50 표를 덧붙여 부하 파동 구간을 찾는다. 표본이 없는 구간은 0이 아니라 `-`(JSON에서는 null)로 남긴다. 백분위는 R04 즉석 분석과 같은 순위(정렬 표본의 `int(q·n)`번째)를 써서 동결 기록의 수치(end100 합계 p50 2,997ms·p95 4,671ms)와 일치한다.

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
| launch-1000 (계획) | 1,000 / profile 고정값 | 15턴/초 | 300초 | 다중 replica sizing 중 |
| free-chat-12 | 별도 fixture 회원 1명 | 순차 발화 | 12턴→종료→재진입→1턴 | 1×4 |
| free-chat-long | 별도 fixture 회원 1명 | 매 발화 1024바이트 | 100턴→종료→재진입→1턴 | 1×4 |

생성 0.5초·평가 1초, worker polling 0.25초를 고정한다. 고부하 평가 슬롯은 최악 polling 간격을 더한 1.25초 서비스 예산과 70% 이용률로 산정해 12개를 둔다. 생성 슬롯은 8개다. worker당 DB는 6개, 추가 연결은 0개이며 생성 API는 6+2개, 외부 API는 기존 5+10개를 유지한다. 관리 여유 8개를 포함한 총 DB 할당은 고부하에서 49개로, 시험 예산 80개 이내다.

초기 제품 출시 목표는 실제 동시 통화 1,000개다. 이 로컬 probe는 그중 백엔드 동시 논리 session/message 부분을 검증한다. profile은 15턴/초, 300초, 평가 worker 7개×4슬롯, generation 16슬롯, API runner 4슬롯으로 구현됐다. 현재 Chat harness `282e6e1`는 제품 source `a8366a4`를 유지하며 전체 Ruff와 capacity suite 366개를 통과했다. API `aadc44e`는 실제 PostgreSQL·migration 전체 suite 975개를 0 skip으로 통과했다. 첫 `normal1000-v2-01`은 예정 4,500 중 시작 4,411, missed 89, message 103개 실패와 fatal audit로 `report.json`이 없어 원래 실행은 **FAIL / audit INCOMPLETE**다. 복원본 추가 정본 감사는 COMPLETE/FAIL, unverifiable 0으로 오류 168건과 orphan/unbound run 10개를 확인했다. 다수는 `/end` 503 뒤 잘못 계속된 driver의 invalid call-only 흐름에서 생겼지만, 정상 opening-first call 1건의 greeting history 유실은 당시 확인된 제품 blocker였으며 API `aadc44e`의 PostgreSQL 시각 admission과 PG 회귀에서 수정·검증됐다. 전자를 모두 서비스 데이터 손상으로 분류하지 않으며 실패 수치는 그대로 보존한다.

현재 harness는 `/end` HTTP 200과 같은 양의 정수 `call_id`를 모두 확인해야 종료하고, 실패하면 pending call을 유지해 추가 message를 막는다. opening은 같은 call의 연속 attempt 증거로만 재시도하고 canonical·history 감사도 엄격하게 유지한다. API admission은 pair lock 뒤 기존 `INSERT ... RETURNING`에서 PostgreSQL `clock_timestamp()`를 사용하며 추가 roundtrip·migration은 없다.

같은 설정의 `normal1000-v2-02`도 **FAIL**했다. 예정 4,500/시작 4,455/missed 45, 실제 14.2766TPS였고 message 4,283/성공 4,271/실패 12, opening/history/end 503은 68/208/36건이다. 서버 추가 p95는 1,275.012ms다. final cleanup end·history 각 1,000건은 모두 HTTP 200이다. canonical accepted 5,571건·미등록 job 0, run/call 1,300/1,300·orphan 0, credit·cursor 0은 통과했지만 전체 실패를 상쇄하지 않는다.

반환된 history 1,922페이지·33,706개 항목 검사는 통과했으나 latest 50 완전성·순서는 검사하지 않아 public-history 전체 자격은 미검증이다. 최신 harness는 provider·assessment 직접 검사와 exact final/latest-page history를 보강했다. lifecycle pending intent 36→155와 oldest due 20.68초, REST admission 실패 595건과 generation 16슬롯 거절은 관찰했지만 observer·stream permit 점유는 직접 측정하지 않았다. HTTP pool 실패 0·acquire p95 0.001ms와 assessment oldest 1.4–1.9초 때문에 해당 pool·worker 증설 근거는 없다. 단순 2배 replica는 DB·permit·합성 TPM 예산을 초과하므로 replica-aware harness와 shared DB 동일 키 retry·crash를 먼저 검증한다. 이전 history response-content 감사도 여전히 불가능하다. 실제 iOS·오디오·gateway·다중 replica·원격 topology·유료 provider 검증도 출시 자격에 필요하다.

첫 800개 provider admission의 모든 8턴 cohort에서 output reserve 포함 call당 36,595→39,899 token을 측정했다. 15턴/초=900턴/분에서 최대 예약은 35.9091M token/분이고 70% 목표 이용률 필요량은 51.2987M TPM이다. launch probe의 합성 예산은 Chat 55M TPM, assessment worker 7개×각 10M TPM, API 10M TPM으로 fleet 135M/160M TPM이다. RPM은 90,000/100,000, provider concurrency는 48/64다. 기존 profile의 Chat 10M TPM을 그대로 사용하지 않는다. profile, 환경과 fleet 검사값은 실행 전에 모두 일치해야 하며 시험 중 튜닝하지 않는다.

첫 100개 synthetic completion token usage 16,018은 실제 유료 사용량이나 비용이 아니다. 8턴보다 긴 FREE 전체 prompt의 길이·내용 다양성은 예약량을 더 늘릴 수 있으므로 실제 vendor quota calibration이 별도로 필요하다.

DB admission 정책을 fixture 회원 전체에 실제 `enforce`로 적용한다. 일반·고활동은 미완료 global 200/member 10개, 과부하는 global 24/member 4개다. 과부하에서도 이미 접수한 요청의 실패를 숨기지 않는다. 지정된 capacity 코드와 retryable, Retry-After를 갖춘 접수 전 429/503만 예상 거절로 구분한다. 부하 중단 후 30초 이내 적체가 없어지고 이어지는 1.5턴/초 복구 구간이 성공해야 한다.

실행기는 전용 PG에 migration/content/fixture를 적용하고 서비스별 기동 검사를 수행한 뒤 부하를 시작한다. source SHA와 dirty 상태, 모든 PID, 유한 pool/slot과 예정 도착률을 manifest에 기록한다. 각 요청의 총 SSE deadline을 45초로 제한하므로 heartbeat만 계속 오는 스트림도 실패로 남는다. 예정 발행과 busy 누락은 성공 요청 분모에서 제거하지 않는다.

`report.json`의 `functional_passed`는 원장 정합성·누락/오류·provider/DB/메모리 한도·회수 검사의 결과다. 일반/고활동 최종 `passed`에는 요청별 서버 추가 지연 p95≤250ms, 원본 결과 준비 이후 projection과 API 이력 반영 상한 p95≤1초가 함께 필요하다. 실패나 계측 누락을 0으로 채우지 않는다. 과부하는 별도 거절·회수 계약으로 판정하며 응답 지연은 그대로 보고한다.

상관 계측은 API ASGI 입구부터 마지막 응답 body까지의 시간에서 같은 job/attempt에 속한 실제 provider 실행 구간의 합집합을 뺀다. 비동기 평가나 clip 시간, 서로 다른 요청의 p95를 차감하지 않는다. 모델 호출의 시작/종료는 같은 호스트의 monotonic 시계를 사용한다. 하위 반영은 전용 fixture trigger의 같은 PostgreSQL 시계로 기록한다. 원본 삽입 시각이 commit보다 앞서므로 이 차이는 원본이 실제 보인 이후 지연의 보수적인 상한이다. fixture schema는 제품 migration에 포함되지 않는다.

30분 시험은 첫 5분을 제외하고 5분 구간별로, 2시간 시험은 첫 10분을 제외하고 20분 구간별로 자원을 비교한다. RSS v2는 warmup 뒤 완전한 창이 4개 이상일 때 프로세스별 512MiB·소유 Python fleet 4GiB 절대 상한, 창 중앙값의 모든 쌍으로 계산한 강건한 중앙 기울기(MiB/시간), 처음·마지막 창의 순증가량과 완료 작업 1,000개당 MiB를 기록한다. worker의 완료 작업 분모는 fleet assessment `DONE` 노출량이다. CPU도 같은 구간별 중앙값을 보고한다.

v1의 작은 연속 RSS 증가, 마지막 중앙값이 예산 80% 이상, 순증가가 예산 1% 이상, 또는 72시간 안에 예산 80% 도달 투영은 경고다. 같은 제품·workload·topology의 독립 실행에서 양의 순증가가 재현되고 24시간 안에 80% 도달로 투영되면 출시 blocker다. 첫 관측은 임시 위험 경고이며 나머지 필수 시험을 자동 중단하지 않는다. 완료 객체의 무제한 보존은 hard blocker다. queue·cursor·oldest·timing coverage는 계속 엄격하게 판정한다. 5초 표본의 안정성만으로 누수 없음을 단정하지 않는다. 사용자 기준 변경 뒤의 추가 침습 메모리 분석은 전체 20분으로 제한하며, 앞선 약 30분 계측 진단은 별도 증거로 보존한다.

판정 정책이 바뀌어도 기존 `report.json`을 다시 쓰지 않는다. 원본, 정책 버전과 SHA-256 sidecar를 함께 보존하고 새 reducer 결과는 별도 파일로 기록한다. 실패한 요청은 후속 성공이나 다른 profile의 성공으로 분모에서 제거하지 않는다.

같은 구간에서 이벤트 루프 지연과 DB 연결 획득, HTTP 연결 풀·API 조회 실행 슬롯·provider admission 대기의 표본 수와 p95를 비교한다. DB 획득 시간에는 새 연결과 pre-ping도 포함되며 SQL 실행 시간은 포함되지 않는다. 적용되지 않는 역할의 지표는 명시하고, 필요한 계측이 없는 구간은 통과시키지 않는다. 이 계측은 동일 호스트의 로컬 시험용이며 제품 코드나 여러 호스트의 시계 동기화를 대체하지 않는다.

결과 디렉터리는 0700, runtime·JWT seed·DB dump는 0600으로 남긴다. 실행 후 자신이 생성한 자식 프로세스와 PG 컨테이너만 정리하고 DB archive와 cleanup 결과를 보존한다. runtime, seed, 비밀번호, dump 또는 원문 로그를 저장소에 추가하지 않는다. 공유할 때는 검토한 집계 보고서만 복사한다.

FREE_CHAT은 선행 PASS 세 단계를 repository/settlement 서비스로 준비한 뒤 실제 HTTP 흐름을 검증한다. 선행 단계 모델·평가를 처음부터 통과한 시험으로 표현하지 않는다. 무정산 종료, 두 통화의 서로 다른 고정 생성 키, 12턴 이후에도 이어지는 대화와 계보를 검사한다.

`free-chat-long`은 전체 이력을 페이지 끝까지 읽고 실제 SDK 요청의 JSON 바이트와 입력 텍스트 바이트를 기록한다. token 수치는 fixture의 `wire bytes / 4` 추정치이며 tokenizer 결과나 실제 과금량이 아니다. 100턴은 시험 길이이며 제품의 턴 상한이 아니다.

`faults-100`은 실패한 첫 요청도 보존한 채 같은 ID 재시도를 검증한다. 생성 진행 중 실제 소켓 단절, 지정 발화의 20% 재접속, 합성 429와 복구를 포함한다. 느린 읽기는 작은 SSE 응답의 읽기를 잠시 미루는 시험이므로 지속적인 TCP backpressure를 입증하지는 않는다. 실제 SIGKILL·lease 만료와 PostgreSQL 연결 강제 종료는 별도 PG 회귀 테스트로 검증한다.

`reconciliation-backlog`는 실제 생성 하나를 12초간 유지한 채 63개의 서로 다른 요청을 보내 `GENERATION_IN_PROGRESS`로 거절되게 한다. API의 미완료 참조가 64개에 도달하면 다음 새 요청이 Chat까지 전달되지 않고 용량 오류로 끝나야 한다. 뒤에 있는 요청을 재시도해 접수한 다음 실제 소켓을 끊고, 앞에 32개가 넘는 미접수 참조가 남아 있어도 유한 결과가 복구되는지 확인한다. 동일 키 재시도의 작업·attempt, 기존 이력 조회, 정산·종료 후 미접수 참조 정리와 자원 회수를 검사한다. DB 행이나 만료 시각을 조작하지 않으며, 실패한 모든 요청을 결과에 보존한다. 이 시나리오는 처리량이나 지속적인 TCP backpressure를 측정하지 않는다.

최신 strict-evidence harness `282e6e1`의 FREE 12·fault·overload·reconciliation·FREE 100 단기 시험 5개는 모두 통과했다. 최종 `normal1000-v2-03`은 예정 4,500/시작 4,446/missed 54, 실제 14.28996TPS였고 message·opening·history·end 실패 21·58·198·43건과 서버 추가 p95 1,424.414ms로 **FAIL**했다. 실패 320건은 모두 `retryable=true`와 `Retry-After: 1`을 보존했다. strict canonical accepted 5,566건, exact final history 1,000페이지와 inflight 940페이지·총 34,269항목, provider·assessment·telemetry·resource·cleanup은 통과했지만 처리량·availability·지연 실패를 상쇄하지 않는다.

## CPU 제한 실행(`--cpu-profile`) — 설계만, 미구현

2026-11-02 기준 구현하지 않았다. LLD-E 4.1의 "운영 Fargate CPU 조건 재현" 옵션을 쓰려면 아래 변경이 모두 필요하고, 그 절반이 실행기를 Linux 컨테이너 안으로 옮기는 일이라 작은 변경이 아니다. 그때까지 이 실행기의 CPU 범위는 위 설명과 `FLEET_LOAD.md`대로 "호스트 CPU 무제한"이며, 결과로 고정 CPU 한계나 선형 확장을 주장하지 않는다.

**실행기 안의 변경만으로 안 되는 이유.** `runtime.execute`는 PostgreSQL만 Docker로 띄우고 fake·chat·api·worker는 각 저장소의 `.venv/bin/python`으로 macOS 호스트에서 직접 실행한다. macOS에는 cgroup이 없어 프로세스별 CPU 상한을 걸 수 없다. Docker Desktop의 Linux VM은 cgroup v2이므로 실행기 전체를 그 VM 안 컨테이너에서 돌려야 한다.

**확인한 사실.** Docker Desktop server 29.6.1(linux/arm64, cgroup v2)에서 `docker run --privileged --cgroupns=private` 컨테이너 안의 기존 프로세스를 하위 그룹으로 옮기고 루트 `cgroup.subtree_control`에 `+cpu`를 쓴 뒤, 다른 하위 그룹에 `cpu.max = "25000 100000"`을 걸었다. 그 그룹에서 3초 동안 바쁜 루프를 돌리자 CPU 사용은 0.76초였고 31주기 중 30주기가 throttle됐다. 프로세스별 cgroup으로 0.25 vCPU를 거는 방식 자체는 이 Mac에서 동작한다. 부하 실행은 하지 않았다.

| 실행기 label | `fargate-dev`(현재 dev) | `fargate-dev-lld-e`(LLD-E 2장 적용 뒤) | 근거(infra) |
|---|---:|---:|---|
| `api`, `api-http-N`, `api-control` | 0.25 | 0.5 | dev `20-platform/tier.tf` 공통 256 → api override 512 |
| `chat`, `chat-N` | 1.0 | 1.0 | `service_overrides.chat.cpu = 1024` |
| `workerN` | 0.5 | 0.5 | `modules/chat-service-assessment` `cpu` 기본 512 |
| `fake`, driver, PG | 제한 없음 | 제한 없음 | 외부 공급자·부하 발생기·RDS 대역이다. 제한하면 시험 대상이 아닌 쪽이 먼저 찬다 |

replica 하나를 Fargate 태스크 하나로 보고 replica마다 같은 상한을 건다. 메모리 상한(`memory.max`)은 이 옵션에 넣지 않는다. RSS는 기존 resource 검사가 본다.

필요한 변경은 다음과 같다.

1. **옵션과 프로필.** `run.py`와 `fleet_load.py`에 `--cpu-profile`을 더하고 기본값은 없음(현행 동작)으로 둔다. 위 표와 label→역할 매핑은 `profiles.py` 옆 새 모듈에 두고, 매핑에 없는 label이 있으면 기동 전에 실패한다.
2. **cgroup 배치.** `execute`는 PG를 띄우기 전에 `/sys/fs/cgroup`이 cgroup2이고 `cpu` 컨트롤러를 위임할 수 있는지 검사한다. 아니면(macOS 포함) 이유를 남기고 실패한다. 조용히 무제한으로 돌지 않는다. 컨테이너 루트의 기존 프로세스를 `capacity-runner`로 옮기고 `+cpu`를 켠 뒤 역할마다 `capacity-<label>` 그룹에 `cpu.max`를 쓴다. `launch()`의 `Popen` 명령은 `sh -c 'echo $$ > "$0/cgroup.procs" && exec "$@"' <그룹> <명령…>`으로 감싸 exec 전에 그룹에 들어가게 한다. `Popen` 뒤에 PID를 옮기면 그 사이에 생긴 자식이 그룹 밖에 남는다. `--check` preflight와 driver는 감싸지 않는다. `cleanup_owned` 뒤 빈 그룹은 `rmdir`한다.
3. **기록.** manifest의 `cpu_scope`를 프로필 이름, 역할별 상한, 그룹 경로로 바꾸고, 종료 시 그룹별 `cpu.stat`(`usage_usec`, `nr_throttled`, `throttled_usec`)을 남긴다.
4. **표본.** `measure.sample_resources`는 `ps -o %cpu`를 읽는다. Linux procps의 `%cpu`는 프로세스 수명 전체의 평균이라 macOS의 최근 사용률과 뜻이 다르다. CPU 제한 실행에서는 그룹별 `cpu.stat`의 `usage_usec` 차분(구간 사용률)과 `throttled_usec`를 5초 표본에 함께 기록해야 "CPU가 병목이었는가"를 판정할 수 있다.
5. **Linux 컨테이너 실행 경로(가장 큰 부분).**
   - 이미지에는 저장소 `.python-version`의 Python, uv, git, procps, docker CLI가 필요하다.
   - 호스트 `.venv`는 macOS 바이너리라 컨테이너에서 쓸 수 없다. 실행기는 `<source>/.venv/bin/...`를 `runtime.py`, `free_chat.py`, `completion_measurement_run.py` 여러 곳에서 가정하므로, 컨테이너 안에서 chat·api frozen source를 커밋 고정으로 `git clone`하고 `uv sync --frozen`으로 Linux 가상환경을 만든다. clone은 dirty 상태를 버리므로 호스트 source가 clean인지 먼저 확인하고 manifest에 clone 커밋을 기록한다.
   - 실행기는 `docker run`으로 PG를 만들고 `127.0.0.1:<port>`로 붙는다(`runtime.py` 네 곳). 컨테이너 안에서는 `docker.sock`을 마운트해 같은 daemon에 PG를 만든다. 이때 비밀번호 파일의 bind source는 daemon 쪽 경로로 해석되므로 출력 디렉터리를 호스트와 같은 절대 경로로 마운트해야 한다. 또 `127.0.0.1`에 게시한 포트는 실행기 컨테이너에서 보이지 않으므로, 실행기 컨테이너와 PG를 같은 사용자 정의 네트워크에 두고 PG 주소를 설정값으로 바꾸거나 PG를 실행기 컨테이너 안에서 직접 띄운다. `host.docker.internal` 경유는 DB 경로에 macOS 포트 포워딩이 끼어 지연이 바뀌므로 쓰지 않는다.
   - 실행기 컨테이너는 `--privileged --cgroupns=private`로 띄우고 컨테이너 전체에는 `--cpus`를 걸지 않는다. 상한은 그 안의 역할 그룹이 갖는다. 결과 디렉터리의 0700/0600 권한과 소유자가 호스트에서 읽히도록 `--user`를 맞추거나 종료 때 소유자를 되돌린다.
   - 역할마다 컨테이너를 따로 띄우고 `--cpus`를 주는 방식도 있지만, 실행기가 PID로 프로세스를 소유·표본·정리하는 구조(`processes.json`, `sample_resources`, `cleanup_owned`)와 loopback 주소 전제를 모두 바꿔야 해서 더 크다.
6. **테스트.** 단위 테스트는 프로필 해석과 모르는 label 거부, 가짜 cgroup 루트(`tmp_path`)에 쓴 `cpu.max` 값, 감싼 명령의 모양, 비Linux 거부, manifest 기록, cleanup의 `rmdir`을 본다. 통합 확인은 컨테이너 안에서 `normal-10 --cpu-profile fargate-dev`를 한 번 돌려 api 그룹의 `throttled_usec > 0`과 사용률이 상한 이하인지 본 뒤 LLD-E 4.1 순서로 넘어간다.

cgroup 상한은 Apple Silicon 코어 시간의 비율이다. dev Fargate는 ARM64(Graviton)이고 코어 하나의 성능이 달라, 같은 0.25라도 처리량이 같지 않다. 그래서 이 옵션의 결과는 "어느 역할의 CPU가 먼저 차고 어디서 차는가"를 찾는 데 쓰고, 절대 한계값은 LLD-E 4.2의 prod 시험으로 정한다.
