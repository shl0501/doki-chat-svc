# 로컬 고부하 후보 검증 결과

작성일: 2026-09-09

상태: **출시 자격 NOT PASS**

현재 제품 후보: API `aadc44e`, Chat `a8366a4`

검증 harness: Chat `282e6e18070531aa85cc9221c3776fc4d7a1d496` (제품 source는 `a8366a4`와 동일)

이 문서는 로컬 합성 provider를 사용한 검증 결과를 집계한다. 현재 후보의 저장소 gate와 최신 harness의 FREE 12·fault·overload·reconciliation·FREE 100 단기 시험은 완료됐다. 이전 API 후보에서 통과한 아홉 개 시험도 역사적 근거로 보존한다. 최신 strict-evidence 1,000 probe까지 완료됐으나 처리량·availability·지연 기준에서 실패했으므로 전체 출시 자격은 **NOT PASS**다. 원래 30분 일반 soak를 포함한 모든 과거 실패도 그대로 보존한다. 100명 결과나 정본 하위 감사 통과로 1,000명을 검증했다고 표현하지 않는다.

현재 상태를 다음처럼 구분한다. 초기 제품 출시 목표는 **실제 동시 통화 1,000개**다. 현재 로컬 harness는 그중 백엔드의 동시 논리 session/message 경로만 검증한다. 실제 iOS·오디오·gateway·원격 topology·provider 검증은 출시 목표에 필요한 미검증 조건이며 제외 대상이 아니다. 필요한 다중 replica 수와 배치는 sizing 검토 중이다.

- **구현됨:** 완료된 `RunRecord`의 프로세스 전역 무제한 보존을 제거하고 요청 소유 `RunHandle` projection과 반복 방식 계보 구성을 적용했다. target attempt·recovery 경계, PostgreSQL 시각 기반 admission, 엄격한 call identity/retry 감사, RSS v2와 백엔드 1,000 profile을 로컬 source에 포함했다.
- **검증됨:** API `aadc44e`의 실제 PostgreSQL·migration 포함 전체 suite 975개, Chat harness `282e6e1`의 전체 Ruff·capacity suite 366개와 최신 단기 시험 5개다. 세 번째 1,000 probe는 strict canonical·exact final/latest-page history·provider·assessment·telemetry·resource·cleanup 하위 검사를 통과했지만, 처리량·availability·지연과 전체 판정은 실패했다. 이전 실패·부분 증거도 모두 보존한다.
- **현재 blocker:** 최신 1,000 probe의 목표 처리량 미달, availability 오류와 지연 초과. 이전 greeting history-loss 결함은 API `aadc44e`에서 수정·검증됐으며 현재 blocker로 남기지 않는다.
- **미검증:** 조건부 장시간 endurance 위험 추적, 실제 동시 통화 1,000개의 provider·iOS·오디오·gateway·다중 replica 및 원격 배포.

## 현재 후보의 저장소 gate

| 범위 | 결과 | 근거 |
|---|---:|---|
| API 현재 전체 gate | 975 passed, 0 skipped, 131.39초 | `api-capacity-release-final.log`; 실제 PostgreSQL·migration 환경 포함 |
| API 변경 파일 `F` Ruff | PASS, baseline 대비 신규 위반 0 | 전체 `F` 실행의 34건은 기존 위반이라 전체 Ruff clean으로 쓰지 않음 |
| API 이전 전체 gate | 895 passed, 61 optional PostgreSQL skipped | `api-target-attempt-full-final.log`; 이전 `67c9dc2` 근거 |
| API 이전 실제 PostgreSQL 통합·migration | 80 passed, 0 skipped | `api-target-postgres-final.log`; target attempt 경합 조합 7개 포함 |
| Chat 현재 harness Ruff·capacity suite | PASS, 366 passed, 1.32초 | `capacity-evidence-final-suite.log`; `282e6e1`, 제품 source `a8366a4`와 동일 |
| Chat 이전 Ruff | PASS | `chat-projections-serving-final.log` |
| Chat serving canary | 43 passed | `chat-projections-serving-final.log` |
| Chat 일반 gate | 2,906 passed, 412 optional PostgreSQL skipped | `chat-projections-serving-final.log` |
| Chat fresh PostgreSQL | 415 passed, 0 skipped | `chat-projections-postgres-final.log`; 임시 DB 생성, migration, content publish·verify, PG 시험, DB 제거 완료 |

선택적 PostgreSQL skip은 실제 PostgreSQL 성공 수에 합산하지 않았다. 아홉 manifest 모두 API `67c9dc2`, Chat `a8366a4`를 고정한다. `normal10-projections-01`만 실행 당시 이 보고서의 임시 저장소 경로가 untracked로 잡혀 `chat_status`가 비어 있지 않았다. production source 변경은 없었으며, 나머지 여덟 manifest의 API·Chat 상태는 모두 깨끗했다.

## 최신 strict-evidence harness의 단기 재검증

아래 다섯 실행은 API `aadc44e`, Chat harness `282e6e1`과 제품 source `a8366a4`를 사용했다. final history는 요청 limit·cursor·next cursor, 종료 뒤 idle 경계, DB 최신 page ID·순서와 모든 반환 항목의 canonical 연결을 확인한다. 진행 중·과거 page도 각 요청 limit을 유지한다. provider 시작·종료·gauge와 `assessment.started`를 직접 검사하며, durable `DONE`인 모든 run/turn은 유효한 queue event가 있어야 한다. 기존 2초 queue gate도 유지한다. 이 증거 보강은 harness 검증 강화이며 제품 수정으로 세지 않는다.

| 실행 | 결과 | 엄격한 증거 |
|---|---|---|
| `free12-release-v2-01` | **PASS**; 12턴, 종료·동일 call repeat-end·재개방 1턴 | exact final history 1페이지, 정본·소유권·cleanup PASS |
| `faults100-release-v2-01` | **PASS**; 요청 612, 의도한 실패 22, 예상 밖 0, wire attempt 125, canonical 203 | call/run 100/100, exact final history 100페이지·706항목, sequence·ownership·cleanup PASS |
| `overload100-release-v2-01` | 과부하 계약 **PASS**; 600/600, missed 0, 전체 message 645·성공 391·의도한 거절 254·예상 밖 0, recovery 45, end 100/100 | canonical accepted 491·negative proof 254, final+inflight history 각 100페이지, assessment 391/391·queue p95 487ms, drain 2.269초, provider peak Chat 8·worker 각 4, fleet RSS 798,416KiB·DB 26·credit 24; 서버 추가 p95 415.277ms와 latency false는 그대로 보존 |
| `reconciliation-release-v2-01` | **PASS**; wire attempt 67, 의도한 실패 65, 예상 밖 0, backlog cap 64, 미접수 참조 62개 퇴역 | canonical accepted 3, run/call 1/1, final+inflight history 15항목, exact attempt·ownership·cleanup PASS. generation GET 집계에는 직접 진단 GET 2개가 포함돼 endpoint 요청 수로 재해석하지 않음 |
| `free100-release-v2-01` | **PASS**; 100턴, 종료·repeat-end·재진입 1턴, 오류 0 | history 6페이지·410항목 중 inflight 3페이지와 exact final cursor 3페이지, canonical·wire·cleanup PASS |

