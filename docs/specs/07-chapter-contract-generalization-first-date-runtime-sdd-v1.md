# Chapter Contract Generalization · First-Date Runtime SDD v1

- 문서 상태: Draft v1.1 — 2026-08-16 hex 패키지 정렬 반영(식별자·경로 현행화, 설계 의미 불변)
- 기준일: 2026-08-05
- 개정: 2026-08-16 — `SplitChapterRuntime→ChapterRuntime`, `application/split_runtime.py→chapter_runtime.py`,
  `domain/split_contracts.py→chapter_output_contracts.py`, `load_chapter_assets`는 `adapters/content/`,
  persona 파서/파일 로더 분리(`PersonaParser` / `adapters/content/local_registries.py`). 대응표는
  `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.19
- 대상 단계: Core Proof runtime v2 — 챕터 계약 일반화 + `FIRST_DATE_MUSICAL`(챕터 2) 로컬 runtime
- 선행 문서: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md` Draft v1.6
  (챕터 1 `FIRST_MEETING_CAFE` 정본, 아래 결정은 챕터 1의 의미를 바꾸지 않는다)

## 1. 목적

SDD 06은 첫 만남 챕터 하나만 알았다. `FinalSettlementJudge`, `FinalProposalRouter`,
`SplitPromptCompiler`는 모두 `FIRST_MEETING_CAFE`의 값을 코드에 직접 박아 두었다. PRD
Draft v0.18이 확정한 "챕터 계약 공통 골격(7-슬롯)"과 "챕터 2·3 초기 계약"을 구현하려면 이
하드코딩을 챕터 데이터로 일반화해야 한다.

이번 SDD는 두 가지를 함께 다룬다.

1. 챕터 1의 정산·라우팅·게이트 값을 **의미 등가**로 유지한 채, 챕터별 특수 로직 대신
   `ChapterContract` 슬롯을 채우는 것으로 새 챕터를 정의할 수 있게 일반화한다.
2. 그 골격의 첫 실제 사용처로 `FIRST_DATE_MUSICAL`(챕터 2, `ACQUAINTANCE → FLIRTING`)을
   provider 호출 없는 stub adapter 기준으로 로컬 실행 가능한 상태까지 구현한다.

핵심 제품 계약은 다음과 같다.

> 모든 메인 챕터는 같은 7개 슬롯의 인스턴스다. 새 챕터와 새 캐릭터는 골격 밖의 챕터별
> 특수 로직을 만들지 않고 슬롯을 채우는 것으로 정의한다.

live provider 호출, Langfuse mirror, Golden 승격은 이 SDD의 범위 밖이며 별도 승인된
Phase D에서 수행한다(§12·§13). 이번 구현은 `docs/superpowers/specs/2026-08-05-ch2-runtime-generalization-design.md`(사용자 승인 설계)를 그대로 따른다.

## 2. 확정 결정

| 항목 | 결정 |
|---|---|
| 챕터 계약 일반화 | PRD의 7-슬롯을 `ChapterContract`(+`GateTable`/`PhaseGate`/`BeatDefinition`/`TerminalActionType`) 필드로 코드화하고, `first_meeting_contract()`/`first_date_contract()`로 챕터별 인스턴스를 만든다. 골격 밖 챕터별 분기(if-chapter-id)는 만들지 않는다. |
| 정산 인터프리터 전환 | 챕터 1 전용이던 `FinalSettlementJudge`를 `contract.gate_table`을 순회하는 `ChapterSettlementJudge`로 바꾼다. 기존 `FinalSettlementJudge`는 `first_meeting_contract()`를 미리 바인딩한 호환 래퍼로 남겨 기존 호출부·테스트를 그대로 둔다. |
| 라우터 일반화 | `TerminalActionRouter` Protocol + `ROUTER_REGISTRY: dict[TerminalActionType, TerminalActionRouter]` + `router_for(action)`으로 터미널 액션 타입별 라우터를 등록한다. `FinalProposalRouter`(챕터 1)와 `MutualInterestConfirmRouter`(챕터 2)는 서로 다른 라우터 인스턴스다. |
| persona 스키마 일반화 | `PersonaSpec`을 ByStage 단일 스키마로 재구조화한다 — `relationship_expression_common`+`relationship_expression_by_stage`, `reaction_rules`+`reaction_rules_by_stage` 2종의 동적 전환 영역만 둔다. `conversationDrivers`는 정적으로 유지한다(화제 시의성은 챕터 템플릿 장면 정본이 공급). |
| 성격 불변 규범 | ByStage 영역은 캐릭터 성격을 재정의할 수 없다 — 노출 범위·표현 강도·거리만 기술한다. 이 규범은 저작 규범이며 코드로 강제하지 않는다(리뷰가 집행). |
| 시작 관계 정본 소유 | 챕터 템플릿(`ChapterPromptAssets.relationship_canon`)이 소유하고 scene contract에 렌더한다. 챕터 1의 `MeetingContext`가 이 슬롯의 챕터 1 인스턴스이며, 챕터 1 자산 파일의 `relationshipCanon`은 그대로 빈 배열로 둔다. 챕터 2는 canon 사실 2건을 자산 JSON에 직접 저작한다. |
| 단일 스키마 재구조화 | persona 파서 `PersonaParser`(`domain/prompting/registry.py`; 파일 로더 `LocalPersonaRegistry`는 `adapters/content/local_registries.py`)는 r1~r3의 평평한 필드셋(`_FIELDS_V1`~`_FIELDS_V3`, `relationshipExpressionPolicy`)을 레거시 자산 호환용으로 계속 허용하지만, split runtime이 실제로 로드하는 유일한 persona는 r4(`_FIELDS_V4`) 하나다(§5, §13). |
| Golden re-pin | `core-split-chapter-golden-v5.3.0` — v5.2.0과 시나리오(`scenarios.jsonl`) 동일, manifest의 `personaRevision=han-seoyun-musical-r4`·`chapterTemplateVersion=first-meeting-cafe-context-v2`만 갱신한다. v5.2.0 이하는 r3 시대 기록으로 불변 보존한다. |

