# 자유 영상통화 설계 검토

작성일: 2026-09-14

상태: **현재 구현을 코드와 로컬 DB로 확인한 검토 문서입니다.** 아직 어떤 변경도 반영하지 않았습니다. 참고한 세션은 Codex `01a09f21-b2d8-75c1-92d0-151de04567e3`(자유 통화 해금, LLM 미호출 원인 추적, 나갔다 들어오면 대화가 사라지는 문제 논의)입니다.

진행: 6절의 3번(통화 화면에 지난 통화 이력 표시)과 5번(자유 통화 나가기는 확인 없이 바로 끊기)은 2026-09-14에 frontend(iOS·Web)에 구현했고 빌드·타입 검사·기존 테스트를 통과했습니다. 시뮬레이터에서 실제 화면 확인은 아직 하지 않았으며, 커밋도 하지 않았습니다. 1·2·4번은 미착수입니다.

결론부터 적으면, 자유 통화(FREE_CHAT)가 미션 통화와 같은 파이프라인을 공유하는 구조 자체는 무리가 없습니다. 다만 "접속할 때마다 새 run을 열고, 지난 통화 전문을 전부 프롬프트에 싣는" 기억 모델은 끝이 없는 자유 통화에 맞지 않으므로 그대로 두면 안 됩니다.

## 1. 현재 구조 요약

- 앱과 서버 모두 자유 통화 전용 엔드포인트가 없습니다. `opening:stream`으로 첫마디를 받고, `messages:stream`으로 말을 보내며, `/calls/{id}/end` 또는 abandon으로 끝냅니다.
- 여자친구(3단계)가 되면 api-svc가 4번째 챕터(FREE_CHAT)를 열도록 고릅니다. 구분 기준은 문자열 mode가 아니라 `turnLimit`의 부재입니다(`api-svc/app/services/character/chat_svc.py`의 `close_run_on_exit`).
- chat-svc `journey.py`의 `_create_session`은 FREE_CHAT에 `carryoverFromRunId`, `meetingContext`가 실리면 400으로 거절하고, 배경(`background`)은 FREE_CHAT에서만 받습니다.
- 새 통화를 열면 남아 있던 이전 자유 통화 run을 자동으로 `COMPLETED` 처리합니다. `/end`는 정산 없이 닫으며 멱등입니다.
- journey의 FREE_CHAT 카드는 `activeRunId`를 항상 None으로 돌려줍니다. 즉 통화는 재개하지 않고 접속은 늘 새 run입니다.
- 화면 쪽(iOS `VideoCallView.swift`)은 여자친구일 때 단계 표시, 턴 제한, 고백 버튼을 없애고 갈아입기(배경 변경)만 남깁니다. 나가기는 `leaveWithoutSettling`이 abandon을 보내고 서버가 turnLimit 부재를 보고 `/end`로 바꿔 보냅니다.

## 2. 잘 되어 있는 부분

- 판별 기준을 계약(`turnLimit`)에 두어서 콘텐츠 이름이나 로컬 단계 값에 의존하지 않습니다.
- 자동 종료, 멱등 `/end`, `FREE_CHAT_ALREADY_OPEN` 같은 충돌 방어가 갖춰져 있습니다.
- `free12`, `free100` 부하 시험이 통과한 기록이 있어 종료와 재진입 경로는 검증된 상태입니다.

## 3. 핵심 문제: 기억 모델이 무한히 자랍니다

서버는 자유 통화를 "이전 통화들이 사슬로 이어지는 계보"로 다룹니다.

- `journey.py` `_create_session`에서 새 통화의 조상은 직전 통화가 됩니다.
- `run_support.py`의 `lineage_chain`은 조상의 계보 전체에 자기 archive를 덧붙입니다.
- archive는 `domain/chapter/transcript.py`의 `build_free_chat_archive`가 만드는 **대화 전문**입니다.
- `domain/prompting/modular_frames.py`의 `render_prior_chapter_messages`는 archive마다 `PAST_CHAPTER_START/END`로 감싸 통째로 메시지에 넣습니다.
- 요약이나 절단 단계는 프롬프트 코드 어디에도 없습니다.

로컬 DB(담이 계정, 이서연)에서 확인한 사슬은 다음과 같습니다.

| run | 상태 | 턴 | 조상 |
|---|---|---|---|
| run_dee96cea… | COMPLETED | 8 | 3장 PASS run |
| run_03622fed… | COMPLETED | 4 | run_dee96cea… |
| run_35aae101… | ACTIVE | 0 | run_03622fed… |

세 번째 통화의 프롬프트에는 1~3장 전사와 지난 두 통화의 전문이 모두 들어갑니다. 매일 통화하는 사용자라면 몇 주 뒤에는 프롬프트가 수만 토큰이 되고, 비용과 첫 응답 지연이 통화 횟수에 비례해서 늘어나며, 긴 컨텍스트 중간의 내용을 모델이 놓치는 품질 저하도 같이 옵니다. 미션 통화는 3장으로 끝나서 문제가 드러나지 않았지만, 자유 통화는 끝이 없어서 같은 규칙을 쓰면 안 됩니다.