각 실행은 archive, 소유 process와 container cleanup을 통과했다. 이 단기 통과를 아래 1,000 probe의 실패와 상쇄하지 않는다.

## 이전 API `67c9dc2`와 현재 Chat 제품의 완료된 단기 부하 결과

| 시험 | 결과 | 지연·자원·정합성 | 근거 |
|---|---|---|---|
| `faults100-projections-01` | **PASS**; 요청 612개, 의도한 실패 22개, 예상 밖 실패 0개, wire message attempt 125개, 정본 성공 203개 | 1.5턴/초, scheduler lag 최대 1.237ms; 429, provider 시작 뒤 소켓 단절, 20% accepted 단절·동일 ID 재시도, 지연 SSE 소비; canonical·history·inventory·sequence 감사와 cleanup PASS | `faults100-projections-01/results/faults-100/report.json`, `cleanup.json` |
| `normal10-projections-01` | **PASS**; 12/12 발행, missed·예상 밖 실패 0, 종료 10/10 HTTP 200 | 서버 추가 p95 240.539ms; 전체 message p95 750.293ms; projection 39.615ms; history 32.764ms; 평가 queue 270ms; fleet RSS 487,936KiB; DB 12; credit 1; 감사·cleanup PASS | `normal10-projections-01/results/normal-10/report.json`, `cleanup.json` |
| `normal30-projections-01` | **PASS**; 36/36 발행, missed·예상 밖 실패 0, 종료 30/30 HTTP 200 | 서버 추가 p95 213.883ms; 전체 message p95 722.398ms; projection 34.457ms; history 33.354ms; 평가 queue 266ms; fleet RSS 493,744KiB; DB 14; credit 1; 감사·cleanup PASS | `normal30-projections-01/results/normal-30/report.json`, `cleanup.json` |
| `normal100-projections-01` | **PASS**; 180/180 발행, missed·예상 밖 실패 0, 종료 100/100 HTTP 200 | 서버 추가 p95 172.359ms; 전체 message p95 680.084ms; projection 34.517ms; history 30.531ms; 평가 queue 277ms; fleet RSS 495,040KiB; DB 14; credit 3; 감사·cleanup PASS | `normal100-projections-01/results/normal-100/report.json`, `cleanup.json` |
| `high100-projections-01` | **PASS**; 800/800 발행, missed·예상 밖 실패 0, 종료 100/100 HTTP 200 | 서버 추가 p95 166.516ms; 전체 message p95 675.713ms; projection 35.001ms; history 27.942ms; 평가 queue 161ms; fleet RSS 801,152KiB; DB 24; credit 12; 감사·cleanup PASS | `high100-projections-01/results/high-100/report.json`, `cleanup.json` |
| `overload100-projections-01` | 과부하 계약 **PASS**; 600/600 발행, 예상 거절 258, 예상 밖 실패 0, 복구 구간 전체 요청 100개 중 message 45/45 성공, drain 2.435초 | 서버 추가 p95 654.100ms; 전체 message p95 1,107.880ms; `latency_passed=false`; projection 67.648ms; history 123.358ms; 평가 queue 489ms; fleet RSS 800,400KiB; DB 34; credit 24; 감사·cleanup PASS | `overload100-projections-01/results/overload-100/report.json`, `cleanup.json` |
| `reconciliation-projections-01` | **PASS**; configured/observed cap 64/64, wire message attempt 67개, 예상된 실패 65개, 예상 밖 실패 0, 누락 참조 62개 퇴역 | provider 실행 중 포화와 cap 뒤 Chat POST 증가 0; 회수 0.167초; canonical·history·inventory·attempt 감사와 cleanup PASS | `reconciliation-projections-01/results/reconciliation-backlog/report.json`, `cleanup.json` |
| `free12-projections-01` | **PASS**; 첫 통화 12턴, 종료·재진입, 오류 0 | call/run 2개, 평가 job·정산·credit 0; history·wire 감사와 cleanup PASS | `free12-projections-01/results/free-chat-12/report.json`, `cleanup.json` |
| `free100-projections-01` | **PASS**; 첫 통화 100개 message, 종료, 재진입 1개 message와 두 번째 종료. 총 message 101개와 end 2개, 오류 0 | canonical expected/accepted 103/103, 미등록 message job 0, call/run 2개, 평가 job·정산·credit 0, history·wire 감사와 cleanup PASS | `free100-projections-01/results/free-chat-long/report.json`, `cleanup.json` |

이 시험의 SDK JSON은 첫 통화에서 75,949바이트에서 193,462바이트로, 입력 텍스트는 42,971바이트에서 148,307바이트로 증가했다. 재진입 요청은 SDK JSON 195,245바이트, 입력 텍스트 156,874바이트였다. `wire bytes / 4` 합계 3,416,411은 합성 추정치이며 tokenizer 결과나 실제 청구 token이 아니다.

Chat `a8366a4`는 요청이 소유하는 `RunHandle` projection과 반복 방식의 기존 계보 구성을 사용하며, 완료된 run을 프로세스 전역 map에 계속 보존하지 않는다. 이 수정은 DB schema와 전체 prompt 내용을 바꾸지 않는다. 위 입력 증가가 보여 주는 전체 context compaction은 별도 설계·검증으로 미룬 상태다.

## `normal100-30m-projections-01`: FAIL

이 시험은 100명 중 활성 30명이 30분 동안 1.5턴/초를 보낸 원래 soak다. message 2,700/2,700 발행, 오류 0, missed 0이었고 end 430/430도 HTTP 200이었다. 서버 추가 지연 p95 175.740ms, 전체 message p95 686.757ms, projection p95 34.022ms, history p95 28.834ms, 평가 queue p95 277ms로 각 지연 기준을 통과했다.

provider·admission 상한, provider event coverage, API provider·fake provider·inline owner 회수, canonical·history 감사, background error 0, telemetry 무손실 기록, 절대 자원 상한과 cleanup도 각각 통과했다. 절대 peak는 fake 68,960KiB, Chat 154,592KiB, API 137,856KiB, worker0 148,112KiB, Python fleet 509,520KiB, 두 DB 연결 14개, credit 3개였다. 자원 표본은 359개이고 최대 표본 간격은 5.12874412490055초였다. warmup 300초 뒤 300초짜리 완전한 창 5개를 비교한 결과, 아래 세 RSS 계열이 세 차례 이상 연속 증가해 `sustained_trends.ok=false`가 됐다. `functional_passed`는 이 엄격한 추세 gate를 포함하므로 전체 값도 `false`이며, 하위 검사 통과를 전체 functional PASS로 표현하지 않는다.

