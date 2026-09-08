# 초기 출시 용량 검증 기준과 현황

작성일: 2026-09-09

상태: 로컬 검증 완료, **출시 자격 NOT PASS**, 원격 반영 전

이 문서는 API `aadc44e`와 Chat 제품 `a8366a4`, 검증 harness `282e6e1` 후보의 출시 판정 기준과 현재 증거를 분리해 기록한다. 구현됐다는 사실, 특정 규모에서 검증됐다는 사실, 아직 증거가 없다는 사실을 서로 바꾸어 쓰지 않는다. 세부 집계는 [고부하 결과 보고서](high-load-results-20260909.md)에 연결하며 원본 `report.json`은 수정하지 않고 정책 버전과 SHA-256 sidecar를 함께 보존한다.

## 출시 대상과 엄격한 기준

초기 제품 출시 목표는 **실제 동시 통화 1,000개**다. 현재 로컬 harness는 그중 백엔드 동시 논리 session/message 부분을 검증한다. 실제 iOS·오디오·gateway·원격 topology·provider는 출시 자격에 필요한 미검증 조건이다. 데이터 유실, 중복 정본, 재시도 attempt 불일치, 복구 실패, 예상 밖 과부하 오류는 0이어야 한다. queue, cursor gap, oldest credit, oldest due finalization, timing coverage와 정상 회수 기한도 기존 상한을 모두 만족해야 한다.

프로세스 RSS 절대 상한은 512MiB, 소유 Python fleet 상한은 4GiB다. RSS v2는 warmup 뒤 완전한 창이 4개 이상일 때 창 중앙값의 모든 쌍으로 계산한 강건한 중앙 기울기(MiB/시간), 첫·마지막 창의 순증가량, 완료 작업 1,000개당 MiB를 함께 본다. worker 분모는 특정 worker 귀속 추정이 아니라 fleet assessment `DONE` 노출량이다.

v1은 작은 단조 증가만으로 전체 시험을 막아 절대 headroom, 완료 작업량과의 관계, 독립 재현을 함께 보지 못했고, 확정된 완료 객체 보존 결함이 없는 상태에서도 필수 시험을 중단시켰다. 사용자는 이 맥락을 함께 보는 v2로 바꾸되 원래 FAIL을 보존하도록 했다. 다음 중 하나면 경고다: v1의 작은 연속 증가, 마지막 중앙값이 예산 80% 이상, 순증가가 예산 1% 이상, 또는 72시간 안에 예산 80% 도달로 투영되는 경우. 같은 제품·workload·topology의 독립 실행에서 양의 순증가가 재현되고 24시간 안에 예산 80% 도달로 투영되면 출시 blocker다. 첫 관측은 임시 위험 경고이며 나머지 필수 시험을 자동 중단하지 않는다. 완료 객체의 무제한 보존이 확인되면 수치와 관계없이 hard blocker다. 사용자 기준 변경 뒤의 추가 침습 메모리 분석은 총 20분으로 제한한다. 앞선 약 30분 계측 진단은 별도 증거로 보존하며, 그 진단에서 확정 결함을 찾지 못해 현재 추가 분석은 계획하지 않는다.

## 구현·검증·미검증 matrix

- **구현됨:** API PostgreSQL 시각 admission, Chat의 bounded run 객체 수명과 target attempt, strict end/retry/final-history/provider·assessment 증거 harness.
- **검증됨:** API 실제 PostgreSQL·migration 전체 975개, Chat Ruff·capacity 366개, 최신 단기 시험 5개와 최종 1,000 probe의 strict canonical·history·provider·assessment·cleanup 하위 증거.
- **알려진 blocker:** 최종 1,000 probe의 목표 처리량 미달, availability 오류 320건과 서버 추가 지연 p95 1,424.414ms. 이전 greeting history-loss는 API `aadc44e`에서 수정·검증됐다.
- **미검증:** 실제 동시 통화 1,000개의 iOS·오디오·gateway·실제 provider·다중 replica·원격 topology, 조건부 endurance 위험과 호환 배포.

