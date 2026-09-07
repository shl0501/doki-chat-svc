# Durable Finalization Verification

## Outcome

추천 범위를 두 저장소의 `codex/durable-finalization-20260907` 브랜치에 구현했다. 기준은 chat-svc `de49e05`와 api-svc `88378f6`이다. 생성은 inline으로 유지하고, api-svc가 종료·정산·정리 작업을 DB에 보존하며 기존 chat-svc API를 재시도한다. iOS 코드와 공개 요청·응답 필드는 변경하지 않았다.

구현 커밋은 chat-svc `d5db760`, api-svc `8979835`다. 두 작업 공간은 원래 checkout과 분리했으며 기본 브랜치 병합이나 push는 하지 않았다.

## Implemented Behavior

- chat-svc는 생성 접수와 정산 진입을 같은 run 행에서 직렬화한다. 완료된 run에는 새 생성과 재시도를 허용하지 않으며, 기존 결과 재전달은 유지한다.
- 만료된 inline lease는 해당 run 범위에서 회수하고 이전 실행의 늦은 저장을 거절한다. 확정 대화와 평가 작업은 보존하며, 동시 finalize 요청은 별도의 상태 사본을 사용한다.
- api-svc는 통화·run·챕터·호감도 기준값을 고정한다. terminal 수락과 작업 예약, 정산 원장과 진행 반영은 각각 원자적으로 커밋한다. DB 시각과 lease token으로 실행 소유권을 검증한다.
- 명시적 종료, 나가기, FREE_CHAT 초기화, 취소 뒤 늦게 도착한 opening의 정리는 같은 영속 작업 체계를 사용한다. 새 통화는 필요한 이전 작업이 끝난 뒤 시작하며 이전 run을 새 통화에 연결하지 않는다.
- 자동 정산만으로 통화를 종료하지 않는다. 명시적 종료 완료는 판정·통화 종료·call_end 마커를 한 번 반영한다. 정상 완료 재시도는 확정 결과를 반환한다.
- 판정 없는 종료와 판정 누락을 구분한다. ABANDONED 또는 FREE_CHAT의 COMPLETED는 조건에 따라 정리할 수 있지만, 판정이 필요한 챕터의 누락된 정산은 재조회한다. 나가기로 끝난 통화를 완료된 명시적 종료 응답으로 바꾸지 않는다.

## Verification

| 대상 | 결과 | 범위 |
|---|---|---|
| chat-svc 서빙 | 2,958 passed | PostgreSQL 전용 271개를 제외한 전체 테스트를 실행했다. 로컬 HTTP stub을 사용하는 canary 테스트도 포함했다. |
| chat-svc PostgreSQL | 271 passed, 0 skipped | 별도 임시 DB에서 migration·콘텐츠 publish·drift 0·저장소 및 두 연결의 동시성 테스트를 실행했다. |
| api-svc 전체 기본 실행 | 612 passed, 26 skipped | PostgreSQL 환경이 필요한 26개는 아래 별도 실행으로 검증했다. |
| api-svc PostgreSQL 동시성 | 5 passed, 0 skipped | 중복 claim, DB 시각, 만료 lease, 누적 반영, 종료 경합, 첫 통화의 잠금 순서를 확인했다. |
| api-svc 전체 migration | 30 passed, 0 skipped | 기본 실행과 일부 중복되며, 059 upgrade/downgrade와 전체 체인·seed 재적재를 포함한다. |
| 공개 계약 | 동일 | CallResponse, EndCallRequest, ChatStreamRequest, OpeningStreamRequest의 JSON schema가 변경 전과 정확히 같다. |
| 실제 서버 DTO | 통과 | 외부 모델 없이 생성한 chat-svc created/completed/replayed 응답을 api-svc의 실제 검증·정규화 코드에 전달했다. |
| 정적 검증 | 통과 | chat-svc 전체 Ruff, API 변경 범위 lint, git diff 검사, LLMWiki 검증, agent skill 동기화를 확인했다. |
| 독립 리뷰 | 지적 사항 해결 | chat-svc, API 작업, 두 서비스의 연결을 별도로 리뷰하고 수정 후 재검토했다. |

api-svc 기본 실행에서 건너뛴 테스트는 PostgreSQL 동시성 5개와 migration fixture를 사용하는 21개다. 별도 실행으로 모두 확인했으며, 실행 횟수를 중복하여 고유 테스트 수로 합산하지 않는다. 기존 Starlette·Alembic 경고와 SQLite 테스트 teardown의 FK 순환 경고는 남아 있다. LLMWiki의 기존 문서 3개에는 소스 갱신 시각 경고가 있다.

## Product And Deployment Limits

공개 `/calls/{id}/end`는 완료 응답을 유지한다. 제한된 대기 안에 완료되지 않으면 기존 503과 재시도 안내를 반환하고, 수락한 작업은 서버가 계속 처리한다. iOS의 자동 조회나 앱 재실행 후 통화 이어하기는 추가하지 않았다.

run 연결을 확인할 수 없는 과거 통화에는 연결을 추측하거나 종료 접수를 기록하지 않는다. FREE_CHAT의 명시적 판정 종료는 지원 범위를 확장하지 않는다. 과거에 이미 종료된 미연결 통화와 비위임 통화의 기존 응답은 유지한다. 평가가 영구적으로 실패한 경우에는 임의 판정을 만들지 않으므로 운영 복구가 필요하다.

배포 시 api-svc migration `059_durable_call_finalization`을 새 애플리케이션보다 먼저 적용한다. 새 작업 테이블은 콘텐츠 seed에서 제외한다. 작업자 재시도 간격은 최대 60초이며, 기본 lease는 원격 호출 제한 시간을 고려해 165초다. 요청 취소 직후에는 lease가 만료될 때까지 복구가 지연될 수 있다.

이번 검증은 로컬 코드와 격리된 PostgreSQL을 대상으로 했다. 원격 배포, 실제 iOS 단말에서의 종료·오류 후 재시도·결과 영상·다음 단계 진입 검증, 운영 알람 설정은 수행하지 않았다. 기존 원격 메모리 예약을 소급 복원하거나 실제 사용자 데이터를 재처리하지 않았다.