| 창 | 시작(초) | 표본 | fake RSS/CPU | Chat RSS/CPU | API RSS/CPU | worker0 RSS/CPU | credit | cursor gap | oldest credit(초) | oldest due finalization(초) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 306.5842210840201 | 59 | 68,704KiB / 0.6% | 153,008KiB / 9.8% | 137,520KiB / 9.9% | 145,968KiB / 6.1% | 3 | 2 | 1.824310 | 0.689735 |
| 1 | 606.5842210840201 | 59 | 68,880KiB / 0.6% | 153,312KiB / 8.9% | 137,536KiB / 9.3% | 147,008KiB / 4.4% | 3 | 2 | 1.843253 | 0.783538 |
| 2 | 906.5842210840201 | 59 | 68,928KiB / 0.6% | 153,568KiB / 9.5% | 137,696KiB / 9.4% | 147,264KiB / 5.1% | 3 | 2 | 1.797041 | 0.678798 |
| 3 | 1,206.58422108402 | 60 | 68,944KiB / 0.6% | 153,680KiB / 9.850000000000001% | 137,696KiB / 9.45% | 148,032KiB / 4.6% | 3 | 2 | 1.834986 | 0.655287 |
| 4 | 1,506.58422108402 | 59 | 68,944KiB / 0.6% | 153,968KiB / 9.5% | 137,824KiB / 9.1% | 148,112KiB / 5.8% | 3 | 2 | 1.847803 | 0.792599 |

보고서가 판정한 연속 증가 묶음은 다음과 같다.

- `fake.rss_kib`, 창 0부터: 68,704 → 68,880 → 68,928 → 68,944
- `chat.rss_kib`, 창 0부터: 153,008 → 153,312 → 153,568 → 153,680
- `chat.rss_kib`, 창 1부터: 153,312 → 153,568 → 153,680 → 153,968
- `worker0.rss_kib`, 창 0부터: 145,968 → 147,008 → 147,264 → 148,032
- `worker0.rss_kib`, 창 1부터: 147,008 → 147,264 → 148,032 → 148,112

당시 정책은 “세 번 연속 증가하면 조사 필요”였으며 절대 RSS가 512MiB를 넘었는지는 별개였다. 따라서 이 결과는 완주한 원래 soak의 v1 FAIL로 보존한다. 뒤의 진단과 판정 정책 개정은 이 결과를 소급해 PASS로 바꾸지 않는다. 근거는 `normal100-30m-projections-01/results/normal-100-30m/report.json`, `manifest.json`, `cleanup.json`이다.

별도 `normal100-30m-projections-01/rss-v2-assessment.json`은 원본 report SHA-256 `0f6d2adde978751985b2db90b4c0625cc604e59ff0eb92f3d132fbbb500f7c6a`를 고정하고 `original_report_rewritten=false`를 기록한다. v2 메모리 판정은 `memory_ok=true`, 경고 4개, release blocker 0개다. 가장 큰 프로세스 기울기는 worker0의 6.140625MiB/시간이며 마지막 중앙값 144.640625MiB, 80% 예산까지의 선형 headroom 43.1486시간이다. 독립 재현이 확인되지 않아 24시간 material risk나 hard block으로 승격하지 않는다. 원래 `report.json`의 `passed=false`, `functional_passed=false`는 그대로다.

## `memory-normal100-30m-01`: 비자격 계측 진단

같은 API `67c9dc2`와 Chat `a8366a4`에서 실행한 계측 진단은 2,700/2,700 message, missed·오류 0, end 430/430을 기록했다. 기능 검사, 절대 자원 상한, 기존 추세 reducer, canonical 감사, telemetry 무결성과 cleanup은 통과했다. 그러나 계측이 추가된 이 실행의 서버 추가 지연 p95는 268.441ms로 250ms 기준을 넘었다. `qualification_eligible=false`가 지배하므로 자격 시험이 아니며, 원래 30분 FAIL의 대체나 재시험 PASS로 사용하지 않는다.

진단의 post-warmup traced-current-heap 중앙값은 다음과 같다. 각 창에는 60초 간격의 probe 표본 5개가 있으며 observer 자체 할당도 포함한다.

| 역할 | 5–10분 | 10–15분 | 15–20분 | 20–25분 | 25–30분 |
|---|---:|---:|---:|---:|---:|
| API | 87.740MiB | 87.843MiB | 87.925MiB | 87.361MiB | 87.752MiB |
| Chat | 93.742MiB | 92.189MiB | 93.849MiB | 93.318MiB | 94.125MiB |
| fake | 34.933MiB | 34.541MiB | 34.544MiB | 34.581MiB | 34.492MiB |
| worker | 95.527MiB | 95.553MiB | 95.353MiB | 94.991MiB | 95.347MiB |

어느 역할도 traced heap의 지속 단조 증가를 보이지 않았다. Chat은 shared pipeline 1개, inline pipeline 1개와 compiled query 66개를, worker는 pipeline 1개와 compiled query 39개를 유지했다. 관련 LRU 용량은 64, compiled-query 용량은 500이다. 표본에서 Chat live owner·DB future·provider reservation은 0–1, worker claim·reservation은 1–4 범위였고 drain 뒤에는 모두 0이었다. GC 네 번은 수집 객체 0개였고 traced-current bytes는 API 261,378, Chat 255,010, fake 257,406, worker 247,097바이트 감소했다.

이 결과는 완료 작업 수에 따라 Python 객체 그래프가 무한히 누적된다는 가설을 지지하지 않으며, bounded heap·cache와 완전한 drainage를 관찰했다. 동시에 tracemalloc과 snapshot 생성이 할당 압력·지연·allocator residency를 바꾸며 native 누수를 모두 관찰하지 못하므로 원래 RSS 증가 원인을 설명하거나 모든 누수를 배제하지도 않는다. 분석 결론은 “확정된 결함 없음, 제한된 검증 계속”이다. 상세 근거는 `memory-normal100-30m-01/memory-diagnostic-analysis.md`와 그 문서가 가리키는 report·drain·native 자료다.

이 진단의 `rss-v2-assessment.json`은 `instrumented=true`, `qualification_eligible=false`다. 계측으로 교란된 RSS 투영과 경고는 출시 planning이나 독립 재현 근거로 사용하지 않는다. 원본 진단 report도 다시 쓰지 않았다.

## `high100-30m-projections-01`: FAIL

100명 모두가 발화한 30분 high 시험은 예정 actor start 12,000/12,000과 missed 0을 기록했다. message POST는 11,999개였고 11,997개가 성공했으며 2개는 inline admission의 retryable `GENERATION_CAPACITY_EXCEEDED` 429였다. 별도의 opening 1개도 같은 오류로 실패해 예정 actor 하나에 message POST가 없는 차이를 설명한다. 세 응답은 모두 `retryable=true`, `Retry-After: 1`이며 다른 요청 실패는 없었다. end 1,500/1,500은 모두 HTTP 200이었다.

`functional_passed=false`이고 지연도 실패했다. 상관 서버 추가 지연 p95는 368.440ms로 250ms 상한을 넘었고 전체 message p95는 882.387ms였다. 평가 queue p95 186ms와 downstream projection·history 지연은 통과했다. canonical·history·inventory 감사, provider·admission·recovery·telemetry, 절대 RSS·DB·credit 상한과 cleanup도 통과했다. peak는 소유 Python fleet RSS 828,240KiB, 두 DB 연결 31개, credit 22개였다. 이 하위 통과를 전체 functional 또는 latency PASS로 표현하지 않는다.