| 영역 | 구현됨 | 검증됨 | 증거 없음 |
|---|---|---|---|
| 완료 객체 수명 | Chat `a8366a4`가 요청 소유 `RunHandle` projection과 반복 계보 구성을 사용하고 전역 완료 run 참조를 제거함 | Chat gate와 최대 100명 단기 시험, 비자격 계측 진단에서 bounded heap·cache 관찰 | 1,000 규모와 장시간 독립 재현 |
| target attempt·retry | API `aadc44e`와 Chat `a8366a4`가 exact target, canonical replay, 확인된 close 정리와 PostgreSQL 시각 admission을 구현함; harness `282e6e1`은 exact end identity와 call별 연속 opening attempt를 요구함 | API 실제 PG·migration 전체 975개, Chat Ruff·capacity 366개, 최신 단기 시험 5개와 최종 1,000 probe의 canonical·history·provider·assessment 증거 PASS | 실제 client·cross-replica retry/crash |
| recovery·overload | DB admission, 유한 claim·회수와 projector 정본 경계를 구현함 | 최신 fault·overload·reconciliation·FREE 12/100 단기 시험 PASS | 1,000 규모의 의도한 거절·회복·정합성 |
| 저장소 gate | API `aadc44e`, Chat harness `282e6e1`·제품 `a8366a4` 고정 | API 실제 PG·migration 전체 975 passed/0 skipped/131.39초; Chat Ruff와 capacity 366 passed/1.32초 | API 전체 `F` Ruff에는 기존 위반 34건이 있어 clean 증거가 아님; 원격 CI·배포 조합도 미검증 |
| 단기 합성 부하 | strict final-history, provider·assessment 증거와 감사·cleanup 구현 | 최신 FREE 12·fault·overload·reconciliation·FREE 100 다섯 실행 PASS | 실제 provider·iOS·오디오 |
| 지속 부하 | 30분·2시간 profile 구현 | normal 30분 v1 FAIL/v2 memory warning 4·blocker 0; high 30분 기능·지연·v1 RSS FAIL/v2 memory warning 7·blocker 0 | normal 2시간과 독립 RSS 재현 |
| 출시 규모 | 백엔드 1,000 profile과 RSS v2 도구를 깨끗한 harness `282e6e1`에 통합; 제품 source는 Chat `a8366a4`와 동일 | 세 probe 모두 FAIL; 세 번째는 strict canonical·history·provider·assessment·resource·cleanup 하위 검사 PASS | 목표 15TPS·오류 0·지연 상한을 만족하는 결과와 실제 동시 통화 1,000의 iOS·오디오·gateway·다중 replica·원격 topology·provider |

## 현재 진행과 보존할 실패

`normal100-30m-projections-01`은 message 2,700/2,700과 end 430/430을 마쳤지만 원래 v1 RSS 연속 증가 규칙에서 FAIL했다. v2 정책은 이 원본을 소급 변경하지 않는다. `memory-normal100-30m-01`은 bounded heap·cache를 관찰했지만 서버 추가 지연 기준을 넘은 비자격 진단이다. 두 결과를 각각 원래 정책과 용도로 보존한다.

`high100-30m-projections-01`은 actor 12,000/12,000, missed 0, message POST 11,999개 중 성공 11,997개와 inline admission `GENERATION_CAPACITY_EXCEEDED` 2건을 기록했다. 같은 opening 오류 1건이 나머지 actor를 설명하며 다른 실패는 없다. end 1,500/1,500은 HTTP 200이었다. 서버 추가 p95 368.440ms와 message p95 882.387ms로 지연도 실패했다. assessment queue p95 186ms, downstream, canonical·history·inventory, provider·admission·recovery·telemetry, 절대 RSS·DB와 cleanup은 통과했다. peak fleet RSS 828,240KiB, DB 31, credit 22다.

normal sidecar는 `memory_ok=true`, warning 4, blocker 0이며 worker0 최대 기울기 6.140625MiB/시간, 마지막 144.640625MiB, 80% headroom 43.1486시간이다. high sidecar도 `memory_ok=true`, warning 7, blocker 0이다. Chat은 6.2109375MiB/시간·157.234375MiB, worker1은 8.703125MiB/시간·147.90625MiB·30.0689시간, worker2는 9.7734375MiB/시간·148.140625MiB·26.7520시간이다. 독립 재현과 24시간 risk는 확인되지 않았다. 두 원본 FAIL은 그대로며 instrumented 진단 sidecar는 `qualification_eligible=false`라 출시 planning 증거가 아니다.

백엔드 1,000 profile은 15턴/초, 300초, 평가 worker 7개×4슬롯, generation 16슬롯, API runner 4슬롯으로 구현했다. `normal1000-v2-01`은 exit 1, fatal elapsed 450.744초로 끝났고 `report.json`이 없다. 예정 4,500, 시작 4,411, missed 89, message 4,354/성공 4,251/실패 103, opening 1,290/성공 1,233/실패 57, history 1,165/성공 971/실패 194, end 1,339/성공 1,290/실패 49다. message p95 1,921.303ms, 성공 message p95 1,892.707ms이고 correlated timing 최종 증거는 없다. cleanup end·final history 1,000/1,000과 자원 정리는 통과했다.

복원 DB의 `partial-evidence.json`은 peak fleet 1,435,552KiB, DB 65, credit 35의 절대 상한 통과와 ended·settlement 1,290, committed/raw/projected 4,251, pending credit·cursor gap 0을 보였다. active call 최대 1,000과 89개 중 28개 표본의 1,000은 constant transport 증거가 아니다.