## 3. `ChapterContract` · `GateTable` · 정산 인터프리터

`src/relationship_quest_chat/domain/chapter/contract.py`가 PRD의 7-슬롯을 다음과 같이
코드화한다.

| PRD 슬롯 | `ChapterContract` 필드 | 챕터 1 값 | 챕터 2 값 |
|---|---|---|---|
| ① 장면 정본 | `scene_key`, `entry_stage`, `starting_relationship_canon`(+ `ChapterPromptAssets.scene_facts`/`relationship_canon`) | `CAFE_FIRST_MEETING` / `STRANGER` / `()` | `MUSICAL_VENUE_FIRST_DATE` / `ACQUAINTANCE` / 자산 canon 2건 |
| ② 대사 정책 | `dialogue_policy_id`(§7의 service contract·turn block 선택 키) | `first-meeting-v1` | `first-date-v1` |
| ③ 고정 beat | `beats: tuple[BeatDefinition, ...]` | `()` | `(BeatDefinition("SHOW_BEGINS", trigger_response_no=5, selection_window_last_turn=4),)` |
| ④ prerequisite 이벤트 | `gate_table.prerequisite_kind`/`prerequisite_activity`/`fail_prerequisite_code` | `PREFERENCE_DISCLOSED` + `MUSICAL` | `AFFECTION_DISCLOSED` + `None`(kind-only 매칭) |
| ⑤ 터미널 액션 | `terminal_action: TerminalActionType` + `router_registry.ROUTER_REGISTRY[terminal_action]` | `USER_PROPOSE_ACTIVITY` | `USER_CONFIRM_MUTUAL_INTEREST` |
| ⑥ 정산 게이트 | `gate_table`(`GateTable` 전체 — blocker, 선택적 `phase_gate`, prerequisite, `min_positive_meaningful`/`min_distinct_reasons`, `pass_codes`/`pass_act`) | `phase_gate=None` | `phase_gate=PhaseGate(max_proposal_turn=5, failure_reason_code="FAIL_BEFORE_SHOW")` |
| ⑦ 전이 | `target_stage`, `next_chapter_id`, `completion_events` | `ACQUAINTANCE` / `FIRST_DATE_MUSICAL` | `FLIRTING` / `SOME_DATE_EVENING_WALK` |

`settlement_rule_set_version`·`metric_catalog_version`은 7-슬롯 밖의 버전 고정 필드로
유지된다. `objective_activity: ObjectiveActivity | None` 필드는 원래 설계의 7-슬롯에는
없었지만, `complete()`를 챕터 중립으로 만드는 과정에서 추가됐다(§10) — 챕터 1처럼
`ObjectiveEventLedger`로 활동을 협상하는 챕터는 `ObjectiveActivity.MUSICAL`을, 챕터
2처럼 협상할 활동이 없는 챕터(상호 호감 확인)는 `None`을 채운다.

`ChapterSettlementJudge.decide`(`domain/chapter/settlement.py`)는 `contract.gate_table`을
다음 순서로 해석하는 순수 인터프리터다. 챕터 식별 로직은 이 클래스 안에 전혀 없다.

```text
1. blockers = state.blockers ∩ gate.terminal_blockers  → FAIL, act=(proposal 있으면 DECLINE)
2. not proposal_present                                 → FAIL, act=None
3. gate.phase_gate and proposal_turn <= max_proposal_turn → FAIL, act=DEFER
4. prerequisite 미충족(kind[+activity]로 topic_ledger 조회) → FAIL, act=DECLINE
5. positive_records < min_positive_meaningful
   OR distinct_positive_reasons < min_distinct_reasons     → FAIL, act=DEFER
6. 그 외                                                    → PASS, act=gate.pass_act
```

`FinalSettlementJudge`(`settlement.py`)는 `first_meeting_contract()`를 클래스 속성으로
미리 바인딩해 `ChapterSettlementJudge`에 위임하는 호환 래퍼로 재작성됐다. 레거시
`template=` 키워드는 받아서 버리고(`del template`), `terminal_blockers`/`minimum_*` 클래스
속성은 계속 노출해 기존 챕터 1 테스트가 무수정으로 통과한다. 모듈 상수
`FINAL_SETTLEMENT_RULE_SET_VERSION`/`FINAL_SETTLEMENT_METRIC_CATALOG_VERSION`은
`first_meeting_contract()`의 값과 테스트로 동기화되는 레거시 사본이며, 정본은 항상
contract 쪽 필드다.

## 4. 라우터 레지스트리

`src/relationship_quest_chat/domain/chapter/router_registry.py`는 최소 Protocol이다.