v1 추세 판정에는 post-warmup 완전한 창 5개가 모두 있었고 RSS만 실패했다. queue·age·timing coverage 추세는 엄격한 기준을 통과했다. v2 RSS 계산과 sidecar는 별도 결과이며 원본 보고서를 바꾸지 않는다. 근거는 `high100-30m-projections-01/results/high-100-30m/report.json`과 `cleanup.json`이다.

`high100-30m-projections-01/rss-v2-assessment.json`은 원본 report SHA-256 `689dea1e91bb2ad7bee707c32b3f72a435404acbd6ce455981b2d714ea52e207`를 고정하고 `original_report_rewritten=false`를 기록한다. v2 메모리 판정은 `memory_ok=true`, 경고 7개, release blocker 0개다. Chat은 6.2109375MiB/시간, 마지막 157.234375MiB, 80% headroom 40.6325시간이다. worker1은 8.703125MiB/시간, 147.90625MiB, 30.0689시간이고 worker2는 9.7734375MiB/시간, 148.140625MiB, 26.7520시간이다. 양의 증가가 같은 제품·workload·topology에서 독립 재현됐다는 증거가 없고 24시간 risk도 확인되지 않아 메모리 hard block은 아니다. 이 메모리 결과는 기능 오류 3건과 지연 FAIL을 바꾸지 않는다.

## RSS 판정 정책 v2와 변경 이유

원래 v1 규칙은 작은 크기라도 세 번 연속 증가하면 전체 시험을 막았다. 이 규칙은 절대 headroom, 완료 작업량과의 관계, 독립 재현 여부를 함께 보지 않았고, 확정된 완료 객체 보존 결함이 없는 상태에서도 필수 시험 전체를 중단시켰다. 비자격 진단에서 bounded heap·cache와 증가·감소가 함께 관찰됐고 시간 제한 안에 새 결함을 확인하지 못했기 때문에, 사용자는 이 맥락을 함께 판정하는 **v2**로 개정했다. 이 변경은 원래 보고서를 다시 계산하거나 수정하는 면제가 아니다. 원본 `normal100-30m-projections-01/results/normal-100-30m/report.json`은 그대로 두며 SHA-256은 `0f6d2adde978751985b2db90b4c0625cc604e59ff0eb92f3d132fbbb500f7c6a`이다. 최종 증거 묶음에는 이 값을 담은 sidecar를 함께 보존한다.

- 절대 상한은 소유 Python 프로세스당 512MiB, 소유 Python fleet 전체 4GiB로 유지한다.
- warmup 뒤 완전한 창이 4개 이상일 때만 추세를 판정한다. 창 중앙값의 모든 쌍에서 계산한 강건한 중앙 기울기(MiB/시간), 처음과 마지막 창 사이의 순증가량, 완료 작업 1,000개당 MiB 관계를 함께 기록한다.
- worker RSS의 완료 작업 분모는 특정 worker가 처리했다고 추정한 수가 아니라 전체 assessment `DONE` 노출량이다.
- 다음 중 하나면 **경고**다: v1의 작은 연속 증가, 마지막 창 중앙값이 절대 예산의 80% 이상, 순증가가 예산의 1% 이상, 또는 관측 기울기를 선형 투영했을 때 72시간 안에 예산의 80%에 도달하는 경우.
- 동일한 제품 버전·workload·topology의 독립 실행에서 양의 순증가가 재현되고, 그 증가를 투영했을 때 24시간 안에 예산의 80%에 도달하면 **출시 blocker**다. 첫 관측은 임시 위험 경고이며 모든 필수 시험을 중단시키지 않는다.
- 완료 객체가 작업 수에 따라 실제로 무제한 보존되는 결함이 확인되면 기울기 크기와 관계없이 **hard blocker**다.

작은 단조 RSS 증가 하나만으로 모든 후속 검증을 자동 중단하지 않는다. 데이터 유실·중복·재시도 불일치·복구 실패·과부하 계약 실패는 계속 엄격한 blocker다. queue, cursor gap, oldest credit, oldest due finalization과 timing coverage도 기존 상한을 그대로 적용하며 RSS 경고로 완화하지 않는다. 사용자 기준 변경 이후의 **추가** 침습 메모리 분석은 전체 20분으로 제한한다. 앞서 완료한 약 30분 계측 진단은 그대로 보존하며 이 추가 한도에 포함됐다고 표현하지 않는다. 그 진단에서 확정 결함을 찾지 못했으므로 현재 추가 분석은 계획하지 않고 필수 시험을 계속한다.

## 출시 판정 기준과 증거 matrix

| 영역 | 구현 상태 | 현재 검증 | 출시 판정 |
|---|---|---|---|
| 완료 객체 수명 | 전역 `RunRecord` 보존 제거, 요청 소유 projection 적용 | 저장소·PG gate와 현재 후보의 단기 시험 통과; 계측 진단에서 heap·cache bounded 관찰 | 완료 객체의 무제한 보존이 다시 확인되면 즉시 hard blocker |
| 데이터 유실·중복·retry 일관성 | target attempt와 canonical recovery 경계 구현 | 최대 100명의 fault·reconciliation 단기 시험 통과 | 1,000 동시 논리 call에서도 유실 0, 중복 정본 0, retry 일관성 위반 0이어야 함 |
| recovery·overload | admission cap, 퇴역·재조정 및 회수 구현 | 100명 overload·reconciliation 단기 시험 통과 | 1,000 규모의 의도한 거절만 허용하고 예상 밖 실패, stuck credit, cursor·queue·oldest 위반은 blocker |
| RSS 절대값·추세 | 프로세스 512MiB, fleet 4GiB 계측 | 원래 normal 30분은 v1 FAIL; 비자격 진단은 확정 leak을 찾지 못함 | v2 경고 조건은 위험으로 기록한다. 같은 버전·workload·topology에서 24시간 내 80% 도달 양의 순증가가 독립 재현되면 blocker |
| 높은 활동량 지속 시험 | 실행 harness와 cleanup 검사 준비 | `high100-30m-projections-01` 완료: 기능·지연·v1 RSS 추세 FAIL, 나머지 정합성·자원·cleanup 하위 검사 PASS | 실패 3건과 원본 보고서를 보존하고 v2 RSS sidecar를 별도로 계산 |
| 출시 규모 | 로컬 harness는 백엔드 논리 session/message를 생성 | 세 번의 1,000 probe 모두 FAIL. 세 번째는 strict canonical·final-history·provider·assessment 증거 PASS지만 목표 처리량·요청 오류·지연이 실패 | 실제 동시 통화 1,000개의 통합 증거 없이는 출시 자격을 주장하지 않음 |
| 실제 클라이언트·provider·배포 | 후보 코드는 준비됨 | 미검증 | 실제 provider, iOS, 오디오, gateway와 호환 원격 배포·rollback 증거가 출시 자격에 필요 |

