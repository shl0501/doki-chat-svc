# 프롬프트 저작 가이드 (외부 협업자용)

- 작성일: 2026-08-19 · 근거: `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`
- 대상: 코드를 고치지 않고 `data/` JSON revision과 PR만으로 서빙 프롬프트를 바꾸는 협업자.

> 캐릭터 정보의 계층·Relationship Delta·Writer 섹션 소유권과 평가 기준은
> [연구 근거 기반 Persona/Writer 내부 권고 표준 v1](../character-authoring/research-grounded-persona-writer-standard-v1.md)을 참고한다.
> 이 가이드의 revision·publish·배포 절차와 충돌하면 이 가이드와 코드 정본이 우선한다.

## 1. 무엇이 어디에 있나

| 바꾸고 싶은 것 | 파일 | kind |
|---|---|---|
| 작가 프레임("played by you")·구어체 규범·loop rules·boundary·priority·output contract·repair·최종 행동 대필(ghostwriter)·**공유 reason code 설명**(`assessment.reasonSemantics`) | `data/prompt_frames/split-frame-*.json` | `prompt_frame` (활성 챕터 공용, pointer 없음) |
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

`prompt_frame`은 활성 챕터가 공유하는 단일 파일이다 — frame의 한 문장을 고치면 그 문장을 쓰는
모든 챕터가 함께 바뀐다(§2의 `bump --frame`이 영향받는 번들을 전부 재발급한다). 번들은
챕터별 계약(what)만 갖고, 문체·구조(how)는 frame이 갖는다.

assessor 프롬프트의 세 조각은 이렇게 나뉜다:

- **공유 reason code 설명**(FLIRTATIOUS_TENSION의 성립 조건, SINCERE_COMPLIMENT와
  GENERIC_COMPLIMENT의 구분, 겹침 축 선택 규칙 등)은 `prompt_frame`의
  `assessment.reasonSemantics`에 있다. 활성 챕터 공용이므로 한 곳만 고친다.
- **축·최대 크기 표**는 저작 대상이 아니다 — 코드가 `[REASON_AXIS_MATRIX]`로 렌더한다.
- **장면 로컬 규칙**(그 챕터에서만 무변화인 운영 질문, 그 챕터의 topic 사건 등)만 번들
  `assessment.contract`에 남는다. 공유 문장을 번들에 다시 적으면 서빙 wire에 같은 불릿이
  두 번 실린다.

## 2. 절차

1. 기존 파일을 **복사**해 새 revision 파일을 만든다(`-v4` → `-v5`). 기존 파일은 절대 고치지
   않는다 — 이미 발행된 revision의 내용을 고치면 `publish`가 전체 중단한다.
2. 새 저작은 backoffice의 Draft 생성→validate→submit→approve→promotion 경로로 반입한다.
   `character-quest-v4` 초안·스키마는 미완성 상태를 표현하기 위해 trailing `FREE_CHAT`이 없는
   편성을 일시적으로 표현할 수 있다. 다만 활성화할 때는 앞의 세 항목이 진행 `CHAPTER`이어야
   하고, 그 뒤에 1개 이상의 `FREE_CHAT`이 4번부터 중간 누락 없이 연속해야 한다.
   모든 FREE_CHAT은 api-svc의 1급 `character_chapter` 원장 행으로 저장된다.
3. 로컬 검토에서는 `pack-validate`와 `scripts/gate_serving.sh`를 돌린다. 스냅샷 테스트(`tests/test_served_wire_snapshot.py`)가
   실패하면 wire가 실제로 바뀌었다는 뜻이다(의도한 변경이면 정상) — `uv run python
   scripts/freeze_served_wire.py`로 `tests/fixtures/prompt_hashes/served-wire.json`을
   재생성하고 게이트를 다시 돌린다.
4. PR에는 새 immutable revision과 의도한 active pointer·served-wire fixture 변경만 넣는다.
5. 이번 구조 전환은 hard cutoff다. 콘텐츠 DB를 새 스키마와 현재 ACTIVE release로 다시 만들며,
   v1 fallback이나 구 run 재개 호환을 chat-svc에 추가하지 않는다. 과거 재현·감사는 admin이
   보관한 승인 아티팩트와 release 기록에서 담당한다.

## 3. PR 규칙

- 이미 발행된 revision은 고치지 않는다. 변경은 새 persona/profile/bundle/definition/quest revision으로 만든다.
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

## 5. 박세라 r5 방식의 완료 기준

1. persona 첫 self-story가 주고 싶은 것, 거절 해석, 반복 방어, 전환 감정을 하나의 핵심 긴장으로 잇는다.
2. 모든 loop가 trigger가 아닌 명시적 경계를 적고 appraisal·approach·defense·flip을 감정 규칙으로 쓴다.
3. persona는 개인어만 소유하고 profile이 청자 대우법을 소유한다.
4. profile의 첫 entry posture는 chapter asset의 현재 장면 사실에서 나온 상태값이다.
5. disclosure ceiling은 공개 시점·순서·공개 직후의 aftercare를 함께 규정한다.
6. 메인 dialogue는 1~4문장, 120~250자 목표, 400자 절대 상한과 한 번에 하나의 주 반응을 요구한다.
7. assessor bundle은 `[REASON_CODE_SPLIT]`에 장면별 긍정/부정 쌍을 적고 공통 정의보다 우선한다고 선언한다.
8. 정적 검증 뒤 실제 provider에서 캐릭터별 메인 여정을 두 번 연속 통과한다. FREE_CHAT이 있으면 모든 배경을 검증한다.
