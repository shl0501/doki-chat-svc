# 로컬 반영 확인

2026-09-06, 기존 `dokilabs-clean` 로컬 앱에 선택한 frame v15를 발행했다.
대상은 `http://localhost:5173`이며, 소스 커밋은
`4b4976107efff2276578a1301fc7cf8408594b2d`다. 브랜치
`codex/rp-natural-dialogue`의 원격 push도 완료했다.

새 이미지는 `relationship-quest-chat:rp-4b49761`이며, 새 릴리스는
`release-fc3f8dfbca194e9abf1aecc4b302b5cb`다. 새 버전 45개를 발행한 뒤
검증에서 drift 0을 확인했다. 캐릭터 5명의 활성 챕터 20개가 모두 frame v15와
writerRegister v3를 사용한다. 비교용 v16은 활성 릴리스로 발행하지 않았다.

대사 모델은 모든 챕터에서 Gemini 3.6 Flash native minimal, 출력 상한
600토큰이다. persona는 서연 r9, 하은 r5, 소민 r5, 세라 r7, 지안 r6를 유지한다.
API와 두 worker가 모두 새 이미지로 실행 중이며 healthy 상태다.

세 chat 프로세스를 정상 종료한 뒤 실사용 DB를 백업하고 publish/verify를
실행했다. 마이그레이션 `0003_ordered_terminal_delivery`는 그대로이며, DB를
초기화하지 않았다. 기존 run 11개의 콘텐츠 snapshot은 발행 직후와 새 대화
테스트 후에도 모두 같았다. 백업과 변경 전 Compose override는 Git에서 제외한
`_workspace/frame-korean-20260906/local-rollout`에 보관했다.

실제 프런트엔드 프록시의 `messages:stream` 경로를 새 게스트로 확인했다.
서연에게 “우리 지금 뭐하고 있었지?”라고 묻자, 방금 인사하고 오는 길을
물었다는 내용으로 존댓말을 사용했다. 해당 챕터의 고정 오프닝에 실제로
“오는 길은 괜찮으셨어요?”가 있으므로 그 회상은 기록에 근거한다.
세라에게 말투를 비난하는 입력을 보내자, 사과나 고객 응대 대신 반말로
맞받아쳤다. 두 요청 모두 HTTP 200과 `output_ready`를 반환했다.

두 generation job은 READY, 1회 시도, inline 실행이며 전달 상태는 DONE이다.
실제 run snapshot도 새 릴리스와 frame v15, minimal/600을 참조한다. TTS는
요청하지 않았다. 이 두 사례는 배포 경로의 동작 확인이며 성능 평가 표본에
합산하지 않는다. 앞선 반복 평가에서 드러난 세라의 피드백 수용과 장면 준수
문제가 해결됐다는 뜻도 아니다.

이 기록은 로컬 환경에 대한 것이다. 기존의 운영 환경이나 별도
`dokilabs-ordered-test` 스택에는 이번 반영을 실행하지 않았다. API 저장소의
과거 seed에는 4번째 챕터가 빠져 있지만, 기존 로컬 DB에서 추출한 20개 챕터
UID 원장은 최종 활성 콘텐츠와 일치하여 검증기를 통과했다.

현재 override는
`/Users/johnhuh619/projects/deployments/local/compose.rp-natural-dialogue.yaml`이다.
근거는 `local-published-content.json`, `local-published-personas.json`,
`local-web-e2e.json`, `local-web-e2e-pins.json`, `local-health.json`,
`local-rollout.json` 및 압축한 빌드·발행 로그에 남겼다. 이 후속 기록의 커밋은
배포된 소스의 코드나 콘텐츠를 변경하지 않는다.
