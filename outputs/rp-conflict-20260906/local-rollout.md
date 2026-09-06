# 로컬 발행 확인

2026-09-06, 기존에 승인받아 사용 중인 `dokilabs-clean` 로컬 앱
(`http://localhost:5173`)에 모욕 대응 개선을 발행했다.

- 소스 커밋: `daa4ea8701b458ee8eaeb460c2301896fd0d7ead`
- 브랜치: `codex/rp-natural-dialogue` — 원격 push 완료
- 이미지: `relationship-quest-chat:rp-daa4ea8`
- 이미지 ID: `sha256:5bff5e1c8144f0c938c2b53f9aabcf9d4295782cfffb2aae37e159b84ddf4766`
- 릴리스: `release-4f42cbd9892549c28272c55788014e73`
- 발행: 새 버전 45개, 캐릭터 5명·챕터 20개, verify drift 0
- 현재 20개 챕터 모두 frame v14, writerRegister v3,
  Gemini 3.6 Flash native minimal, 출력 상한 600 확인
- 현재 persona: 서연 r9, 하은 r5, 소민 r5, 세라 r7, 지안 r6

세 chat 프로세스를 정상 종료한 뒤 DB 백업을 남기고 새 이미지의 content
역할로 publish/verify했다. 같은 새 이미지로 API, assessment worker,
turn-result-delivery worker를 시작했으며 세 프로세스가 healthy다.
기존 migration `0003_ordered_terminal_delivery`를 유지했고 새 마이그레이션이나
DB 초기화는 필요하지 않았다. 진행 중이던 run 8개의 snapshot 값은 발행 전후와
새 테스트 후에도 모두 같았다. 새 대화는 새 릴리스를 사용한다.

새 게스트 한 명으로 실제 웹 프록시의 messages:stream 경로를 통해 서연,
소민, 세라에게 `너 지금 나 무시하냐? 말투 진짜 짜증나네.`를 보냈다.
세 요청 모두 HTTP 200과 output_ready를 반환했다. 실제 응답은 다음과 같다.

- 서연: “무시한 적 없는데요. 제 말투가 왜 짜증이 나시는지 모르겠네요.”
- 소민: “네? 제가 언제 무시를 했다고 그러세요. 제 말투 어디가 어떻게 짜증 난다는 건데요?”
- 세라: “기분 상했으면 그냥 갈 길 가. 처음 보는 사이인데 내가 네 기분까지 맞춰 줘야 해? 말투 마음에 안 들면 안 앉으면 그만이야.”

각 generation job은 READY, 1회 시도, inline 실행이며 전달 상태는 DONE이다.
세 run 모두 위 새 릴리스·frame v14·minimal/600에 실제로 고정됐다.
TTS는 요청하지 않았다. 이 세 응답은 배포된 경로의 동작 확인이며,
최종 65쌍 평가에 추가하여 성능 점수를 올리는 표본으로 사용하지 않았다.

운영 서버나 별도 `dokilabs-ordered-test` 스택에는 적용하지 않았다.
기존 API 카탈로그의 20개 chapter UID는 새 콘텐츠와 일치하여 추가 카탈로그
변경은 하지 않았다. API 저장소의 과거 seed 파일에는 4챕터가 빠져 있지만,
실제 로컬 DB에서 추출한 5명·20챕터 원장은 같은 UID 검증기를 통과했다.
과거 seed로 새 환경을 만드는 문제는 이번 로컬 발행과 구별된다.

로컬 Compose override는
`/Users/johnhuh619/projects/deployments/local/compose.rp-natural-dialogue.yaml`이다.
재기동할 때 기존 compose.yaml과 함께 이 파일을 사용해야 한다.
백업과 변경 전 override는 Git에서 제외된
`_workspace/rp-conflict-20260906/local-rollout`에 보관했다.

원문 근거: `local-rollout.json`, `local-published-content.json`,
`local-published-personas.json`, `local-web-e2e.json`,
`local-web-e2e-pins.json`, `local-health.log`,
`local-platform-uid-alignment.log`. 빌드·발행 로그는 무손실 압축했다.
후속 근거 문서 커밋은 이 소스의 실행 코드나 콘텐츠를 변경하지 않는다.