```python
class TerminalActionRouter(Protocol):
    version: str
    def route(self, user_message: str) -> ProposalRouteDecision: ...

ROUTER_REGISTRY: dict[TerminalActionType, TerminalActionRouter] = {
    TerminalActionType.USER_PROPOSE_ACTIVITY: FinalProposalRouter(),
    TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST: MutualInterestConfirmRouter(),
}
```

`router_for(action)`은 미등록 타입에 `KeyError`를 낸다(의도적 — 새 챕터는 라우터를 반드시
등록해야 한다).

`MutualInterestConfirmRouter`(`domain/chapter/mutual_interest_router.py`,
`MUTUAL_INTEREST_ROUTER_VERSION = "first-date-confirm-router-v1"`)는 `FinalProposalRouter`와
같은 철학(false positive 억제 우선의 고정밀 v1, provider 호출 없음)을 챕터 2의 터미널
액션에 적용한다. 세 정규식이 **모두** 한 발화에 있어야 `FINAL_PROPOSAL`이다.

```text
_AFFECTION     상대를 향한 현재형 명시적 호감(좋아요/좋아졌/마음이 가요/설레/확실해졌 등)
_PROGRESS      관계 진전 의사(더 자주/앞으로/계속 보고/또 만나요/볼래요 등)
_ABOUT_PARTNER 대상이 캐릭터 자신임(서윤/당신/너랑/같이 있으면 등)
```

`tests/test_mutual_interest_router.py`는 `core-first-date-golden-v0.1.0` 데이터셋에서
직접 로드한 fixture로 이 라우터를 검증한다 — PASS 6개 + FAIL 5개(15턴 무제안
시나리오 제외)의 터미널 발화 11개 전부가 `FINAL_PROPOSAL`로 라우팅되고, 12개 시나리오의
나머지 비터미널 턴(약 119개) 전부가 `NORMAL_CHAT`으로 남는다(0 false positive, 전수
검증). 최초 구현은 `hostility_fail_11`("마음 가는 것 같아요")과
`no_affection_fail_12`("마음 있어요")를 놓쳤고("이" 조사 생략·다른 어미), 리뷰 fix
round에서 `_AFFECTION` 정규식을 확장해 11/11을 달성했다(§13에 이 recall 확장의 한계를
남긴다).

## 5. Persona r4 ByStage 스키마와 렌더 규칙

`domain/prompting/models.py`의 `PersonaSpec`은 다음 필드로 재구조화됐다.

```text
relationship_expression_common: tuple[str, ...]
relationship_expression_by_stage: tuple[tuple[str, tuple[str, ...]], ...]
reaction_rules: tuple[ReactionRule, ...]                      # 공통
reaction_rules_by_stage: tuple[tuple[str, tuple[ReactionRule, ...]], ...]
speech_level_by_stage: tuple[tuple[str, SpeechLevel], ...]     # 기존 유지
```

`render_persona(persona, *, stage, frame_version=...)`(`domain/prompting/frames.py`)는
공통 항목 뒤에 `stage`에 해당하는 by-stage 항목을 이어 붙여 렌더한다
(`_merge_stage_items`). by-stage 맵이 비어 있지 않은데 요청한 `stage` 키가 없으면
`ValueError`로 fail-fast한다 — 단, 맵 자체가 비어 있으면(레거시 r1~r3 자산) 검증 없이
공통 항목만 렌더해 하위 호환을 유지한다. `SplitPromptCompiler`의 세 `compile_*` 메서드는
모두 `stage=contract.entry_stage.value`를 넘긴다(챕터 1의 하드코딩된 `"STRANGER"`
제거, A4).

`data/personas/han-seoyun-musical-r4.json`은 `revision=han-seoyun-musical-r4`로 다음을
저작했다.

- STRANGER/ACQUAINTANCE 내용은 r3의 **의미 보존 재배치**다(새 의미 추가 없음). 예:
  "첫 만남에서는 자연스러운 존댓말을 쓴다"는 `voiceSpec`에서 `speechLevelByStage`/
  `relationshipExpressionByStage.STRANGER`로 옮겨졌고, "고정된 카페를 벗어나는 장소
  이동" 항목은 `forbiddenShortcuts`에서 삭제돼 챕터 템플릿(`first-meeting-cafe-v2.json`
  의 `sceneFacts`)으로 이관됐다. 첫 만남 선제 제안 금지 문장도 persona가 아니라 챕터
  1 자산·서비스 계약·deterministic guard가 소유한다.
- 신규 저작은 챕터 2·3에 필요한 성분에 한정된다: `speechLevelByStage.FLIRTING`,
  `ACQUAINTANCE`/`FLIRTING`의 `relationshipExpressionByStage`·`reactionRulesByStage`
  (호감 수신 반응, 취약성 화제 반응), `latentConflicts` 2건 보강(챕터 3 재료).
- STRANGER의 `reactionRulesByStage`는 빈 목록이다 — 공통 `reactionRules`로 충분하다.

`core-split-chapter-golden-v5.3.0`(`data/evaluation/core-split-chapter-golden-v5.3.0/`)은
v5.2.0과 `scenarios.jsonl`이 동일하고 manifest의 `personaRevision`/`chapterTemplateVersion`
만 r4/v2로 갱신됐다. 이 dataset이 로드된다는 사실 자체가 r4 렌더가 스키마·wire 계약을
어기지 않았음을 증명하며, 실제 대사 품질 재검증은 Phase D의 live 몫이다(§12).

## 6. 챕터 템플릿 자산

