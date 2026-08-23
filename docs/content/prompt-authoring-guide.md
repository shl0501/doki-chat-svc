# 프롬프트 저작 가이드 (외부 협업자용)

- 작성일: 2026-08-19 · 근거: `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`
- 대상: 코드를 고치지 않고 `data/` JSON revision과 PR만으로 서빙 프롬프트를 바꾸는 협업자.

> 캐릭터 정보의 계층·Relationship Delta·Writer 섹션 소유권과 평가 기준은
> [연구 근거 기반 Persona/Writer 내부 권고 표준 v1](../character-authoring/research-grounded-persona-writer-standard-v1.md)을 참고한다.
> 이 가이드의 revision·publish·배포 절차와 충돌하면 이 가이드와 코드 정본이 우선한다.

## 1. 무엇이 어디에 있나

| 바꾸고 싶은 것 | 파일 | kind |
|---|---|---|
| 작가 프레임("played by you")·구어체 규범·loop rules·boundary·priority·output contract·repair·최종 행동 대필(ghostwriter)·**공유 reason code 설명**(`assessment.reasonSemantics`) | `data/prompt_frames/split-frame-*.json` | `prompt_frame` (6챕터 공용, pointer 없음) |
| 챕터별 dialogue/assessment/final 계약, final 응답 문맥, beat 지시 | `data/split_prompt_bundles/*.json` | `split_prompt_bundle` (v2, `frameRevision`으로 frame 참조) |
| 캐릭터 정본 | `data/personas/*-r5.json` | `persona` |
| 챕터별 관계 프로필(말투·개방 상한) | `data/relationship_profiles/*.json` | `relationship_profile` |
| 장면 사실·작품 후보 | `data/chapters/*.json` | `chapter_asset` |
| 소개팅/우연 문맥 문장, 게이트, 표시 메타 | `data/chapter_definitions/*.json` | `chapter_definition` |

코드에 남는 것(고치려면 개발자):

- 섹션 라벨과 메시지 순서(`[FIXED_PERSONA_R5]`, `[PAST_CHAPTER_START/END]`, `[CURRENT_BEAT / WRITE_CURRENT_TURN]` 등 — 가변 내용을 감싸는 헤더 자체).
- `[REASON_AXIS_MATRIX]`의 행(엔진 규칙표 `RelationshipRuleSet`에서 파생 — validator와 같은 표를 보여주는 것이 목적이라 코드가 정본이다). 이 행렬이 축·최대 크기의 **유일한** 목록이다 — 번들이나 frame에 같은 표를 문장으로 다시 적지 않는다.
- 응답 JSON 스키마(`domain/chapter_output_contracts.py`).
- 아래 §4의 가드·라우터 어휘(대사를 막거나 최종 제안을 라우팅하는 정규식).

`prompt_frame`은 6개 챕터가 공유하는 단일 파일이다 — frame의 한 문장을 고치면 그 문장을 쓰는
모든 챕터가 함께 바뀐다(§2의 `bump --frame`이 영향받는 번들을 전부 재발급한다). 번들은
챕터별 계약(what)만 갖고, 문체·구조(how)는 frame이 갖는다.

assessor 프롬프트의 세 조각은 이렇게 나뉜다:

- **공유 reason code 설명**(FLIRTATIOUS_TENSION의 성립 조건, SINCERE_COMPLIMENT와
  GENERIC_COMPLIMENT의 구분, 겹침 축 선택 규칙 등)은 `prompt_frame`의
  `assessment.reasonSemantics`에 있다. 6챕터 공용이므로 한 곳만 고친다.
- **축·최대 크기 표**는 저작 대상이 아니다 — 코드가 `[REASON_AXIS_MATRIX]`로 렌더한다.
- **장면 로컬 규칙**(그 챕터에서만 무변화인 운영 질문, 그 챕터의 topic 사건 등)만 번들
  `assessment.contract`에 남는다. 공유 문장을 번들에 다시 적으면 서빙 wire에 같은 불릿이
  두 번 실린다.

## 2. 절차

1. 기존 파일을 **복사**해 새 revision 파일을 만든다(`-v4` → `-v5`). 기존 파일은 절대 고치지
   않는다 — 이미 발행된 revision의 내용을 고치면 `publish`가 전체 중단한다.
2. `uv run relationship-quest-content bump --data-dir data --bundle FIRST_MEETING_CAFE=first-meeting-generic-r5-v5`
   (frame을 바꿨으면 `--frame split-frame-r5-v2`)로 dry-run 계획을 확인한 뒤 `--write`를 붙여
   실행한다. `bump`는 챕터 위의 `chapter_definition`·`quest`·pointer까지 자동으로 다음
   revision으로 재발급한다 — quest·pointer·chapter_definition을 손으로 만들지 않는다.
3. `scripts/gate_serving.sh`를 돌린다. 스냅샷 테스트(`tests/test_served_wire_snapshot.py`)가
   실패하면 wire가 실제로 바뀌었다는 뜻이다(의도한 변경이면 정상) — `uv run python
   scripts/freeze_served_wire.py`로 `tests/fixtures/prompt_hashes/served-wire.json`을
   재생성하고 게이트를 다시 돌린다.
4. PR을 올린다: 새 revision 파일 + `bump` 산출물(챕터 정의·quest·pointer 갱신) + 스냅샷
   fixture diff. **1 PR = 1 bump**.
