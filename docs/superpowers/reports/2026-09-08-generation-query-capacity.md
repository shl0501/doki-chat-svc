# Generation 원본 조회 비용 개선

기준 source는 `2022dbcebf6061b102a608196f6c105a31da0731`이다. 원본 조회 전환 후 늘어난 Chat
GET 비용을 줄이는 H1의 첫 구현이다. API의 프로세스 전체 조회 한도, 실제 iOS smoke와
100명 통합 부하 게이트까지 완료한 것은 아니다.

## 변경과 일관성

`RunQuery.generation_result`는 전체 `RunHandle.require → load_run → sync` 대신 repository에서
run owner·요청 메시지의 job·현재 attempt의 terminal만 조회한다. PostgreSQL은 owner를
`chapter_runs` join 조건으로 검증하고 `FOR SHARE OF generation_jobs`로 job만 잠근다.
job과 terminal은 같은 transaction에서 읽는다. 다른 사용자·없는 run·없는 메시지는 기존
404 계약을 유지하며 원본 event ID, 시각, 세그먼트와 상태를 그대로 반환한다.

이 GET은 content pin, 전체 transcript, 선행 계보, pipeline을 다시 구성하지 않고 run 캐시도
채우지 않는다. 다른 전체 run 조회의 aggregate 잠금과 C1/C2 평가·정산 처리는 변경하지 않는다.

`0010_generation_terminal_index`는 `0009_assessment_projection` 다음에 terminal event만
포함하는 `(job_id, event_id DESC)` 부분 인덱스를 추가한다. JSON attempt를 인덱스에서
정수로 변환하지 않으므로 과거 payload 때문에 인덱스 생성이 cast 오류로 중단되는 위험을
추가하지 않는다. 현재 attempt 필터는 기존 쿼리에 남는다. 같은 job의 재시도가 많으면 해당
job의 terminal 검사량은 늘 수 있다.

## 합성 측정

PostgreSQL 17.6의 자동 폐기 DB를 사용했다. 실제 provider·사용자 데이터는 사용하지 않았다.
애플리케이션 비교는 동일한 인덱스가 적용된 DB에서 기존 main의 `RunQuery`와 새 구현을
실행했다. 각 시나리오는 새 store에서 시작해 결과를 순차 조회했으며, 3회 측정의 중앙값이다.
메모리 측정을 위해 `tracemalloc`을 켰으므로 시간은 실서비스 지연으로 해석하지 않는다.

| 조회 시나리오 | SQL 실행 전→후 | 연결 대여 전→후 | 경과 시간 전→후 |
| --- | ---: | ---: | ---: |
| 1턴 run의 결과 1개 | 22→2 | 4→1 | 30.3→3.3 ms |
| 50턴 FREE_CHAT의 결과 1개 | 22→2 | 4→1 | 27.2→4.0 ms |
| 같은 50턴 run의 결과 20개 | 440→40 | 80→20 | 576.7→55.2 ms |
| 같은 50턴 run의 결과 50개 | 1,100→100 | 200→50 | 1,425.5→131.7 ms |
| 서로 다른 50개 방의 마지막 결과 | 1,100→100 | 200→50 | 1,426.6→124.9 ms |

모든 시나리오에서 동시에 점유한 연결의 최대값은 2개에서 1개로 줄었다. 50개 방 조회 후
run 캐시는 50개에서 0개로, 결과 객체를 해제하고 GC 후 남은 Python 할당량 중앙값은 약
4.80 MB에서 2.18 KB로 줄었다. 이는 해당 조회 구간의 할당량이며 전체 프로세스 RSS가 아니다.
응답 직렬화 바이트 수는 전후 동일했고, 원본 응답 내용은 별도 계약 테스트로 검증했다.

별도의 terminal 검색 실험은 합성 job 10,000개와 다른 job의 event 100,000개를 넣었다.
`EXPLAIN (ANALYZE, BUFFERS)`를 5회 실행한 warm-cache 중앙값이다.

| 대상 | 실행 시간 전→후 | shared hit block 전→후 |
| --- | ---: | ---: |
| 오래된 완료 결과 | 5.223→0.013 ms | 4,167→3 |
| terminal 없는 pending | 4.972→0.008 ms | 4,167→2 |
| 50회 attempt 중 과거 결과 | 5.160→0.039 ms | 4,167→47 |
| 최신 attempt 결과 | 5.024→0.028 ms | 4,167→47 |
| 새 attempt의 terminal 없음 | 5.109→0.034 ms | 4,167→47 |

위 수치는 GET 자체의 비용 감소를 보여준다. 네트워크, HTTP 동시성, provider quota,
여러 replica의 DB pool을 합산한 사용자 수용량을 증명하지 않는다.

## 검증과 배포 조건

회귀 테스트는 owner 차단, 캐시 미생성, 연결 1개짜리 pool, aggregate/run의 쓰기 잠금과 조회의
독립성, generation retry·commit과 조회의 경합, 원본 timestamp·segments를 다룬다. 최초
기존 구현에서는 단일 연결 시험이 중첩 checkout timeout으로 실패했고 새 구현에서는 통과했다.
인덱스 migration의 전후 및 downgrade/re-upgrade에서 기존 결과·대기 job·SSE replay가
보존되는 시험과 빈 DB의 metadata 일치 시험도 통과했다.

최종 표준 PostgreSQL gate는 **287 passed, 0 skipped**, 조회·운영 경로 비PG 회귀는
**282 passed**, 참조 API 소비자 선택 시험은 **41 passed**였다. 변경 Python 파일의 Ruff와
`git diff --check`, 독립 리뷰도 통과했다. 기존 Starlette/httpx deprecation warning 1건은
남아 있다. 최초 전체 PG 실행의 복원 시험 2건은 하위 프로세스 PATH에 `alembic`이 없어
실패했으며, 가상환경 PATH를 설정한 표준 gate 전체 재실행에서 통과했다. 모든 합성 DB는
자동 폐기했다. 이 검증은 원격 적용을 뜻하지 않는다.

이 migration은 기존 migration의 transaction·rollback 계약을 유지하는 일반 `CREATE INDEX`다.
적용 중 event 쓰기를 막을 수 있으므로 큰 테이블에서는 build 시간을 측정하고 작업 창을
잡는다. 애플리케이션을 되돌릴 때는 additive 인덱스를 유지한다. 기존 assessment 교체의
drain·비중첩 조건과 참조 API·Chat의 배포 호환성 조건은 그대로 적용한다.

API 측에는 호출별 semaphore 4와 공유 REST pool 20이 남아 있다. 미완료 턴 확인 32개와
페이지의 서로 다른 참조 턴을 합하면, 페이지 크기 1/20/50에서 source GET의 절대 상한은
33/52/82회다. 실제 요청당 중복 턴은 재사용하지만 여러 HTTP 요청의 합산 한도는 별도다.
다음 H1 작업은 이 프로세스 전체 예산과 정산·짧은 REST의 여유를 함께 제한하는 것이다.