`구현됨`은 코드가 존재한다는 뜻이고, `검증됨`은 표에 적힌 규모와 topology에서 해당 증거가 있다는 뜻이다. `미검증`은 면제나 암묵적 통과가 아니다. 한 profile의 성공으로 다른 profile의 실패를 상쇄하지 않으며, v1 보고서와 v2 판정 결과를 각각 원래 정책 버전과 함께 보존한다.

## 현재 후보에서 남은 검증

| 시험 | 상태 |
|---|---|
| `normal100-30m-projections-01` | 원래 v1 **FAIL**로 보존; 비자격 진단이 소급 변경하지 않음 |
| `memory-normal100-30m-01` | 진단 완료; bounded heap·cache와 drainage 관찰, 확정 누수 없음, 지연 FAIL, 자격 근거 아님 |
| `high100-30m-projections-01` | 완료, **FAIL**. actor start 12,000/12,000, missed 0; message POST 11,999개 중 성공 11,997개와 `GENERATION_CAPACITY_EXCEEDED` 2개; 같은 opening 오류 1개; end 1,500/1,500 HTTP 200; functional·latency·v1 RSS 추세 FAIL, cleanup PASS |
| `normal-100-2h` | NOT RUN; 통과로 간주하지 않는다. 1,000 백엔드 probe를 우선할 수 있으며 v2에서 material memory risk가 남으면 조건부 후속 endurance 검증으로 실행한다 |
| `normal1000-v2-01` 백엔드 동시 논리 session/message 1,000개 probe | 원래 실행 **FAIL / report 없음 / audit INCOMPLETE**. 복원본 추가 정본 감사는 **COMPLETE / FAIL**, unverifiable 0이다. driver가 만든 무효 call-only 흐름과 제품의 유효 opening-first history 유실 1건을 구분했다. 응답 본문 감사만 재구성 불가. cleanup PASS |

현재 후보의 단기 시험은 모두 통과했고, 원래 30분 일반 FAIL과 비자격 메모리 진단도 보존했다. high 30분은 inline admission의 retryable `GENERATION_CAPACITY_EXCEEDED` message 2건과 opening 1건, 서버 추가 지연과 v1 RSS 추세 때문에 FAIL했다. 세 용량 응답은 provider quota 오류가 아니다. 관측상 opening·session turnover backlog가 runner 2슬롯에서 25개에서 69개로 늘어난 뒤 message 입력이 목표 6.667건/초보다 높은 9–11건/초로 몰렸고, 같은 구간에 provider나 DB 지연 급증은 없었다. 이는 용량 거절 가설을 지지하지만 session별 인과를 끝까지 증명한 분석은 아니다. 최신 필수 단기 시험과 strict-evidence 1,000 probe는 완료했다. normal 2시간과 같은 제품·workload·topology의 독립 soak는 아직 검증되지 않았으며, v2에서 material memory risk가 확인될 때 조건부 후속 위험 추적으로 수행한다. 이를 PASS로 면제한 것으로 해석하지 않는다.

### 백엔드 1,000 probe의 사전 token 예산

첫 800개 provider admission의 8턴 cohort 전체를 측정한 결과, output reserve를 포함한 call당 최대 예약량은 36,595에서 39,899 token이었다. 첫 100개 synthetic completion token usage 합계 16,018은 합성 계측값이며 실제 유료 provider 사용량이나 비용이 아니다. 최대 예약량 39,899와 15턴/초, 즉 900턴/분을 곱하면 35.9091M token/분이고, 목표 이용률 70%를 적용한 필요량은 51.2987M TPM이다.

probe 초안은 Chat 55M TPM, assessment worker 7개에 각 10M TPM, API에 10M TPM을 할당해 Python fleet 합계 135M TPM을 사용한다. 합성 fleet 상한 160M TPM 이내다. RPM은 100,000 중 90,000, provider concurrency는 64 중 48을 할당한다. 기존 profile의 Chat 10M TPM을 그대로 재사용하지 않는다. profile, 실행 환경과 fleet 검증값이 모두 이 숫자와 일치해야 하며 시험 중 결과에 맞춰 조정하지 않는다.

이 계산은 로컬 합성 budget의 사전 sizing 근거다. 실제 vendor quota·rate limit·비용을 확인하지 않았다. 8턴 cohort보다 긴 FREE 통화의 전체 prompt 길이와 내용 다양성은 예약량을 더 늘릴 수 있으므로 별도 quota calibration이 필요하며 현재 미검증이다.

첫 1,000 probe에서 예상 밖 오류가 관찰됐으므로 typed 503 계약만 고치더라도 그 실행의 실제 용량 실패나 출시 blocker가 사라지지 않는다. 최종 Chat harness `282e6e1`은 opening·ready·ending 단계를 명시하고, `/end`가 HTTP 200이며 같은 양의 정수 `call_id`를 반환한 경우에만 종료를 확정한다. 실패하면 pending call을 유지하고 추가 message를 보내지 않으며, 실패한 opening을 건너뛰지 않고 같은 call의 연속 attempt 증거만 재시도한다. canonical·history 감사도 계속 엄격하다.

API `aadc44e`는 pair lock 뒤 기존 admission `INSERT ... RETURNING`에서 host clock 대신 PostgreSQL `clock_timestamp()`를 사용한다. 별도 roundtrip이나 migration은 추가하지 않는다. ±6시간 host 시각 차이, 다른 session의 오래 열린 트랜잭션, 지연 greeting 무손실과 exact replay 회귀를 포함한다. 이 경로의 핵심 회귀는 RED 1→GREEN 1이었고 SQLite 58개도 통과했다. 실제 PostgreSQL·migration 환경 전체 suite는 975 passed / 0 skipped / 131.39초다. 변경 파일 `F` Ruff와 wiki·skills sync/diff는 통과했고 기존 stale-doc warning 3개가 남았다. 전체 API `F` Ruff의 34건도 기존 위반이므로 전체 Ruff clean으로 주장하지 않는다.

`normal1000-v2-02`는 같은 normal-1000-probe 설정으로 완주했지만 **FAIL**했다. 아래 결과를 이전 `normal1000-v2-01`의 source pin, 원래 report 부재와 실패를 덮어쓰지 않는 별도 증거로 보존한다.

## `normal1000-v2-01`: 원래 실행 FAIL, 복원본 정본 감사 COMPLETE/FAIL

300초 부하는 끝났지만 원래 strict audit가 ID 없는 pre-admission opening 거절 51개를 처리하지 못해 `AuditError: expected_requires_member_and_client_or_api_turn_id`로 종료했다. exit code는 1, fatal elapsed는 450.744초이고 `report.json`은 생성되지 않았다. 원래 fatal과 audit INCOMPLETE 상태는 그대로다. 뒤의 복원본 감사가 원래 보고서를 생성한 것으로 취급하지 않으며, 상관 timing PASS도 주장할 수 없다.

