# iOS stream contract verification

기준 frontend는 `586baecac9b3c776f2433f8fad62e57f5aeac5d3`이다. 사용자의 원본 checkout은 수정하지 않았으며 별도 `/private/tmp/frontend-concurrency-stream-contract-20260910`의 `codex/concurrency-stream-contract-20260910`에서 검증했다. 수정 commit은 `8c055e5`, `76a744d`다.

기존 iOS Simulator 계약 테스트24개가 통과했다. 이어 실제 `ConversationTurnStream`에 합성 transport를 연결한 회귀 테스트에서 accepted 이후 EOF, 복구 GET의503 조합이 즉시 실패하며 같은 요청 재시도까지 도달하지 못하는 것을 재현했다. 복구 조회의 재시도 가능한 오류와 네트워크 오류는 기존 횟수 제한·지연·jitter를 거쳐 원래 요청으로 재시도하도록 수정했다. clientMessageID·turn identity를 새로 생성하지 않는다. 취소와 재시도 불가능한 복구 오류는 계속 전파한다.

수정 후27개 계약 테스트 통과, 추가한 횟수 상한·비재시도 오류까지 포함한 최종 복구 테스트6개 통과(총30개 서로 다른 테스트). iPhone17Pro / iOS26.5 Simulator / Debug에서 실행했다. 격리 checkout은 합성 로그인 설정과 닫힌 loopback API 주소를 사용했으며 실제 음성 또는 모델 호출은 시험하지 않았다.

최종 복구 테스트 결과: `/Users/johnhuh619/Library/Developer/XcodeBuildMCP/workspaces/relationship-quest-chat-8c42fb806c50/result-bundles/test_sim_2026-09-09T15-54-32-611Z_pid62836_3d4bc745.xcresult`.

이 결과는 실제 API/Chat에 연결한 iOS 재접속, 음성 채널 TTL, 통화 종료 뒤 재생 방지, 다수 단말의 동시 재접속을 대체하지 않는다. 해당 출시 gate는 아직 미검증이다.

독립 검토에서 복구 GET의 비재시도 FAILED 이벤트를 받은 뒤에도 새 POST를 시도하는 기존 오류를 발견했다. 회귀 테스트가 실제로 두 번째 POST를 관찰하며 실패한 뒤, 복구 단계에서 해당 영구 실패를 전파하도록 수정했다. 같은 테스트 및 기존 복구 테스트6개가 통과했다. 기존 SharedComponents.swift의 Sendable 경고는 이번 변경과 무관하며 남아 있다.


음성 연결의 종료 경합도 추가 수정했다(`89ce583`, `07a7671`). config 조회·SDP 교환 등 await 중에 close가 실행되면 이전 연결 시도의 후속 작업과 delegate를 무효화한다. 재연결 task가 await 이후 새 통화의 연결을 다시 끊는 두 번째 경합도 Root 검토에서 찾아 재현했다. 연결 시도별 epoch를 끝까지 확인하도록 수정했으며 같은 요청 identity와 기존 취소 계약은 유지한다.

최종 iOS 실행은 RTC 수명4개와 stream 복구6개, 총10개 통과다. 이전24개 기존 계약 테스트를 포함하면 서로 다른34개를 확인했다. 최종 결과: `/Users/johnhuh619/Library/Developer/XcodeBuildMCP/workspaces/relationship-quest-chat-8c42fb806c50/result-bundles/test_sim_2026-09-09T16-06-16-499Z_pid85319_6a0f055c.xcresult`. URLProtocol이 연결 설정 요청을 가로채는 실제 Simulator 시험으로, 실제 음성 재생 성공이나 WebRTC fleet 용량을 검증한 것은 아니다. 첫 Simulator Busy 오류 및 중간 테스트 자체의 over-fulfillment 오류는 수정 후 의미 있는 실패 재현과 통과를 다시 확인했다.
