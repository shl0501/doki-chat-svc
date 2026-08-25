# 2026-08-25 반복 라이브 원자료

- `wang_repeat_gate.py` + `wang-repeat-results-20260825.json` — 왕다경 r2 비완전 축 4개 × 3회
- `moon_canonical_repeat.py` + `moon-canonical-repeat-20260825-v2.json` — 문해원 정본 트리 friendly 3회
  (`-20260825.json`은 finalize 이중 호출 결함이 있던 1차 실행 기록 — 대사 8턴은 유효)
- 판정 정본: `outputs/wang-moon-repeat-live-20260825.md`

## overlay 재구성 (커밋 제외 대상)

`overlay-fm`/`overlay-fl`은 정본 `data/` 전체 복사 위에 왕다경 r2 후보 체인을 얹은
트리라 커밋하지 않는다. 재구성:

1. `cp -R data overlay-fm && cp -R data overlay-fl`
2. `docs/character-authoring/wang-dagyeong-r2-candidate/`에서 복사:
   - overlay-fm: `chapter_definitions/wang-first-meeting-night-store-v10.json`,
     `chapters/wang-first-meeting-night-store-context-r2.json`,
     `split_prompt_bundles/wang-first-meeting-night-store-r9.json`,
     `prompt_frames/split-frame-r5-v7.json`(후보판),
     `relationship_profiles/wang-dagyeong-first-meeting-night-store-r2.json`
   - overlay-fl: `chapter_definitions/wang-some-date-pojang-v6.json`(후보판),
     `chapters/wang-some-date-pojang-context-r2.json`,
     `split_prompt_bundles/wang-some-date-pojang-r5.json`(후보판),
     `prompt_frames/split-frame-r5-v7.json`(후보판),
     `relationship_profiles/wang-dagyeong-some-date-pojang-r2.json`
3. quest 수정: 두 overlay의 `quests/wang-dagyeong-quest-v8.json`에서
   `personaRevision`을 `wang-dagyeong-r2`로, FM은 첫만남 바인딩을 v10/r2로,
   FL은 chapters를 포장마차 v6/r2 하나로 교체(챕터 3 직접 시작을 위한 잠금 해제).