예정 actor 4,500개 중 4,411개를 시작했고 89개를 놓쳤다. message는 4,354개 중 4,251개 성공, 103개 실패였다. opening은 1,290개 중 1,233개 성공, 57개 실패, history는 1,165개 중 971개 성공, 194개 실패, end는 1,339개 중 1,290개 성공, 49개 실패였다. cleanup의 end와 final history는 각각 1,000/1,000을 마쳤다. 전체 message p95는 1,921.303ms, 성공 message p95는 1,892.707ms로 지연 기준을 넘었고 correlated server-added timing의 최종 증거는 없다.

요청에서 집계된 오류 분류는 history 194, settlement 49, stream 44, stream capacity 18, finalization 409 43, generation capacity 35, timeout 20이다. 이 분류 수를 서로 더해 고유 실패 요청 수로 사용하지 않는다. typed 503과 retry metadata를 고쳐도 예정 시작 누락, 오류와 지연 실패가 남으므로 이 실행은 출시 blocker다.

원래 실행은 owned process 종료, archive와 container 제거까지 cleanup PASS다. private owned 경로에 보존한 SQL dump를 business process가 없는 격리 PostgreSQL에 복원해 읽은 `normal1000-v2-01-postrun-audit/partial-evidence.json`은 원본 hash와 fatal partial 상태를 보존한다. RSS v2는 soak 추세가 아니라 절대 상한만 PASS했고 peak fleet RSS 1,435,552KiB, DB 연결 65개, credit 35개, Chat 169,552KiB, API 157,216KiB였다. active call 표본 최대는 1,000이고 89개 표본 중 28개가 1,000이었으나, 1,000 transport가 계속 유지됐다는 증거는 아니다.

복원 snapshot의 `partial-evidence.json` 집계는 ended 1,290, generation committed/raw/projected 4,251, settlement 1,290, pending credit 0, cursor gap 0이다. 이 부분 증거는 그대로 보존한다. 같은 archive를 안전하게 다시 읽은 `normal1000-v2-01-postrun-audit/canonical-audit.json`은 ID를 만들지 않고 51개 pre-admission 거절을 모두 분류했으며, 정본 감사 자체는 **COMPLETE / FAIL**, unverifiable 0이다.

확정된 오류는 `API_CALL_BINDING_MISMATCH` 39건, `API_HISTORY_REFERENCE_GAP_OR_DUPLICATE` 40건, `CALL_END_INTENT_NOT_COMPLETE` 49건, `FINALIZATION_LEDGER_NOT_SUCCEEDED` 10건, `SETTLEMENT_COUNT_NOT_ONE_IN_BOTH_DATABASES` 10건, `ENDED_CALL_CHAT_RUN_NOT_COMPLETED` 10건, `FINALIZATION_UNFINISHED` 10건으로 합계 168건이다. inventory에는 Chat run 1,300개와 API bound call 1,290개가 있어 orphan/unbound Chat run 10개도 확인됐다. 이 실패 수치는 그대로 보존하지만 전부를 서비스 데이터 손상으로 분류하지 않는다.

사후 원인 분류에서 binding mismatch 39건은 이전 `/end`가 503을 반환한 뒤 실제 기존 call은 이미 종료됐는데, buggy driver가 같은 actor에서 독립 conversation message를 계속 보낸 무효 call-only 시나리오였다. 그 message들이 만든 새 run 39개는 뒤에 새 call과 정상 연결됐다. orphan/unbound run 10개도 generation capacity 429 뒤 같은 stale-call driver 경로가 만든 `ACTIVE`, turn 0, job 0 상태이며 API 쪽은 pending attempt 0과 `job_id=NULL`이었다. opening reference 누락 40건 중 39건은 이 standalone-first run에 대해 의도한 truly-late opening 억제 결과다. 이 39건 계열과 orphan 10건은 driver 상태 전이와 검증 공백을 드러낸 자격 실패이지, 그 자체를 제품 데이터 손상으로 세지 않는다.

별도의 유효한 opening-first call 1건은 opening HTTP 200 뒤 message까지 처리됐지만, 지연된 finite API persistence가 앞선 greeting을 빠뜨렸다. 이는 당시 확인된 제품 history-loss blocker였다. API `aadc44e`가 admission을 PostgreSQL `clock_timestamp()` 기준으로 바꿨고 ±6시간 skew·오래 열린 transaction·delayed greeting·exact replay PostgreSQL 회귀와 최신 canonical 시험이 통과했으므로 현재 후보에서는 **수정·검증 완료**다. 원래 168개 감사 오류는 역사적 실패로 보존하고, 현재 blocker는 1,000 probe의 처리량·availability·지연과 실제 transport 미검증이다.

fatal 전에 성공 history response body를 보존하지 않아 원래 응답의 content audit는 여전히 재구성할 수 없다. 따라서 추가 정본 감사의 완료를 원래 전체 report나 응답 내용 감사 PASS로 확대하지 않는다. cap-only API gate 902 passed / 68 skipped / 105.02초는 중간 이력으로 보존하고, 최종 API `aadc44e`의 실제 PostgreSQL·migration 전체 suite 975 passed / 0 skipped / 131.39초와 구분한다.

## `normal1000-v2-02`: 기능·지연 FAIL, 정본 하위 감사 PASS

API `aadc44e`와 Chat harness `d0c394c`에서 같은 15턴/초·300초 profile을 실행했다. 예정 4,500개 중 4,455개를 시작해 45개를 놓쳤고 실제 처리율은 14.2766턴/초였다. message는 4,283개 중 4,271개 성공, 12개 실패로, 실패는 stream 503 3건과 generation capacity 429 9건이다. opening은 1,368개 중 1,300개 성공·stream 503 68건, history는 1,130개 중 922개 성공·history 503 208건, end는 1,336개 중 1,300개 성공·settlement 503 36건이다. 최종 cleanup의 1,000개 end와 1,000개 history는 모두 HTTP 200이었다.

서버 추가 지연 p95는 1,275.012ms로 250ms 상한을 넘었고 message p95는 1,823.274ms였다. `functional_passed`, `latency_passed`, 전체 `passed`는 모두 false다. call lifecycle cohort burst 동안 pending intent는 36개에서 155개로 늘었고 oldest due는 20.68초, shared runner는 4개였다. observer 상한 128과 stream 상한 100에 맞물린 오류 시각은 관찰됐지만 실제 permit 점유를 직접 측정하지 않았으므로 observer/stream 포화를 확정하지 않는다.

복원 snapshot에는 REST admission 실패 595건이 있었지만 HTTP pool 실패는 0이고 acquire p95는 0.001ms였다. pool 증설이 필요하다는 근거가 없다. assessment oldest는 약 1.4–1.9초여서 turnover 병목으로 보이지 않는다. generation 16슬롯의 실제 capacity 거절과 REST lookup fanout은 남은 용량 문제다.

정본 감사 자체는 COMPLETE/PASS다. 정확히 5,571개 accepted 항목은 opening 1,300개와 message 4,271개로 구성되고, 미등록 job은 0개다. 같은 call에 속한 strict opening retry group 68개와 negative proof 12개도 통과했다. inventory는 Chat run 1,300개와 API call 1,300개가 일치해 orphan이 0개였고, 종료 시 credit과 cursor gap도 0이었다. 이 하위 통과가 목표 처리량·요청 성공·지연 실패를 상쇄하지 않는다.