추가 `canonical-audit.json`은 51개 pre-admission 거절을 ID 생성 없이 분류해 정본 감사를 COMPLETE/FAIL, unverifiable 0으로 끝냈다. 오류는 binding mismatch 39건, history reference gap/duplicate 40건, 미완료 end intent 49건, finalization ledger·settlement count·종료 run 상태 위반 각 10건과 global unfinished 10건이다. Chat run 1,300개와 API bound call 1,290개 사이 orphan/unbound run 10개도 확인됐다.

원인 분류상 binding mismatch 39건, history 누락 40건 중 39건과 orphan/unbound run 10개는 `/end` 503 뒤 이미 종료된 call에 message를 계속 보낸 driver 상태 전이·검증 공백에서 생겼다. 이들을 모두 서비스 데이터 손상으로 분류하지 않는다. 별도의 정상 opening-first call 1건에서 opening HTTP 200 뒤 지연된 API persistence가 greeting을 빠뜨린 것은 당시 확인된 제품 history-loss blocker였다. API `aadc44e`의 PostgreSQL 시각 admission과 ±6시간 skew·오래 열린 transaction·delayed greeting·exact replay PG 회귀 및 최신 canonical 시험으로 **수정·검증 완료**다. 현재 blocker는 1,000 probe의 처리량·availability·지연과 실제 transport 미검증이다. 성공 history body가 없어 원래 response-content audit는 재구성할 수 없다. 원래 fatal, report 부재와 audit INCOMPLETE를 추가 감사로 덮어쓰지 않는다. 일반 100명 2시간은 `NOT RUN`이다.

Chat harness `282e6e1`은 opening·ready·ending 단계를 명시하고 `/end`의 HTTP 200과 동일한 양의 정수 `call_id`가 모두 확인된 경우에만 종료한다. 실패하면 pending call을 유지하고 추가 message를 보내지 않으며, 실패한 opening을 건너뛰지 않고 같은 call의 연속 attempt 증거만 재시도한다. final history의 limit·cursor·next cursor·종료 뒤 idle 경계, DB 최신 page 순서와 모든 항목 canonical 연결을 검사한다. provider 시작·종료·gauge와 `assessment.started`도 직접 확인하고 durable `DONE`마다 유효한 queue event를 요구한다. 이 증거 강화는 harness 변경이며 제품 수정이 아니다.

API `aadc44e`는 pair lock 뒤 기존 admission `INSERT ... RETURNING`에서 PostgreSQL `clock_timestamp()`를 사용해 host 시각과 오래 열린 트랜잭션 snapshot의 영향을 피한다. 추가 roundtrip과 migration은 없다. ±6시간 skew, 다른 session의 오래 열린 트랜잭션, 지연 greeting 무손실과 exact replay 회귀를 포함해 실제 PG·migration 전체 suite 975개가 0 skip으로 통과했다. 변경 파일 `F` Ruff와 wiki·skills sync/diff는 통과했고 기존 stale-doc warning 3개가 남았다. 전체 API `F` Ruff에는 기존 34건이 있어 전체 clean으로 쓰지 않는다. 기존 probe의 source pin·원래 report 부재·실패와 새 후보 검증을 분리한다.

`normal1000-v2-02`도 **FAIL**했다. 예정 4,500/시작 4,455/missed 45, 실제 14.2766TPS였다. message는 4,283/성공 4,271/실패 12로 stream 503 3건과 generation capacity 429 9건이었다. opening은 1,368/성공 1,300/stream 503 68건, history는 1,130/성공 922/history 503 208건, end는 1,336/성공 1,300/settlement 503 36건이다. 최종 cleanup end·history 각 1,000건은 모두 HTTP 200이다. 서버 추가 p95 1,275.012ms와 message p95 1,823.274ms로 상한을 넘었고 기능·지연·전체 판정은 false다.

canonical audit는 accepted 5,571건, same-call opening retry group 68개, negative proof 12개, 미등록 job 0으로 COMPLETE/PASS다. Chat run 1,300개와 API call 1,300개가 일치해 orphan도 0이고 종료 credit·cursor gap도 0이다. strict telemetry와 절대 자원도 통과했으며 peak fleet RSS 1,435,552KiB, DB 65, credit 35, 프로세스 최대 169,488KiB다. 300초이므로 RSS soak 증거가 아니다.