`adapters/content/chapter_files.py`의 `load_chapter_assets(chapter_id)`(평가·테스트용 파일
로더 — 서빙은 `ContentDefinitionSource`로 같은 자산을 읽고, 순수 파서 `parse_chapter_assets`는
`domain/chapter/template_assets.py`에 있다)는 파일명이 아니라 각 JSON의 `chapterId` 필드로 조회한다 — 챕터별 자산 파일 버전 접미사가 달라도 하드코딩
없이 매치된다. `ChapterPromptAssets`(`chapter_asset_id`, `chapter_id`, `scene_facts`,
`relationship_canon`, `activity_candidates`)와 `ActivityCandidate`(`candidate_id`, `title`,
`canon`, `is_default`)는 정확히 4개 필드만 허용하는 strict JSON validator로 파싱된다.
`activity_candidates`가 비어 있지 않으면 `is_default=True`가 정확히 1개여야 한다
(`__post_init__`에서 검증).

```json
// data/chapters/first-meeting-cafe-v2.json — relationshipCanon은 빈 배열(챕터 1은
// MeetingContext 경로가 시작 관계를 계속 소유), activityCandidates도 빈 배열.
{
  "chapterAssetId": "first-meeting-cafe-context-v2",
  "chapterId": "FIRST_MEETING_CAFE",
  "sceneFacts": ["고정된 카페를 벗어나는...", "첫 만남에서 사용자가 명시적으로 신청하기 전에는..."],
  "relationshipCanon": [],
  "activityCandidates": []
}
```

```json
// data/chapters/first-date-musical-v1.json — canon 2건 + 작품 후보 2종
{
  "chapterAssetId": "first-date-musical-context-v1",
  "chapterId": "FIRST_DATE_MUSICAL",
  "sceneFacts": ["장면은 뮤지컬 공연장이다...", "공연 시작 전에는 로비에서..."],
  "relationshipCanon": ["두 사람은 카페에서 처음 만나...", "오늘이 그 첫 데이트이며..."],
  "activityCandidates": [
    {"candidateId": "moonlight-library", "title": "달빛 도서관", "canon": "...", "isDefault": true},
    {"candidateId": "glass-city", "title": "유리 도시", "canon": "...", "isDefault": false}
  ]
}
```

## 7. 챕터 2 프롬프트 · `SHOW_BEGINS` · guard

`domain/prompting/split.py`의 `SplitPromptCompiler.compile_dialogue`/`compile_assessment`/
`compile_final_dialogue`는 모두 `contract: ChapterContract`와
`assets: ChapterPromptAssets | None`을 받는다(기본값은 챕터 1). 챕터별 본문은 이제
`dialogue_policy_id`로 조회하는 dict다.

```text
_SERVICE_CONTRACTS            = {"first-meeting-v1": ..., "first-date-v1": ...}
_DIALOGUE_PROMPT_VERSIONS     = {"first-meeting-v1": DIALOGUE_PROMPT_VERSION,
                                  "first-date-v1": FIRST_DATE_DIALOGUE_PROMPT_VERSION}
_FINAL_DIALOGUE_PROMPT_VERSIONS = {...}   # first-date-final-dialogue-writer-v1
_ASSESSOR_PROMPT_VERSIONS       = {"first-date-v1": FIRST_DATE_ASSESSOR_PROMPT_VERSION}
```

`_scene_contract`는 `assets.relationship_canon`이 있으면
`[CURRENT_RELATIONSHIP_FACTS]`로, `assets.activity_candidates`가 있으면
`[ACTIVITY_CANDIDATES]`(제목+정본 한 줄)로 렌더한다. 두 섹션 모두 챕터 1에서는 빈
튜플이라 렌더링되지 않으므로 챕터 1의 컴파일 결과는 이 변경으로 바뀌지 않는다.

`SHOW_BEGINS_TURN_BLOCKS: dict[str, str]`(`WITH_SELECTION`/`DEFAULT_PICK`)은 버전 고정된
beat 대사 지시 블록이다. `compile_dialogue`가 `beat_variant`/`todays_activity`를 받으면
일반 턴 지시(`[NORMAL_DIALOGUE_TURN]`) 대신 이 블록을 `{title}`/`{canon}`으로 포맷해
렌더한다(`_dialogue_turn_block`). `_first_date_assessor_contract`는 챕터 1 assessor와
같은 골격에 `[TOPIC_EVIDENCE]` 절만 `CHARACTER/AFFECTION_DISCLOSED`·
`USER/OPTION_SELECTED:{candidateId}` 규칙으로 교체한다.

`BeatDialogueGuard`(`domain/chapter_output_contracts.py`)는 PRD ch2 계약대로 beat 대사를 세 가지로
검증한다: (a) `todays_activity.title`을 반드시 포함하고(`BEAT_DIALOGUE_MISSING_ACTIVITY_TITLE`),
(b) 시작/입장 계열 표현(`시작|막이 오|들어가|입장|올라가`)이 대사에 존재하며
(`BEAT_DIALOGUE_MISSING_START_EXPRESSION`), (c) `variant == "DEFAULT_PICK"`이면 그 제목을
다시 묻는 의문문을 포함하지 않는다(`BEAT_DIALOGUE_DEFAULT_PICK_REASKS_SELECTION`). 세 검증은
이 순서로 실행되며 첫 위반에서 즉시 실패한다. `ChapterModelPipeline.generate_dialogue`
(`application/chapter_generation.py`)는 `beat_variant is not None`일 때 일반 turn의 "선제
애프터 금지" lexical guard(`forbid_final_proposal`)를 끄고 대신 이 guard를 적용하며 — beat
대사는 공연 시작을 알리며 "함께"·"공연" 같은 어휘를 정당하게 쓰므로 일반 guard와 충돌한다 —
위반 시 다른 두 operation과 동일한 `generate-character-dialogue.repair` 1회 재시도 경로를
탄다.