같은 구조 때문에 한 번 깨진 archive가 그 사용자와 캐릭터의 자유 통화를 영구히 막습니다. `build_free_chat_archive`는 턴이 없거나 번호가 불연속이면 `ChapterTranscriptViolation`을 던지고, 그 예외가 세션 생성을 500으로 끝냅니다. 시드 데이터로 겪었던 `archive requires ordinary dialogue` 500이 바로 이 경우였고, 운영에서도 중간 run 하나가 손상되면 똑같이 재현됩니다.

## 4. 화면은 반대로 아무것도 기억하지 못합니다

서버는 다 기억하는데, iOS `VideoCallView.swift`는 진입할 때 `messages.removeAll()`로 시작하고 지난 통화를 불러오는 코드가 없습니다. "나갔다 들어오면 대화가 날아간다"고 느끼는 것은 데이터가 사라져서가 아니라, 서버의 기억과 화면의 표시가 서로 반대 방향으로 설계되어 있기 때문입니다. 채팅방(`chatting_history`)에는 이력이 남으므로, 통화 화면에서도 통화 기록을 접힌 형태로라도 보여 주면 사용자가 느끼는 단절은 해소됩니다.

## 5. 텍스트 채팅으로 번지는 부작용 (코드 기준, 실행으로는 확인하지 않음)

여자친구 채팅은 `api-svc/app/api/routes/conversation_stream.py`의 `stream_message`에서 `chat_svc.ensure_run_for_stream`을 거쳐 `_open_run`으로 갑니다. journey가 FREE_CHAT 카드의 `activeRunId`를 항상 None으로 돌려주므로, 통화 중이 아닐 때는 **문자 한 통마다 새 run을 열고 직전 run을 닫는** 흐름이 됩니다. `chat_svc.py`의 `_bound_call_run` 주석도 이 동작을 인정하고 있으며, 통화 중일 때만 `CallFinalizationIntent`로 묶인 run을 되찾아 우회합니다.

이 상태에서는 메시지마다 세션 생성과 자동 종료가 한 번씩 일어나고, 계보에는 한 마디짜리 archive가 메시지 수만큼 쌓입니다. 시뮬레이터에서 여자친구 채팅을 몇 통 보낸 뒤 `runtime.chapter_runs`를 보면 확인할 수 있습니다.

## 6. 권장 방향

| 순서 | 할 일 | 이유와 완료 조건 |
|---|---|---|
| 1 | 자유 통화의 기억을 "최근 N회 통화는 전문, 그 이전은 사용자×캐릭터 단위의 누적 요약"으로 바꿉니다. | `/end` 시점에 요약을 갱신하고 프롬프트 크기에 상한을 두면, 통화 횟수와 무관하게 비용과 지연이 일정해집니다. 지금은 archive를 사슬로 다시 걷는 구조라 요약본을 저장할 자리를 새로 만들어야 합니다. |
| 2 | FREE_CHAT 계보를 만들 때 손상된 archive는 예외 대신 건너뛰고 로그만 남깁니다. | run 하나가 깨져도 통화 자체는 열려야 합니다. 게이트 챕터의 엄격한 검증은 그대로 둡니다. |
| 3 | 통화 화면 진입 시 지난 통화 기록을 불러와 보여 주고, 첫마디도 그 기억을 이어받게 합니다. | 서버 쪽은 이미 기억하고 있으므로 프론트 작업만으로 가능합니다. "전화를 다시 건" 느낌이 완성 조건입니다. |
| 4 | 텍스트 채팅은 통화 중이 아닐 때도 열려 있는 FREE_CHAT run을 재사용하도록 `_open_run`을 고치거나, 채팅과 통화가 하나의 관계 세션을 공유하도록 결정합니다. | 이 결정은 1번의 기억 모델과 함께 정해야 합니다. |
| 5 | 자유 통화의 나가기는 확인 없이 바로 끊도록 화면을 고칩니다. | 이전 세션에서 시작하다 중단된 항목이며, 미션 통화의 "이번 도전은 여기서 끝나고…" 안내가 자유 통화에는 맞지 않습니다. |

## 7. 참고한 코드 위치

- chat-svc: `src/relationship_quest_chat/application/journey.py`(`_create_session`, `_metadata_decision`, `_free_chat_card`), `application/run_support.py`(`lineage_chain`, `close_without_settlement`), `domain/chapter/transcript.py`(`build_free_chat_archive`), `domain/prompting/modular_frames.py`(`resolve_character_context`, `render_prior_chapter_messages`), `adapters/storage/postgres/dialogue_source.py`
- api-svc: `app/services/conversation/service.py`(`start_call`), `app/services/character/chat_svc.py`(`close_run_on_exit`, `_next_chapter`, `ensure_run_for_stream`, `_bound_call_run`, `_open_run`), `app/api/routes/conversation_stream.py`(`stream_message`)
- frontend iOS: `dokilabs/Views/VideoCallView.swift`, `dokilabs/Views/CallConnectingView.swift`, `dokilabs/Models/CallEntryPolicy.swift`