5. 머지 후 담당자가 배포한다. 순서는 `alembic upgrade head` → `uv run
   relationship-quest-content publish --data-dir data` → 코드 배포/재시작이다. 통상 릴리스는
   반영 범위가 카탈로그 응답과 이후 새로 만들어지는 run뿐이라 이 순서가 문제되지 않는다 —
   이미 ACTIVE/RESOLVING인 run은 자신이 pin한 이전 revision을 계속 쓴다.

   **이 브랜치(프롬프트·코드 분리)의 첫 배포는 예외다.** publish와 코드 배포 사이에 피할 수
   없는 짧은 창이 생긴다 — publish 직후·코드 배포 전에는 구 코드가 pointer-현행 quest(번들이
   `split-prompt-bundle-v2`)를 파싱하지 못해 `GET /v1/characters`가 실패하고, 코드 배포
   직후·publish 전에는 새 코드가 아직 발행되지 않은 `prompt_frame`을 참조해 모든 run
   rehydration이 "unknown revision"으로 실패한다. 이 첫 릴리스는 `alembic upgrade head` →
   `publish` → 코드 배포/재시작을 최대한 붙여 실행하되, 창을 완전히 없앨 수는 없다는 점을
   배포 담당자가 알고 있어야 한다. **publish 이후의 코드 롤백은 안전하지 않다** — 구 코드로
   되돌리려면 먼저 pointer를 이전 revision으로 되돌리는 재-publish가 선행돼야 한다.

## 3. PR 규칙

- quest·pointer·chapter_definition은 손으로 만들지 않는다 — `bump`가 만든다.
- 번들의 `promptVersion` 문자열은 본문이 바뀌면 함께 올린다(한 이름 = 한 wire). 누가 올리는지는
  경로마다 다르다 — `bump --frame`은 frame 변경이 세 역할(dialogue/assessment/finalDialogue)
  wire를 모두 바꾸므로 CLI가 세 `promptVersion`을 자동으로 다음 revision으로 민다
  (assessor의 `[TURN_ASSESSOR: ...]` 헤더도 같이 갱신). frame 변경이 그 챕터 wire에 영향이
  없다고 **입증 가능**할 때만 `--keep-prompt-versions`로 이를 끈다. `bump --bundle`은 저작자가
  이미 만든 번들을 그대로 연결하므로 이 자동 갱신을 하지 않는다 — 저작자가 직접 올린다.
- assessor 계약에 reason code를 더하거나 빼는 것은 코드 변경(`RelationshipRuleSet`·응답
  스키마)이 필요하다 — 개발자에게 넘긴다. 번들 `assessment.contract`에는 reason code 목록을
  나열하지 않는다 — `[REASON_AXIS_MATRIX]`가 규칙표에서 파생되므로 계약이 코드를 빠뜨렸는지
  검사하지 않는다. 코드 설명이 필요하면 frame의 `assessment.reasonSemantics`에 쓴다.
- Langfuse UI에서 프롬프트를 고쳐도 서빙에는 반영되지 않는다 — mirror는 repo → Langfuse
  단방향이고 평가 전용이다.
- 문구 변경은 wire 변경이므로 Golden smoke(개발자 실행)를 동반한다. 가드가 새 문체를
  막는지는 게이트가 아니라 live에서만 드러난다.

## 4. 대사를 막거나 라우팅하는 어휘 (코드)

| 어디 | 무엇 | 역할 |
|---|---|---|
| `domain/chapter_output_contracts.py:171-179` (`_FUTURE`/`_TOGETHER`/`_DATE_ACTIVITY`/`_INVITATION`) | 미래·동반·활동·초대 토큰 → 캐릭터 선제 제안 차단(ch1), ch2+는 `future_signal_required`로 미래 신호 조건부 | dialogue guard/repair |
| `domain/chapter_output_contracts.py:180-196` (`_ACCEPTANCE`/`_DEFER`/`_DECLINE`/`_STRONG_DECLINE`) | 수락/보류/거절 토큰 → final act와 대사 모순 검사 | final guard |
| `domain/chapter_output_contracts.py:197` (`_SHOW_BEGINS_EXPRESSION`) | 시작 표현 → `SHOW_BEGINS` beat guard | ch2 dialogue |
| `domain/turn_proposal_validation.py:170-186` (`_INTERNAL_LEAKAGE`/`_SCENE_ESCAPE`/`_CASUAL_KOREAN_ENDING`) | 내부 수치·규칙 누설, 장면 이탈, 반말 어미(43개) | 모든 대사 |
| `domain/chapter/proposal_router.py` | 챕터 1 최종 제안(뮤지컬 애프터) 라우팅 regex | 라우터 |
| `domain/chapter/mutual_interest_router.py` | 챕터 2 상호 호감 확인 라우팅 regex | 라우터 |
| `domain/chapter/confess_router.py` | 챕터 3 고백 라우팅 regex | 라우터 |

"프롬프트로 대사 스타일을 바꾸면 이 표를 먼저 본다" — 새 어투가 위 정규식이 기대하는 토큰과
어긋나면 writer는 스키마상 유효한 JSON을 내도 guard가 repair를 걸거나 reject한다. 이 표의
정규식 자체를 넓히거나 좁히는 것은 코드 변경이며, 회귀 fixture(Golden)를 동반해야 한다.