## 8. Topic 이벤트 확장

`domain/topic/models.py`의 `TopicEventKind`에 `AFFECTION_DISCLOSED`·`OPTION_SELECTED`가
추가됐다. `domain/topic/engine.py`의 `TopicEventEngine.apply`가 actor 제약을 강제한다.

- `AFFECTION_DISCLOSED`는 `PREFERENCE_DISCLOSED`와 같은 경로로 **CHARACTER 전용**이다
  — USER가 이 kind로 제출하면 `TopicEventRuleViolation`.
- `OPTION_SELECTED`는 유일하게 **USER가 저작하는** topic 이벤트다. `candidate_id`가
  호출부가 넘긴 `allowed_candidate_ids`(챕터 자산의 후보 목록) 밖이면 예외가 아니라
  **조용히 이벤트가 성립하지 않는다**(`continue`) — 목록 밖 발화는 규칙 위반이 아니라
  "선택이 일어나지 않은 턴"으로 취급한다.
- 두 kind 모두 evidence는 원본 메시지의 정확한 부분문자열이어야 한다(`OPTION_SELECTED`는
  `user_message`, 그 외는 `character_dialogue`).

정산 프리레퀴짓 조회(`ChapterSettlementJudge._prerequisite_satisfied`)는
`gate.prerequisite_activity`가 `None`이면 **kind만으로** 매치한다(activity 무관 매칭).
이는 B1 태스크가 처음 `prerequisite_activity is None`을 "prerequisite 없음"으로 잘못
해석해 챕터 2의 `FAIL_AFFECTION_NOT_DISCLOSED`가 영구히 도달 불가능했던 리뷰 발견 버그를
C1에서 고친 결과다 — `tests/test_topic_engine_ch2.py`의
`test_affection_disclosed_is_recorded_and_discovered_by_settlement_prerequisite`가 이
경로를 직접 증명한다.

## 9. Beat 해석 결정론

`ChapterContract.beats`의 `BeatDefinition(beat_id, trigger_response_no,
selection_window_last_turn)`이 고정 beat를 선언한다. 챕터 2는
`BeatDefinition("SHOW_BEGINS", trigger_response_no=5, selection_window_last_turn=4)` 하나를
갖는다 — 사용자 턴 5에 대한 캐릭터 응답이 고정 beat이고, 선택 인정 구간은 사용자 턴
1~4다.

`ChapterRuntime.resolve_beat(snapshot, *, beat_id)`(`application/chapter_runtime.py`)의
결정론은 다음과 같다.

1. **호출 시점 고정**: beat의 트리거 턴(`trigger_response_no`)에 대한 캐릭터 대사를
   생성하기 **직전**에만 호출해야 한다. 그 시점의 `len(snapshot.dialogue_turns) + 1`이
   트리거 턴과 다르면 `ChapterRuntimeViolation`.
2. **결정 규칙**: 그 시점까지 project된(=`_project_contiguous`로 이미 반영된)
   `OPTION_SELECTED` 기록 중 `turn_no <= selection_window_last_turn`이고
   `candidate_id`가 챕터 자산의 후보 목록에 있는 것이 있으면 `WITH_SELECTION`+그
   후보, 없으면 `DEFAULT_PICK`+`is_default=True` 후보다.
3. **첫 선택 우선(초기 계약)**: 선택 인정 구간 내 복수의 `OPTION_SELECTED`가 project되어
   있으면 시간순 첫 선택을 사용한다. `TopicEventLedger.records`는 턴 오름차순으로만
   append되므로(`TopicEventEngine.apply`), `_selected_activity_candidate`가
   `for record in topic_ledger.records: return ...`로 **처음 매치되는 기록**을 반환하는
   것이 이 규칙의 실제 구현이다 — 별도의 "최신 선택으로 덮어쓰기" 로직은 없다.
4. **핀 고정·소급 금지**: `resolve_beat`는 `snapshot.beat_resolution(beat_id)`가 이미
   있으면 그대로 반환하는 멱등·전진 전용 연산이다. 한 번 고정된 뒤에는 선택 인정 구간
   안에 새 `OPTION_SELECTED`가 (비동기 assessment 지연으로) 나중에 project되어도 재해석
   하지 않는다 — "늦게 project된 선택은 소급 변경하지 않는다"는 PRD 불변식이 사는
   자리는 topic ledger나 projector가 아니라 이 **핀 고정 여부 체크 자체**다.
   `tests/test_first_date_replay.py`의
   `test_beat_resolution_ignores_new_option_selected_for_a_different_candidate`는 핀
   이후 ledger에 모순되는 `OPTION_SELECTED`를 직접 주입해도 재해석되지 않고 동일
   객체(`is`)가 반환됨을 증명한다.

`DEFAULT_PICK`은 실패 상태가 아니라 저작된 대안이다 — `BeatDialogueGuard`(§7)가 이
variant에서 선택 재질문을 명시적으로 금지해, 캐릭터가 기본 후보를 자기 취향으로
자연화해 직접 고르고 입장을 이끄는 대사만 통과시킨다.

