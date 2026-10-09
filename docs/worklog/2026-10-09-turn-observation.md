# 턴 카메라 관찰 프롬프트 주입 (chat-svc)

## 무엇을 바꿨나

`caeaf27` — `messages:stream` body의 선택 필드 `observation`(온디바이스 관찰 계약 v1)을 다시 검증해 이번
턴 대화 프롬프트에만 SYSTEM 블록 하나로 넣는다. 저장·로그·Langfuse에는 남지 않는다.

## 왜

계약 원칙이 "참고만, 어디에도 저장하지 않음"이다. 그래서 관찰은 HTTP body → `InlineGenerationSession` →
`PipelineTextGenerator.stream(observation=)` → `DialoguePromptInput`까지 메모리로만 흐른다. generation job의
`user_text`·idempotency 비교·대화 행·평가·정산·durable event에는 넣지 않는다. 블록 언어는 run locale이어야
해서 실행 상태(`RunExecutionState`)에 `locale`을 실었다(새 컬럼 없음, 기존 `chapter_runs.locale` 읽기).

Langfuse는 SDK 공식 `mask` 훅을 쓴다. `langfuse.openai`가 생성마다 `get_client()`로 resource manager의
mask를 물려받으므로 훅 하나로 OpenAI 호환·Gemini native 두 추적 경로를 덮는다.

## 지금 진행 중인 것

- api-svc: `observation` 검증·전달(allowlist)과 iOS 송신은 이 커밋에 없다. 계약 순서는 chat-svc → api-svc → iOS.
- push·PR 안 했다(브랜치 `feat/turn-observation`).

## 다음 세션이 알아야 할 것

- 어휘 정본은 `src/relationship_quest_chat/domain/prompting/resources/observation_contract_v1.json`이다. 계약
  JSON이 바뀌면 `tests/fixtures/observation/observation-contract-v1.json`도 새로 복사하고 vendored 파일을 다시
  만든다. 커버리지 시험이 차이를 잡는다. `guidance`(안내 문장)는 chat-svc 소유 문구다.
- 자산은 domain이 `importlib.resources`로 읽는다(아키텍처 시험이 domain/prompting의 `pathlib`을 막는다).
  `pyproject.toml`의 package-data가 빠지면 Docker(`--no-editable`) 이미지에서 파일을 못 찾는다.
- `install_observation_mask()`는 이미 Langfuse client가 있으면 resource manager의 `mask` 속성을 합성한다.
  langfuse 버전(현재 `==4.14.2`)을 올리면 `tests/adapters/llm/test_langfuse_masking.py`를 먼저 돌린다.
- 수락 영수증 복구(`_recover_admission_receipt`)로 이어진 생성은 관찰 없이 돈다(의도적).
- 되돌리기: 이 커밋을 revert하면 된다. 스키마·콘텐츠 변경이 없고, 관찰이 없을 때 wire는 원래와 같다.
