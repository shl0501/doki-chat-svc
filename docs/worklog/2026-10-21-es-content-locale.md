# 2026-10-21 스페인어(es) 콘텐츠 locale 추가

## 무엇을 바꿨나

활성 캐릭터 5명(이서연·이하은·한소민·박세라·서지안)의 콘텐츠를 스페인어로 번역해 es locale을 열었다.
캐릭터마다 게이트 챕터 3개와 영상통화 챕터 1개가 들어간다. 커밋 해시는 이 파일과 같은 커밋 `feat/es-content-locale`이다.

- 새 파일 101개를 `<base>-es-v1`과 `-es-r1` 이름으로 만들었다.
  - quest 5, persona 5, relationship_profile 20, chapter_definition 20, chapter_asset 30, split_prompt_bundle 20
  - prompt_frame 1개: `split-frame-r5-es-v1`
- `data/pointers/content-pointers-v2.json`: es ACTIVE quest 5개를 넣었다.
- `SUPPORTED_CONTENT_LOCALES`에 `"es"`를 넣었다.
- 다음 코드에 es 문구를 넣었다.
  - 오프닝 폴백(`run_support.py`)
  - 안전 차단 대사(`safety.py`)
  - `ASIDE_CUES`(`dialogue.py`)
  - 관찰 반응 템플릿(`observation.py`)
- 관찰 계약(`observation_contract_v1.json`과 테스트 fixture)에 es 문구 133개를 넣었다.
- `served-wire.json`에는 해시 20줄을 추가만 했다. 기존 해시는 바뀌지 않았다.
- `test_poc_api_app.py`의 locale 거절 메시지 기대값에 `es`를 추가했다.

## 왜

- **반영 경로**: hi 때와 같은 경로로 넣었다. 번역 pack을 `content_release bump --locale es --localized-pack <pack> --write`로 반영했다. 파일을 손으로 쓰지 않았으므로 UID와 해시는 도구가 맞춘다.
- **새 UID 없음**: es 사본은 기존 캐릭터·챕터 UID를 그대로 공유한다. 따라서 api-svc에서 새로 발급받을 것이 없다.
- **번역하지 않은 부분**: assessor 계약과 `runtime` 블록은 en과 같은 원문(한국어)을 그대로 두었다. 발행 게이트가 이 부분은 언어 사이에 같아야 한다고 요구한다.
- **대우법(말투)**:
  - `POLITE`는 usted, `CASUAL`은 tú를 쓴다.
  - `FLEXIBLE`은 usted로 시작해 profile이 정한 조건에서 tú로 넘어간다.
  - 캐릭터는 여성형으로 쓰고, 사용자는 성별을 정하지 않은 표현으로 쓴다.

## 지금 진행 중인 것

- 발행(Backoffice promotion)은 아직 하지 않았다. chat-svc를 배포한 뒤 hi 때 runbook(`hindi-content-promotion.md`)과 같은 절차로 언어 하나의 전체 bundle을 promotion한다.
- es 목소리는 voice-svc에 `1-es`(`8a031084-789d-4914-8923-1b0714f79a1f`)로 등록·배포되었다.
  - api-svc `character_voice_language` 매핑은 CloudShell로 넣을 예정이다.
  - 매핑이 들어가기 전까지 es 통화는 `409 VOICE_LANGUAGE_UNAVAILABLE`로 거절된다.
- PG 게이트는 디스크가 부족해 돌리지 않았다. CI 결과를 확인해야 한다.

## 다음 세션이 알아야 할 것

- **관찰 계약 원본**: `observation_contract_v1.json`은 외부 `ondevice-observation-handoff` 계약을 그대로 복사해 둔(vendored) 사본이다.
  - 원본 계약에도 es 항목을 넣어야 다음 동기화 때 사라지지 않는다.
  - 테스트는 지원 locale마다 이 계약에 문구가 있어야 한다고 요구한다. 그래서 es 문구가 사라지면 테스트가 깨진다.
- **서지안 ko 설정 불일치**: 활성 ko persona가 en과 다른 설정이다(ko는 옆집 배우 지망생). es는 en을 기준으로 번역했으므로 어느 설정이 맞는지 확인이 필요하다.
- **되돌리는 법**: 이 커밋을 revert하면 된다. promotion 전이라 DB에는 아무것도 남지 않았다.
- **새 locale을 추가할 때 같이 고칠 곳**: `SUPPORTED_CONTENT_LOCALES`, 관찰 계약, `test_poc_api_app.py`의 거절 메시지 기대값, 위 코드 문구 네 곳이다.