## 10. 챕터 2 정산

`first_date_contract().gate_table`이 표현하는 정산 순서는 PRD의 초기 계약과 동일하다.

```text
terminal blocker 존재                        → FAIL / DECLINE   (FAIL_TERMINAL_BLOCKER)
공연 전 phase(proposalTurn <= 5)의 proposal   → FAIL / DEFER     (FAIL_BEFORE_SHOW)
CHARACTER_AFFECTION_DISCLOSED 없음            → FAIL / DECLINE   (FAIL_AFFECTION_NOT_DISCLOSED)
positive meaningful < 4 OR distinct < 2       → FAIL / DEFER     (FAIL_RELATIONSHIP_READINESS_UNMET)
proposal 없이 15턴 소진                        → FAIL / act 없음  (FAIL_NO_USER_PROPOSAL, blocker 있으면 FAIL / DECLINE)
그 외                                         → PASS / ACCEPT    (PASS_USER_CONFIRMATION 등 4개)
```

터미널 액션은 `USER_CONFIRM_MUTUAL_INTEREST`이고 라우터는 `MutualInterestConfirmRouter`
(§4)다. PASS 시 `completion_events`는
`("USER/CONFIRM_MUTUAL_INTEREST", "CHARACTER/ACCEPT", "MUTUAL_INTEREST_CONFIRMED")`이며
`target_stage=FLIRTING`, `next_chapter_id=SOME_DATE_EVENING_WALK`다.