반환된 각 항목에 대한 history 감사는 1,922페이지와 33,706개 항목에서 통과했다. 그러나 당시 harness는 public history의 최종 latest 50 완전성과 순서를 별도로 단언하지 않아 이 실행의 전체 public-history 자격은 **검증되지 않았다**. 성공한 반환값 내부 일관성과 전체 공개 이력 완전성은 다른 조건이다. 최신 harness `282e6e1`은 exact final page와 provider bound·assessment-started 직접 증거를 추가했고 단기 시험 5개에서 통과했지만, 과거 report를 소급해 바꾸지 않는다. 세 번째 1,000 probe가 이 규모의 최종 증거를 닫아야 한다.

strict telemetry coverage와 절대 자원 상한은 통과했다. peak는 소유 Python fleet RSS 1,435,552KiB, DB 연결 65개, credit 35개이고 프로세스 최대 RSS는 169,488KiB다. 300초 시험이므로 RSS soak나 독립 추세 재현 근거가 아니다. 추가 침습 메모리 분석은 계획하지 않는다. 근거는 `normal1000-v2-02/results/normal-1000-probe/report.json`이다.

다음 구조 보완은 아직 구현되지 않았다. 우선순위는 bounded history bulk/canonical fetch 효율화, lifecycle service 격리, binding 대기 중 scarce stream permit을 잡지 않는 구조, lane·observer 직접 계측, replica-aware harness 순이다. 현재 API·Chat 역할을 그대로 두 배로 늘리면 DB 예산은 73→96으로 80을 넘고, permit은 48→68로 64를 넘으며, 합성 TPM은 135M→200M으로 160M을 넘는다. shared DB에서 cross-replica 동일 키 retry·crash 증거와 실제 원격 config·routing 확인 없이 replica 확장을 해결책으로 쓰지 않는다.

## `normal1000-v2-03`: strict 증거 PASS, 기능·지연·전체 FAIL

API `aadc44e`, Chat harness `282e6e1`과 동일한 15턴/초·300초 예산으로 실행했다. 예정 4,500개 중 4,446개를 시작해 54개를 놓쳤고 실제 처리율은 14.28996TPS였다. message는 4,287개 중 4,266개 성공·21개 실패로 stream 503 4건과 generation capacity 429 17건이다. opening은 1,358개 중 1,300개 성공·58개 실패로 stream 503 53건과 generation capacity 429 5건, history는 1,138개 중 940개 성공·history 503 198건, end는 1,343개 중 1,300개 성공·settlement 503 43건이다. 네 경로의 실패 320건은 모두 `retryable=true`, `Retry-After: 1`을 보존했다. call start 1,300건은 모두 HTTP 201, clip 4,266건과 최종 history 1,000건은 모두 HTTP 200이었다.

서버 추가 지연 p95는 1,424.414ms로 250ms 상한을 넘었고 message p95는 1,980.957ms였다. `functional_passed`, `latency_passed`, 전체 `passed`는 모두 false다. 앞선 실행에서 확인한 lifecycle burst·REST lookup fanout·generation capacity 문제가 다시 나타났으며, 이번 증거 강화는 그 용량 문제를 고치기 위한 제품 변경이 아니었다.

strict canonical audit는 COMPLETE/PASS다. accepted 5,566건은 opening 1,300건과 message 4,266건이며 exact opening retry group 58개, negative proof 21개, 미등록 job 0이다. inventory는 Chat run/API call 1,300/1,300으로 orphan 0이다. exact final history 1,000페이지와 inflight history 940페이지, 총 1,940페이지·34,269항목이 limit·cursor·next cursor, DB 최신 ID·순서와 item canonical 검사를 통과했다. 종료 뒤 quiescent boundary의 모든 count·owner, credit와 cursor gap도 0이다.

전용 계측은 Chat provider peak 16과 평가 worker 7개의 peak 각 4를 확인했다. assessment 4,266/4,266 `DONE` key가 유효한 `assessment.started` event로 모두 덮였고 queue p95는 162ms로 2초 상한을 통과했다. telemetry 누락은 0이다. downstream projection p95 67.008ms와 history p95 394.736ms는 통과했으며 history 최대 27,433ms도 숨기지 않고 보존한다.

절대 자원 상한은 fleet RSS 1,435,984KiB, 프로세스 최대 168,992KiB, DB 연결 64개, credit 34개로 통과했다. 300초 시험이므로 RSS soak 근거는 아니다. run archive, 소유 process와 container cleanup도 통과했다. report SHA-256은 `74fd37aa88efc04abf09326478519493771ef0192463fead4d5ffee9dc82b9ac`다. strict 정본·history·provider·assessment·cleanup 증거의 통과는 목표 처리량·availability·지연 실패를 상쇄하지 않으며, 전체 출시 판정은 **NOT PASS**다.

## 배포 검토에서 남은 필수 제어

`rollout-review-20260909.md`의 소스 검토 결과, 기존 서비스별 CI workflow를 그대로 사용하면 이 API·Chat 조합을 안전한 한 묶음으로 전환할 수 없다. ECS circuit breaker의 자동 rollback은 실패 시 target protocol을 모르는 구 digest를 되살릴 수 있다. 전환 전 자동 rollback을 비활성화하고 설정을 검증하며, 실패하면 maintenance와 관련 서비스 zero를 유지해야 한다. rollback 대상도 호환됨을 확인한 뒤에만 원래 설정을 복원한다.

새 API 프로세스와 그 안의 runner를 하나라도 시작하기 전에 **모든 Chat replica**가 정확한 `a8366a4` 계열 target-aware digest이며 `GENERATION_EXECUTION_MODE=inline`인지 실제 task와 discovery에서 확인해야 한다. 구·신 Chat 혼합, worker mode Chat, `/ready`만으로 한 호환 추정은 허용하지 않는다. 기존 배포 제어에 maintenance admission, scaling 동결, 모든 구 writer zero, migration, 전체 target-aware inline Chat 기동·canary, 새 API 기동 순서를 원자적인 절차로 추가하기 전에는 원격 반영 준비 완료로 표시하지 않는다.

## 대체된 `2c52ef6` 후보의 단기 결과

아래 결과는 API `67c9dc2`, Chat `2c52ef6` 조합의 역사적 근거다. 모두 짧은 시험에서는 통과했지만, 완료된 `RunRecord`를 `AppContext.runs`에 프로세스 수명 동안 보존하는 결함 때문에 이 Chat 후보는 폐기됐다. 현재 `a8366a4` 후보의 통과 근거로 합산하지 않는다.