두 번째 probe의 history 반환 항목 검사는 1,922페이지·33,706개 항목에서 통과했지만 당시 latest 50의 완전성과 순서를 검사하지 않아 그 실행의 public-history 전체 자격은 미검증이다. 최신 harness의 단기 다섯 실행은 보강된 final-history, provider와 assessment 직접 증거를 통과했으며, 과거 report를 소급 변경하지 않는다. lifecycle burst에서 pending intent 36→155, oldest due 20.68초, shared runner 4개가 관찰됐다. observer 128·stream 100 상한과 오류 시각은 맞물렸지만 직접 점유를 측정하지 않아 포화를 확정하지 않는다. REST admission 실패는 595건이나 HTTP pool 실패는 0, acquire p95는 0.001ms여서 pool 증설 근거가 없다. assessment oldest 1.4–1.9초도 turnover 병목 증거가 아니다. generation 16슬롯 capacity 거절과 REST lookup fanout은 남은 문제다. 이 하위 통과를 전체 probe PASS로 바꾸지 않는다.

다음 우선순위는 아직 구현되지 않은 bounded history bulk/canonical fetch, lifecycle service 격리, binding 대기 중 scarce stream permit 비점유, lane·observer 직접 계측과 replica-aware harness다. 단순 2배 복제는 DB 73→96/상한 80, permit 48→68/상한 64, 합성 TPM 135M→200M/상한 160M으로 기존 예산을 넘는다. shared DB에서 cross-replica 동일 키 retry·crash 증거와 실제 원격 config·routing 확인 없이 replica 확장을 통과 조건으로 사용하지 않는다.

최신 harness의 `free12-release-v2-01`, `faults100-release-v2-01`, `overload100-release-v2-01`, `reconciliation-release-v2-01`, `free100-release-v2-01`은 모두 PASS다. fault는 612요청·예상 밖 실패 0, overload는 600/600·예상 밖 실패 0·drain 2.269초, reconciliation은 backlog cap 64와 미접수 참조 62개 퇴역, FREE 100은 실제 cursor history 6페이지·410항목을 확인했다. 모든 실행이 exact final history, canonical·ownership 및 archive/process/container cleanup을 통과했다. 세부 수치는 결과 보고서에 둔다.

최종 `normal1000-v2-03`은 **FAIL**이다. 예정 4,500/시작 4,446/missed 54, 실제 14.28996TPS다. message 4,287/성공 4,266/실패 21, opening 1,358/성공 1,300/실패 58, history 1,138/성공 940/실패 198, end 1,343/성공 1,300/실패 43이다. 실패 320건은 모두 retryable과 `Retry-After: 1`을 보존했다. 서버 추가 p95 1,424.414ms와 message p95 1,980.957ms로 기능·지연·전체 판정이 false다.

strict canonical은 accepted 5,566건·opening retry group 58개·negative proof 21개·미등록 job 0, run/call 1,300/1,300·orphan 0으로 COMPLETE/PASS다. exact final history 1,000페이지와 inflight 940페이지, 총 34,269항목, quiescent count·owner 0과 credit·cursor 0도 통과했다. provider peak Chat 16·worker 7개 각 4, assessment `DONE` 4,266/4,266 queue-event coverage·queue p95 162ms, telemetry drop 0을 직접 확인했다. projection p95 67.008ms와 history p95 394.736ms는 통과했고 history 최대 27,433ms를 보존한다. fleet RSS 1,435,984KiB, 프로세스 최대 168,992KiB, DB 64, credit 34와 cleanup도 통과했다. 300초라 RSS soak 증거는 아니다. report SHA-256은 `74fd37aa88efc04abf09326478519493771ef0192463fead4d5ffee9dc82b9ac`다. 이 하위 통과는 처리량·availability·지연 실패를 상쇄하지 않는다.

첫 800개 provider admission의 8턴 cohort에서 output reserve를 포함한 call당 예약량은 36,595에서 39,899 token이었다. 15턴/초=900턴/분에서 최대 예약은 35.9091M token/분이며 70% 목표 이용률 필요량은 51.2987M TPM이다. 실행 전 할당은 Chat 55M TPM, assessment worker 7개×각 10M TPM, API 10M TPM으로 fleet 135M/160M TPM, RPM 90,000/100,000, provider concurrency 48/64다. profile·환경·fleet 검사가 모두 일치해야 하며 시험 도중 조정하지 않는다. 첫 100개 synthetic completion token usage 16,018은 실제 유료 사용량·quota·비용이 아니다. 8턴보다 긴 FREE 전체 prompt의 길이·내용 다양성은 별도 vendor quota calibration이 필요한 미검증 조건이다.

전체 prompt compaction은 별도 설계로 남는다. 기존 CI는 target protocol을 모르는 구 Chat을 자동 rollback으로 되살릴 수 있어 호환 배포를 보장하지 못한다. 모든 Chat replica를 target-aware inline 버전으로 먼저 전환한 뒤 API를 시작하고, 구 writer·worker가 실제 0인지 확인하는 전환 제어가 필요하다. 원격 push·CI·배포 직전에 준비된 코드, 결과, 중단·복구 절차를 제시하고 사용자 최종 확인을 한 번 받는다.
