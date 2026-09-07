# Assembled Prompt Omits Content Revision

- 날짜: 2026-09-03
- 상태: 구현 완료(frame v12; 2026-09-07 인덱스 감사).

## 문제

서빙 중인 프레임 v11은 모델 입력 헤더에 콘텐츠 revision을 넣는다.

`[FIXED_PERSONA_R5: 이서연 / lee-seoyeon-r6]`
`[CURRENT_CHAPTER_RELATIONSHIP_PROFILE: lee-seoyeon-first-meeting-cafe-r2]`

revision은 포인터·DB·로더가 어떤 저작 판을 고를지 정하는 키다. 조립이 끝난 프롬프트에는 들어갈 이유가 없다.

## 결정

1. 조립된 writer/opening/assessment/final 와이어에서 persona revision과 relationship profile revision을 제거한다.
2. 구역 라벨 `[FIXED_PERSONA_R5: {display_name}]`와 `[CURRENT_CHAPTER_RELATIONSHIP_PROFILE]`은 남긴다. 다른 지시가 이 블록을 이름으로 가리킨다.
3. `persona_id`, `profile_id`, `chapter_id`, `scene_key`는 이번 범위 밖이다. 엔진 키 정리는 후속 작업이다.
4. v10 이하와 `DEFAULT_CHARACTER_CONTEXT_FRAME`은 바이트 호환을 위해 revision 헤더를 유지한다. 활성 서빙만 새 프레임 revision으로 옮긴다.
5. 프레임 JSON은 불변이므로 v11을 제자리에서 고치지 않고 `split-frame-r5-v12`를 만든다.

## 완료 조건

- 활성 다섯 퀘스트의 대화·오프닝 와이어에 persona.revision, profile.revision 문자열이 없다.
- 기본 프레임(v9 이하 경로)의 렌더 출력은 기존처럼 revision을 포함한다.
- 활성 pointer가 프레임 v12를 가리킨다.
- served-wire 픽스처가 재동결되고 관련 pytest가 통과한다.