| 시험 | 결과 | 핵심 계측 | 근거 |
|---|---|---|---|
| `faults100-target-01` | PASS; 요청 612개, 의도한 실패 22개, 예상 밖 실패 0개, wire message attempt 125개, 정본 성공 203개, 종료 100/100 HTTP 200, cleanup PASS | 429, provider 시작 뒤 소켓 단절, 20% accepted 단절·동일 ID 재시도, 지연 SSE 소비 | `faults100-target-01/results/faults-100/report.json` |
| `normal100-target-01` | PASS; 180/180 발행, missed/failure 0, 종료 100/100 HTTP 200 | 서버 추가 p95 176.575ms; 전체 message p95 686.319ms; fleet RSS 512,352KiB; DB 14; credit 3 | `normal100-target-01/results/normal-100/report.json` |
| `high100-target-01` | PASS; 800/800 발행, missed 0, 종료 100/100 HTTP 200 | 서버 추가 p95 213.846ms; 전체 message p95 725.201ms; fleet RSS 817,392KiB; DB 23; credit 12 | `high100-target-01/results/high-100/report.json` |
| `overload100-target-01` | 과부하 계약 PASS; 600/600 발행, 예상 거절 261, 예상 밖 실패 0, 복구 구간 전체 요청 101개 중 message 45/45 성공, drain 2.368초 | 서버 추가 p95 666.177ms; `latency_passed=false`; fleet RSS 815,104KiB; DB 35; credit 24 | `overload100-target-01/results/overload-100/report.json` |
| `reconciliation-target-01` | PASS; configured/observed cap 64/64, 예상 밖 실패 0, 누락 참조 62개 퇴역 | 포화 뒤 Chat POST 증가 0; canonical·history·inventory·attempt 감사 PASS | `reconciliation-target-01/results/reconciliation-backlog/report.json` |
| `free12-target-01` | PASS; 12턴, 종료·재진입, 오류 0 | 평가 job·정산·credit 0; history·wire 감사 PASS | `free12-target-01/results/free-chat-12/report.json` |
| `free100-target-01` | PASS; 100턴, 종료·재진입, 오류 0 | message 101개와 end 2개; 입력 크기는 현재 후보 재시험과 동일 | `free100-target-01/results/free-chat-long/report.json` |

`normal100-30m-target-01`은 약 314초에 중단을 결정했고 산출물에는 elapsed 318.9초가 기록됐다. 중단 시점까지 468/468 발행과 missed 0이었지만 soak 결과는 **INCOMPLETE**다. message `DRIVER_CANCELLED` 1건과 cleanup 중 end `ReadError` 2건을 보존했고 cleanup은 통과했다. 중단 원인은 정적 검토로 확인한 전역 `RunRecord` 보존이며, 측정된 RSS 상한 초과가 아니다. 근거는 `normal100-30m-target-01/aborted.json`, `results/normal-100-30m/fatal.json`, `cleanup.json`이다.

## 선행 실패와 065 결과

실패는 후속 성공으로 지우지 않는다.

| 단계 | 결과와 의미 |
|---|---|
| 최초 일반 100명 | 계획 180, 발행 178, 성공 175, HTTP 502 3건, 발행 누락 2건, 전체 응답 p95 41.848초로 FAIL. 정상 확인이 장애 backoff에 섞인 문제를 드러냈다. |
| `overload100-0013-01` | 600개 시작 중 성공 338개, 예상 밖 502 262개로 FAIL. 복구 message 45/45와 종료 100개는 성공했지만 오류 변환 계약 실패를 상쇄하지 않는다. |
| `faults100-065-01` | 요청 630개 중 실패 55개, 예상 밖 실패 33개, wire message attempt 125개, 정본 성공 185개로 FAIL. Chat attempt 2 접수와 API 원장 attempt 1 `STREAMING` 불일치가 `502 UPSTREAM_PROTOCOL_ERROR`를 만들었다. |

같은 065 계열의 `normal100-065-01`은 180/180, `high100-065-01`은 800/800, `overload100-065-01`은 과부하 계약 기준으로 통과했다. `overload100-065-01`의 recovery 값 106은 모든 요청 수이며 그중 message는 45/45 성공했다. 이 선행 통과는 현재 projection 후보의 검증을 대신하지 않는다.

## 고정 판정 예산과 범위

합성 provider 지연은 대화 생성 0.5초, 평가 1초, clip 0.1초이고 worker polling은 0.25초다.

| 항목 | 한도 |
|---|---:|
| scheduler lag | 최대 250ms |
| 요청별 서버 추가 지연 | p95 ≤ 250ms |
| 평가 queue | p95 ≤ 2초 |
| projection | raw 준비 뒤 p95 ≤ 1초 |
| API 정본 이력 | 확정 뒤 p95 ≤ 1초 |
| 정상 종료 뒤 회수 | 30초 이내 |
| 프로세스별 / fleet RSS | 512MiB / 4GiB |
| 두 PostgreSQL DB의 전체 연결 | 80개 |
| 정상 미완료 credit | 전체 200개 / 회원당 10개 |
| 과부하 미완료 credit | 전체 24개 / 회원당 4개 |

RSS는 소유한 Python 프로세스만 집계하며 Docker VM과 PostgreSQL 프로세스 RSS를 포함하지 않는다. DB 연결 수는 두 PostgreSQL DB 전체에서 집계한다. `high-100`은 생성 슬롯 8개, 평가 worker 3개 × 4슬롯, provider fleet 동시 실행 24개, 관리 여유 포함 DB 연결 49개를 할당한다.

## 해석 제한

- 모든 부하 결과는 로컬 합성 provider 결과다. 실제 provider 품질·quota·비용을 검증하지 않았다.
- 실제 iOS, 오디오, 무발화 WebRTC, voice-service와 gateway 자원을 검증하지 않았다.
- 초기 출시 목표인 동시 통화 1,000개와 production 부하를 검증하지 않았다. 현재 100명 결과는 그 요구의 축소 검증일 뿐이다.
- fault 시험은 실제 SIGKILL, PostgreSQL 단절, 지속적인 TCP backpressure를 모두 포함하지 않는다. 개별 PG 회귀 성공을 live fault 성공으로 바꾸어 쓰지 않는다.
- 원격 변경이나 배포를 수행하지 않았다. migration, API·Chat 조합, 기존 통화·worker drain, canary와 rollback을 하나의 CI 전환 순서로 강제하고 증명하는 작업은 남아 있다.

원본 증거는 `/private/tmp/capacity-high-load-20260909/`에 있다. `release-evidence-ledger-before-final.json`은 원래 normal/high 30분 FAIL, 비자격 진단, report가 없는 첫 1,000 실행, 두 번째 1,000 FAIL과 최신 단기 PASS 5개의 원본 hash를 고정하며 23개 artifact hash가 변경되지 않았음을 검증했다. `normal1000-v2-03/release-evidence-summary.json`은 최종 probe를 추가한 판정 요약이다. `release-final-cleanup.json`은 task 소유 base PostgreSQL과 container가 모두 제거됐고 기존 개발 container 13개는 계속 실행 중임을 기록한다. 원격 push·CI·배포 변경은 없었다. 이 문서에는 개별 요청·회원 ID, 대화 본문, provider payload, token 또는 credential을 기록하지 않는다.