`ChapterRuntime.settle()`/`complete()`(`application/chapter_runtime.py`)는 이제
`snapshot.contract`만 읽는 contract 주도 구현이다(C2 review가 발견한 "settle()이 항상
`FinalSettlementJudge`·`ObjectiveActivity.MUSICAL`을 하드코딩해 챕터 2 정산이 실제로는
챕터 1 게이트로 판정되던" 결함을 C3에서 근본 수정). 챕터 2는
`contract.objective_activity is None`이므로 `complete()`는 `ObjectiveEventLedger`에 아무
candidate도 만들지 않고 MUSICAL 전용 확인(`NEXT_DATE_CONFIRMED_MUSICAL`) 검사도
건너뛴다 — 완료 기록은 `snapshot.completion_events = contract.completion_events`로만
남는다. `tests/test_split_chapter_runtime.py`의
`test_ch2_ready_proposal_settles_pass_and_completes_via_contract_not_ch1_judge`가 이
경로 전체(phase gate 통과 → readiness → PASS → `Stage.FLIRTING`/
`SOME_DATE_EVENING_WALK` → 빈 objective ledger)를 증명한다.

`ChapterRuntime.start()`의 진입 검증도 contract 주도로 전환됐다 — `initial_state`를
명시적으로 넘긴 호출만 `initial_state.stage is contract.entry_stage`를 확인하고, 생략한
호출(기존 모든 챕터 1 호출부·기존 챕터 2 단위 테스트)은 이전처럼 검증 없이
`RelationshipState()`(`STRANGER`) 기본값을 쓴다. `tests/test_split_chapter_runtime.py`의
`test_start_raises_when_explicit_initial_state_stage_mismatches_contract_entry_stage`가
불일치 시 `ChapterRuntimeViolation`을 직접 증명한다(이 태스크에서 추가 — §12).

## 11. 관측 — `ACCEPT` category

챕터 2 이후 PASS의 캐릭터 act는 `ObjectiveAct.ACCEPT`이며(이미 존재하던 enum 값), 이를
Langfuse categorical score에 노출하려면 `chapter_final_character_act` Score Config에 새
카테고리가 필요했다. `src/relationship_quest_chat/evaluation/score_catalog.py`의
`FINAL_CHARACTER_ACT_CATEGORIES`에 `ConfigCategory(value=4, label="ACCEPT")`를
**기존 값 번호를 바꾸지 않고** 추가했다.

```text
0=ACCEPT_WITH_CONDITION, 1=DEFER, 2=DECLINE, 3=NO_ACT, 4=ACCEPT(신규, 챕터 2+ PASS act)
```

PRD Draft v0.19가 이 결정의 SSOT다 — 헤더가 v0.18→v0.19로, §21.2.1의
`chapter_final_character_act` 행에 `ACCEPT` 값이, §23 결정 목록에 `[확정 v0.19]` 항목
21("chapter_final_character_act에 ACCEPT를 추가한다... 기존 값 번호는 불변이다")이
추가됐다. 이 카테고리는 인프라(score config) 준비이며, 실제 세션에 기록되는 것은
챕터 2 live runner가 구현되는 Phase D부터다(§12) — 이번 SDD의 범위인 로컬 replay는
Langfuse를 전혀 호출하지 않는다.

## 12. 구현 상태

완료:

- `ChapterContract`·`GateTable`·`PhaseGate`·`BeatDefinition`·`TerminalActionType` +
  `first_meeting_contract()`/`first_date_contract()`(`domain/chapter/contract.py`)
- `ChapterSettlementJudge` 게이트 표 인터프리터 + `FinalSettlementJudge` 호환 래퍼
  (`domain/chapter/settlement.py`), kind-only prerequisite 매칭 수정 포함
- `TerminalActionRouter` Protocol + `ROUTER_REGISTRY` + `router_for()`
  (`domain/chapter/router_registry.py`), `MutualInterestConfirmRouter`
  (`domain/chapter/mutual_interest_router.py`, `first-date-confirm-router-v1`,
  ch2 Golden 터미널 발화 11/11 매치 + 비터미널 약 119개 0 false positive)
- `ChapterPromptAssets`/`ActivityCandidate` + `parse_chapter_assets()`
  (`domain/chapter/template_assets.py`) + 파일 로더 `load_chapter_assets()`
  (`adapters/content/chapter_files.py`) + `data/chapters/first-meeting-cafe-v2.json`·
  `first-date-musical-v1.json`
- `PersonaSpec`의 ByStage 필드 2종 + `render_persona(persona, stage=...)` 병합 렌더
  (`domain/prompting/models.py`, `domain/prompting/frames.py`) + r4 저작
  (`data/personas/han-seoyun-musical-r4.json`) + `core-split-chapter-golden-v5.3.0` re-pin
- `SplitPromptCompiler`의 contract·assets 파라미터화(`domain/prompting/split.py`) +
  챕터 2 프롬프트 3종(`first-date-{dialogue-writer|turn-assessor|final-dialogue-writer}-v1`)
  + `SHOW_BEGINS_TURN_BLOCKS` 2종 + `[ACTIVITY_CANDIDATES]` scene 렌더
- `TopicEventKind.AFFECTION_DISCLOSED`/`OPTION_SELECTED` + actor 제약·candidate 대조
  (`domain/topic/models.py`, `domain/topic/engine.py`)
- `ChapterRuntime.resolve_beat` + `BeatResolution` + `BeatDialogueGuard`
  (`application/chapter_runtime.py`, `domain/chapter_output_contracts.py`) — 핀 고정·소급 금지·
  선택 인정 구간(≤4)·첫 선택 우선
- `ChapterRuntime.start()`/`settle()`/`complete()`의 contract 주도 전환(챕터 1
  하드코딩 제거) — 명시적 `initial_state` 전달 시에만 entry stage 검증
- `evaluation/first_date_golden_loader.py` + `tests/test_first_date_replay.py`(33
  tests) — 챕터 2 Golden 12개 시나리오의 라우팅·beat 해석·phase-gate 정산·15턴
  무제안 FAIL·초기 관계 상태 배선을 stub adapter로 로컬 재현
- `score_catalog.py`의 `ACCEPT`(value=4) categorical 추가, PRD Draft v0.19
- `Stage.FLIRTING` 추가(`domain/relationship/models.py`)
- 이 태스크에서 추가한 `start()` mismatch 회귀 테스트
  (`tests/test_split_chapter_runtime.py::test_start_raises_when_explicit_initial_state_stage_mismatches_contract_entry_stage`)
- 전체 스위트 `uv run pytest -q` 276 passed, `uv run ruff check .` all checks passed(실측)

미완료(Phase D — 별도 승인 필요):

- 챕터 2 dialogue/assessor/final writer의 실제 provider 호출. 이번 구현은 전부 stub
  adapter이며 live 호출은 하지 않았다(global constraint).
- 챕터 2 Langfuse trace·managed prompt mirror·DEV dataset 동기화. 챕터 1의 split
  managed prompt 3종·Golden v5 mirror·live runner에 대응하는 챕터 2 버전은 없다.
- 챕터 1 v5.3.0(r4) 전체 live 재검증 — persona ByStage 재구조화가 실제 생성 대사
  품질에 미치는 영향은 아직 확인되지 않았다(A3는 스키마·렌더 계약만 증명).
- 챕터 2 Golden 12개의 readiness gate(PASS vs FAIL 구분) 실제 재현. 로컬 replay는
  라우팅·beat·구조 검증에 한정된다(§13).
- `OPTION_SELECTED`의 JSON-schema/validator 실제 배선(§13).
- background worker·PostgreSQL 영속화(SDD 06 §11 그대로, 변경 없음).

## 13. 알려진 제한

1. **Replay의 readiness 한계.** `tests/test_first_date_replay.py`의 replay 하네스는
   `TurnAssessment`를 시나리오 라벨에서 자동 파생하지 않고, beat 해석에 필요한
   `OPTION_SELECTED` 구조만 테스트가 직접 주입한다. 따라서 라우팅·beat 해석·phase-gate
   정산(`first_date_before_show_fail_07`)·15턴 무제안 FAIL은 12개 시나리오 전체로
   증명되지만, 나머지 10개 시나리오의 readiness 게이트(`min_positive_meaningful`/
   `min_distinct_reasons`에 따른 실제 PASS/FAIL 라벨 재현)는 이 replay로 검증되지
   않는다. 완전한 재현에는 live 또는 stub assessor가 필요하며 Phase D 몫이다(모듈
   docstring에 명시).
2. **챕터 2 라우터 recall v1 + proximity 한계.** `MutualInterestConfirmRouter`는
   `FinalProposalRouter`와 같은 "false positive 억제 우선" 설계다. 정규식 3종
   (`_AFFECTION`/`_PROGRESS`/`_ABOUT_PARTNER`)은 순서·근접성을 보지 않고 문장 전체에서
   무순서 매칭하므로, 세 신호가 멀리 떨어져 서로 무관한 문맥에서 각각 등장해도 매치될
   수 있다(리뷰가 발견한 근접성 한계 — 이번 브랜치에서는 규칙을 좁히지 않고 §4의 11/11·
   0-false-positive 전수 검증만으로 회귀 없음을 확인했다). recall 확장(대명사·생략 표현
   포함)은 챕터 1 라우터와 같은 원칙 — 고정된 Golden에서 precision 비회귀가 확인된 새
   버전으로만 — 을 따른다.
3. **레거시 flat persona 경로 유지.** `PersonaParser`(`domain/prompting/registry.py`, 파일
   로더는 `adapters/content/local_registries.LocalPersonaRegistry`)는 `_FIELDS_V1`~`_FIELDS_V3`
   (r1~r3의 평평한 `relationshipExpressionPolicy` 구조)를 여전히 파싱할 수 있다. 이는
   A3 태스크에서 "새 persona를 저작하는 다른 캐릭터/실험이 r3 시대 평평한 구조를 아직
   쓸 수 있다"는 사용자 판정에 따라 의도적으로 남긴 하위 호환이며, split runtime이
   실제로 로드하는 persona는 r4 하나뿐이다. 두 스키마가 한 파서에 공존하므로, 향후
   r3 계열 자산을 완전히 은퇴시키기 전까지는 `_LEGACY_FIELD_SETS` 분기가 코드에
   남는다.
4. **`CoreChapterTemplate`과 `ChapterContract`의 이중 소스가 완전히 해소되지 않았다.**
   `ChapterRuntime`의 턴 한도 검사(`commit_dialogue`/`begin_final_proposal`/
   `settle`)는 여전히 `snapshot.template.turn_limit`(레거시 `CoreChapterTemplate`,
   호출부가 챕터별 `template=`을 넘기지 않으므로 항상 `CoreChapterTemplate.bootstrap()`
   의 기본값)을 읽지, `snapshot.contract.turn_limit`을 읽지 않는다. 챕터 1·2 모두
   `turn_limit=15`로 우연히 일치해 동작은 같지만, 두 값이 별도로 유지되는 구조는
   그대로다(C2 리뷰가 처음 지적, C3·C4에서도 계속 열린 채로 남음 — entry stage
   검증만 §10처럼 contract 주도로 옮겨졌다). 챕터 3 이전에 `turn_limit`도 contract로
   일원화할지 결정해야 한다.
5. **`TopicEventLedger.topic_keys`/`TopicEventCandidate.derived_key`는 일반화되지
   않았다.** 두 접근자는 `MUSICAL`+`PREFERENCE_DISCLOSED`+`CHARACTER` 조합만 알고,
   `AFFECTION_DISCLOSED`나 `OPTION_SELECTED` 레코드에 대해서는
   `ValueError("unsupported topic event combination")`을 던진다. 챕터 2의 정산
   프리레퀴짓 조회(`_prerequisite_satisfied`)는 이 접근자를 쓰지 않고 `topic_ledger.
   records`를 직접 스캔하므로 현재는 영향이 없지만, 향후 이 두 접근자를 관측·디버깅
   코드에서 챕터 2 레코드에 호출하면 예외가 난다 — 잠재적 함정으로 남긴다.
6. **`OPTION_SELECTED`의 JSON-schema/validator 배선이 미완성이다.**
   `domain/chapter_output_contracts.py`의 `TURN_ASSESSMENT_JSON_SCHEMA.topicEventCandidates`
   item 스키마와 `TurnAssessmentValidator._topic_events`는 아직 `candidateId` 필드를
   모른다(`_TOPIC_EVENT_FIELDS`에 없음). 또한 `_topic_events`는 모든 topic evidence를
   `character_dialogue`에서만 grounding 검사하므로, USER가 저작하는 `OPTION_SELECTED`
   의 evidence(마땅히 `userMessage`의 부분문자열이어야 함, §8)를 실제 assessor 응답이
   왔을 때 올바르게 검증할 수 없다. 이번 브랜치는 domain 레벨(`TopicEventEngine`)
   검증과 프롬프트 문구만 구현했으며, 이 wire-level 격차는 Phase D의 챕터 2 live
   배선 전에 반드시 먼저 메워야 한다.
7. **`ObjectiveEventLedger`/`ObjectiveActivity`는 여전히 MUSICAL 전용 모델이다.**
   챕터 2의 `objective_activity=None`은 이 모델을 활동 중립으로 일반화한 것이 아니라,
   `complete()`가 협상할 활동이 없는 챕터를 건드리지 않고 우회하도록 만든 것이다.
   챕터 3처럼 다시 활동을 협상해야 하는(또는 다른 종류의 objective를 협상해야 하는)
   챕터가 생기면 `ObjectiveActivity` enum 자체를 확장하거나 이 모델을 다시 일반화해야
   한다.
8. **`core-first-date-golden-v0.1.0`은 런타임 이전 초안이다.** manifest의
   `personaRevision`은 `han-seoyun-musical-r3`이고 `personaNote`가 "runtime 구현 시
   챕터별 대사 정책을 반영한 새 revision으로 교체한다"고 명시한다.
   `first_date_golden_loader.py`의 pin 검사는 `chapterId`·`sceneKey`·activity
   candidate 집합만 대조하며 `personaRevision`은 대조하지 않는다 — 실제 챕터 2 live
   실행은 r4를 쓰지만 이 dataset은 아직 그 사실을 스스로 선언하지 않는다. Phase D에서
   dataset을 r4 기준으로 다시 pin하거나 새 버전으로 올려야 한다.
