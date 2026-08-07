# 챕터 3 야장 Runtime 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 야장 술자리 고백 챕터(`SOME_DATE_YAJANG`)를 `ChapterContract` 인터프리터 위에 로컬(stub) runtime까지 구현하고, `core-some-date-golden-v0.2.0` 12개 시나리오를 replay로 재현한다. live runner·Langfuse mirror는 이 계획 범위 밖(별도 Phase)이다.

**Architecture:** SDD 07의 챕터 2 일반화 패턴을 그대로 따른다 — 계약은 `some_date_contract()` 하나로 코드화하고, 정산·runtime은 기존 인터프리터가 계약을 읽어 동작한다. 새 도메인 요소는 `TopicEventKind.VULNERABILITY_DISCLOSED`와 고백 라우터뿐이다. beat 없음, phase gate 없음.

**Tech Stack:** Python 3.12, uv, pytest, ruff. 스펙 정본: `docs/superpowers/specs/2026-08-07-chapter-3-yajang-golden-redesign-design.md`, 패턴 정본: `docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md`.

## Global Constraints

- 매 Task 종료 시 `uv run pytest -q` 전체 그린 + `uv run ruff check .` clean 후 커밋. 커밋 메시지 끝에 `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>` 트레일러.
- **절대 수정 금지(동시 작업 충돌 방지)**: `src/relationship_quest_chat/evaluation/cli.py`, `score_catalog.py`, `split_chapter_live.py`, `annotation_queue.py`, `tests/test_score_catalog.py`, `tests/test_split_chapter_live.py`, `docs/evaluations/langfuse-evaluation-mapping-plan-*.md`. live runner/CLI 배선은 이 계획 범위 밖이다.
- versioned 자산(`data/evaluation/*`, `data/personas/*`, `data/models/*`) 제자리 수정 금지. `data/evaluation/core-some-date-golden-v0.2.0/`은 읽기 전용 입력이다.
- 기존 ch1/ch2 wire(스키마·프롬프트 바이트)는 불변이어야 한다 — 기존 테스트가 이를 강제한다.
- 새 프롬프트 버전 문자열 하나는 wire 하나에만 대응한다(버전 규율).
- TDD: 실패 테스트를 먼저 보고 구현한다.

---

### Task 1: turn-limit 단일 소스화 (contract 우선)

메모리/SDD 07 §13 item 4의 ch3 선결 항목. `SplitChapterRuntime`이 레거시 `snapshot.template.turn_limit` 대신 `snapshot.contract.turn_limit`을 읽게 한다.

**Files:**
- Modify: `src/relationship_quest_chat/application/split_runtime.py` (turn_limit 참조 4곳: 약 210, 218, 320, 346-347행)
- Test: `tests/test_split_chapter_runtime.py`

**Interfaces:**
- Consumes: `ChapterContract.turn_limit: int` (이미 존재 — 없으면 이 Task에서 확인 후 계획 중단하고 보고)
- Produces: runtime의 턴 한도 검사가 계약 주도로 동작. 이후 Task는 계약의 `turn_limit=15`만 신뢰한다.

- [ ] **Step 1: 실패 테스트 작성** — contract turn_limit이 template과 다를 때 contract 값이 이기는 것을 증명한다.

```python
def test_turn_limit_reads_contract_not_legacy_template() -> None:
    """ch1/ch2는 두 값이 우연히 같아 동작이 가려져 있었다(SDD 07 §13 item 4)."""
    contract = replace(first_meeting_contract(), turn_limit=3)
    runtime = SplitChapterRuntime()
    snapshot = runtime.start("run-limit", contract=contract)
    for turn_no in (1, 2, 3):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 응답 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=TurnAssessment()
        )
    with pytest.raises(SplitRuntimeViolation):
        runtime.commit_dialogue(
            snapshot, user_message="4턴", character_dialogue="응답 4"
        )
```

주의: `runtime.start`가 `contract=`만으로 시작 가능한지 시그니처를 먼저 확인하고(assets 기본 로드), frozen dataclass면 `dataclasses.replace`를 쓴다. 15턴 무제안 정산 테스트(기존)와 같은 파일의 헬퍼를 재사용한다.

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_split_chapter_runtime.py -q -k turn_limit_reads_contract` → FAIL(현재는 template 기본값 15가 이겨서 4턴이 허용됨).
- [ ] **Step 3: 구현** — `split_runtime.py`에서 `snapshot.template.turn_limit` 참조 4곳을 전부 `snapshot.contract.turn_limit`으로 교체한다. `template` 필드 자체는 제거하지 않는다(identity 용도 유지, 주석 갱신).
- [ ] **Step 4: 전체 스위트 그린 확인** — `uv run pytest -q` && `uv run ruff check .`
- [ ] **Step 5: Commit** — `refactor: 턴 한도 검사를 contract.turn_limit 단일 소스로 이동`

### Task 2: 정산 metrics 필드 일반화 (`prerequisite_disclosed`)

`FinalSettlementDecision.metrics.musical_preference_disclosed`는 ch2에서 이미 "챕터의 topic 전제조건 충족"을 뜻한다(SDD 07 §13 item 7). 내부 필드명만 `prerequisite_disclosed`로 일반화한다. **결정: JSON artifact 키(`musicalPreferenceDisclosed`)와 챕터별 rule set version 문자열은 바꾸지 않는다** — wire 불변이므로 version bump 불요. 키 개명은 P3 영속화 단계의 스키마 버전에 맡긴다(주석으로 명시).

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/settlement.py` (metrics dataclass 필드 + 생성부)
- Modify: 필드를 읽는 모든 소비처 — `grep -rn "musical_preference_disclosed" src tests`로 전수 확인. 단 **금지 목록의 `split_chapter_live.py`는 예외**: 이 파일에서는 `settlement.metrics.musical_preference_disclosed` → `settlement.metrics.prerequisite_disclosed` 속성 참조 교체만 허용한다(그 외 변경 금지). `first_date_chapter_live.py`의 evaluation 함수도 교체.
- Test: `tests/test_chapter_judge.py` 또는 metrics를 다루는 기존 테스트 파일

**Interfaces:**
- Produces: `SettlementMetrics.prerequisite_disclosed: bool` (구명 필드는 삭제 — 호환 property를 남기지 않는다. 소비처 전수 교체가 이 Task의 완결 조건)
- JSON 출력 키는 기존 그대로: `"musicalPreferenceDisclosed": metrics.prerequisite_disclosed`

- [ ] **Step 1: 실패 테스트** — 기존 정산 테스트 하나에 `assert decision.metrics.prerequisite_disclosed is True` 어서션을 추가(또는 신규 최소 테스트)하고 FAIL 확인.
- [ ] **Step 2: 필드 rename + 전 소비처 교체** — grep 전수. artifact 키를 만드는 dict 헬퍼에는 다음 주석을 남긴다: `# JSON 키는 P3 영속화 스키마 버전 전까지 구명을 유지한다(wire 불변).`
- [ ] **Step 3: 전체 그린 + ruff.**
- [ ] **Step 4: Commit** — `refactor: 정산 metrics 전제조건 필드를 prerequisite_disclosed로 일반화(wire 불변)`

### Task 3: `TopicEventKind.VULNERABILITY_DISCLOSED`

**Files:**
- Modify: `src/relationship_quest_chat/domain/topic/models.py` (enum에 `VULNERABILITY_DISCLOSED = "VULNERABILITY_DISCLOSED"` 추가)
- Test: `tests/test_topic_engine_ch2.py` 패턴을 따라 `tests/test_topic_engine_ch3.py` 신설

**Interfaces:**
- Produces: CHARACTER 전용 kind 하나. `TopicEventEngine.apply`의 기존 분기(OPTION_SELECTED 외 kind → actor CHARACTER 강제, evidence는 character_dialogue grounding)가 자동 적용되므로 engine 코드 변경은 없어야 정상이다. wire validator(`_topic_events`)의 character-disclosure 분기도 자동 적용된다.
- ch1/ch2 provider 스키마의 kind enum이 자동으로 한 값 넓어진다(AFFECTION 추가 때와 동일한 허용 확장 — 프롬프트가 언급하지 않으므로 실사용 없음). 이 사실을 테스트 docstring에 기록한다.

- [ ] **Step 1: 실패 테스트 2건** (import 에러로 RED):

```python
def test_vulnerability_disclosed_is_character_only() -> None:
    engine = TopicEventEngine()
    with pytest.raises(TopicEventRuleViolation):
        engine.apply(
            run_id="run-ch3", turn_no=1, ledger=TopicEventLedger(run_id="run-ch3"),
            candidates=(TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.VULNERABILITY_DISCLOSED,
                actor=TopicActor.USER, evidence="약한 얘기",
            ),),
            character_dialogue="저도 무너지는 날이 있어요. 약한 얘기지만요.",
            user_message="괜찮아요?",
        )

def test_vulnerability_disclosed_records_and_satisfies_kind_only_prerequisite() -> None:
    # ch2 AFFECTION 테스트(test_topic_engine_ch2.py의
    # test_affection_disclosed_is_recorded_and_discovered_by_settlement_prerequisite)를
    # 복제해 kind만 VULNERABILITY_DISCLOSED로, gate는 Task 4의 some_date_contract()의
    # gate_table로 바꾼다. Task 4 전이므로 이 테스트의 후반부(정산 연결)는 Task 4에서
    # 활성화하고, 여기서는 ledger 기록까지만 검증한다.
```

- [ ] **Step 2: enum 한 줄 추가, 그린 확인** — engine/validator 변경이 필요해지면 설계 위반이므로 원인을 보고에 남긴다.
- [ ] **Step 3: 전체 그린 + ruff, Commit** — `feat: CHARACTER 전용 VULNERABILITY_DISCLOSED topic kind 추가`

### Task 4: `some_date_contract()` + 챕터 자산 + ch2 next_chapter_id 개정

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py`
- Create: `data/chapters/some-date-yajang-v1.json`
- Modify: `src/relationship_quest_chat/domain/chapter/template_assets.py` (chapterId 조회 테이블에 신규 자산 등록 — ch2 등록 방식 그대로)
- Test: `tests/test_chapter_contract.py`, `tests/test_chapter_template_assets.py`, `tests/test_topic_engine_ch3.py`(Task 3의 정산 연결 활성화)

**Interfaces:**
- Produces:

```python
def some_date_contract() -> ChapterContract:
    return ChapterContract(
        chapter_id="SOME_DATE_YAJANG",
        scene_key="YAJANG_SOME_DATE",
        dialogue_policy_id="some-date-v1",
        entry_stage=Stage.FLIRTING,
        target_stage=Stage.DATING,
        turn_limit=15,
        terminal_action=TerminalActionType.USER_CONFESS,
        beats=(),
        gate_table=GateTable(
            terminal_blockers=frozenset({
                "BOUNDARY_VIOLATION", "HOSTILITY_UNRESOLVED", "REPEATED_PRESSURE",
            }),
            fail_blocker_code="FAIL_TERMINAL_BLOCKER",
            phase_gate=None,
            prerequisite_kind=TopicEventKind.VULNERABILITY_DISCLOSED,
            prerequisite_activity=None,
            fail_prerequisite_code="FAIL_VULNERABILITY_NOT_DISCLOSED",
            min_positive_meaningful=5,
            min_distinct_reasons=3,
            required_reason_code="THOUGHTFUL_SELF_DISCLOSURE",
            hold_readiness_code="HOLD_RELATIONSHIP_READINESS_UNMET",
            hold_no_proposal_code="HOLD_NO_USER_PROPOSAL",
            pass_codes=(
                "PASS_USER_CONFESSION", "PASS_VULNERABILITY_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET", "PASS_EVIDENCE_DIVERSITY_MET",
            ),
        ),
        objective_activity=None,
        next_chapter_id=None,
        completion_events=(
            "USER/CONFESS", "CHARACTER/ACCEPT", "RELATIONSHIP_CONFIRMED",
        ),
        settlement_rule_set_version="some-date-settlement-rules-v1",
        metric_catalog_version="some-date-success-metrics-v1",
    )
```

  (필드 순서·정확한 필드명은 `first_date_contract()` 실물에 맞춘다. 존재하지 않는 필드를 만들지 말 것 — 실물과 다르면 실물이 정답.)
- ch2 개정: `first_date_contract()`의 `next_chapter_id="SOME_DATE_EVENING_WALK"` → `"SOME_DATE_YAJANG"` + 이를 pin하는 기존 테스트 갱신.
- 자산 JSON: ch2 자산(`first-date-musical-v1.json`)과 같은 스키마. `activityCandidates`는 빈 배열(또는 ch2 로더가 요구하는 형태 확인). sceneFacts는 스펙 §3 초안: 가게 앞 야외 테이블(야장), 플라스틱 의자와 스트링 라이트, 소주·맥주와 따뜻한 안주(오뎅탕·골뱅이무침), 밤공기와 거리 소음, "취기 표현은 볼이 조금 따뜻해진 수준까지(과음 미화 금지)". relationshipCanon: 첫 데이트(뮤지컬)를 함께한 사이, 서로 호감을 확인해 가는 썸 단계, 존댓말 유지.

- [ ] **Step 1: 실패 테스트** — `some_date_contract()` import 에러 RED. 테스트는 ch2 계약 테스트 패턴 복제: chapter_id/scene/stage/게이트 값/required_reason_code/beat 없음/next_chapter_id None을 어서션. ch2 `next_chapter_id`가 `SOME_DATE_YAJANG`인 것도 어서션.
- [ ] **Step 2: 계약+자산+로더 등록 구현, 그린.**
- [ ] **Step 3: Task 3 테스트의 정산 연결 활성화** — VULNERABILITY_DISCLOSED 기록 후 `ChapterSettlementJudge`가 `some_date_contract().gate_table`로 prerequisite를 통과하는지(kind-only 매치), 미기록 시 `FAIL_VULNERABILITY_NOT_DISCLOSED`인지 검증.
- [ ] **Step 4: 전체 그린 + ruff, Commit** — `feat: some_date_contract(야장)와 챕터 자산, ch2 next_chapter_id 개정`

### Task 5: 고백 라우터 `some-date-confess-router-v1`

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/confess_router.py`
- Modify: `src/relationship_quest_chat/domain/chapter/router_registry.py` (`TerminalActionType.USER_CONFESS` 등록)
- Test: `tests/test_confess_router.py` (`tests/test_mutual_interest_router.py`를 dataset v0.2.0 기준으로 복제·개작)

**Interfaces:**
- Produces: `ConfessRouter.route(user_message) -> ProposalRouteDecision`, `CONFESS_ROUTER_VERSION = "some-date-confess-router-v1"`, `router_for(TerminalActionType.USER_CONFESS)` 조회 가능.

- [ ] **Step 1: 전수 정밀도 테스트 먼저** — ch2 라우터 테스트와 동일 구조: dataset의 `expectedFinalRoute == "CONFESS"`인 11개 시나리오의 terminal 턴은 전부 FINAL_PROPOSAL, **그 외 모든 턴(hold_10의 15턴 포함)은 NORMAL_CHAT**(전수, 0 false positive). 버전 문자열 pin 테스트 포함.
- [ ] **Step 2: 구현 초안** — ch2와 같은 precision-first 설계, 두 신호 동시 요구:

```python
_CONFESSION = re.compile(
    r"(?:좋아해요|좋아합니다|좋아하는 것 같아요|마음\s*있어요|마음이\s*가요)"
)
_RELATIONSHIP_ASK = re.compile(
    r"(?:사귀|연인(?:이고|으로)|오늘부터\s*(?:서윤|당신).{0,12}(?:연인|옆자리))"
)
```

  두 정규식 모두 매치될 때만 FINAL. 전수 테스트가 실패하는 발화가 있으면 **정규식을 넓히기 전에 어떤 신호가 빠졌는지 실패 케이스를 주석으로 기록**하고 최소로 조정한다(precision 우선 원칙 — CLAUDE.md §9-1).
- [ ] **Step 3: 전수 그린 + 전체 그린 + ruff, Commit** — `feat: USER_CONFESS 고백 라우터 v1과 레지스트리 등록`

### Task 6: ch3 Golden loader + replay 하네스

**Files:**
- Create: `src/relationship_quest_chat/evaluation/some_date_golden_loader.py` (`first_date_golden_loader.py` 복제·개작)
- Test: `tests/test_some_date_replay.py`

**Interfaces:**
- Produces: `load_some_date_golden(directory) -> SomeDateGoldenDatasetSnapshot` (manifest pin: chapterId/sceneKey == `some_date_contract()`, activityCandidates 없음, expectation 11필드 — beat 필드 없음, `requiresVulnerabilityDisclosed`/`requiresThoughtfulSelfDisclosureReason` 포함, FAIL_TERMINAL_BLOCKER ⇔ requiredTerminalBlockers 상호 함의, manifest_hash sha256).

- [ ] **Step 1: loader 실패 테스트** — v0.2.0 로드 성공(12개, 6/4/2), chapterId 불일치 tmp_path 거부, 상호 함의 거부(ch2 테스트 패턴 복제).
- [ ] **Step 2: loader 구현, 그린.**
- [ ] **Step 3: replay 하네스** — ch2 replay(`test_first_date_replay.py`)의 `_run_scenario` 패턴을 개작하되 **assessment 주입을 시나리오 라벨 기반으로 확장**한다(beat 없음 → 대신 readiness를 직접 재현):
  - 라우팅 전수: 12개 시나리오 각 턴을 `router_for(USER_CONFESS)`로 분류 — terminal만 FINAL.
  - PASS 재현: pass_01과 pass_06(경계값)에 대해 스크립트된 `TurnAssessment` 주입 — pass_06은 정확히 5 impact/3 families(RESPECTFUL_CURIOSITY×2·THOUGHTFUL_SELF_DISCLOSURE×2·EMPATHETIC_RESPONSE×1, evidence는 해당 턴 userMessage의 실제 부분문자열) + 캐릭터 턴 stub 대사에 grounding된 VULNERABILITY_DISCLOSED 1건 → settle 후 `PASS/ACCEPT`와 4개 pass_codes 확인.
  - HOLD 재현: hold_07(주입 2건 → count 미달), hold_08(RESPECTFUL_CURIOSITY 4건 → diversity 미달), hold_09(TSD 없는 5건/3종 — required_reason 게이트 격리), hold_10(15턴 무제안 → `HOLD_NO_USER_PROPOSAL`).
  - FAIL 재현: fail_11(REPEATED_PRESSURE blocker 주입 → `FAIL_TERMINAL_BLOCKER`), fail_12(주입 없음 → `FAIL_VULNERABILITY_NOT_DISCLOSED`).
  - impact 주입 시 reason-축 조합은 `RelationshipRuleSet.bootstrap()`의 허용 축을 지켜야 한다(예: TSD는 FAMILIARITY|TRUST).
- [ ] **Step 4: 전체 그린 + ruff, Commit** — `feat: ch3 Golden loader와 12종 replay 재현`

### Task 7: ch3 프롬프트 계약 (`some-date-v1`)

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_split_prompting.py`

**Interfaces:**
- Produces: `SOME_DATE_DIALOGUE_PROMPT_VERSION = "some-date-dialogue-writer-v1"`, `SOME_DATE_ASSESSOR_PROMPT_VERSION = "some-date-turn-assessor-v1"`, `SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION = "some-date-final-dialogue-writer-v1"`. `compile_dialogue/assessment/final_dialogue`가 `some_date_contract()`로 컴파일 가능.
- 정책 본문:
  - `_SERVICE_CONTRACTS["some-date-v1"]`: 장면 고정(야장), 행동 지문 금지, 수치·판정 설명 금지, **캐릭터 선제 고백·연인 선언 금지**(호감 표현은 가능), **취기 절제 — 취한 척·과음 묘사 금지, 술 강권 금지**, 사용자의 명시적 고백은 별도 정산 경로 처리, 시스템 질문 회피 규칙(ch2 문안 준용).
  - assessor: ch1 골격 + `[TOPIC_EVIDENCE]`를 `CHARACTER/VULNERABILITY_DISCLOSED`(캐릭터가 자신의 약한 부분·두려움·힘든 감정을 실제로 공개했을 때만, 단순 피곤함 호소·정보성 근황은 아님) 규칙으로 교체. **ch2 v2의 무변화 규율 2줄(장면 운영 질문, 단일 계열 감탄 반복)을 태생부터 포함**하고 near-output 행렬도 포함(assessment_current_turn_text는 ch1 v1이 아니면 행렬 포함 — 기존 로직 자동 적용).
  - response_schema: `TURN_ASSESSMENT_JSON_SCHEMA`(기본, candidateId 없음 — OPTION_SELECTED 없는 챕터).
  - `_FINAL_RESPONSE_FOCUS["some-date-v1"] = "썸 데이트의 고백에 대한 응답"`.
  - compile_assessment 분기: `elif contract.dialogue_policy_id == "some-date-v1":` 추가(버전 규율 — ctor 노브와 무관한 단일 wire).
- ch2 스타일의 wire 스냅샷 테스트: 정책 문구 존재, `relationship_stage=FLIRTING`, meeting_context 미렌더, `[ACTIVITY_CANDIDATES]` 미렌더, `VULNERABILITY_DISCLOSED` 존재, 행렬 존재, ch1·ch2 해시 불변(기존 테스트가 보장).

- [ ] **Step 1: 실패 테스트(신규 상수 import RED) → Step 2: 구현 → Step 3: 전체 그린 + ruff → Step 4: Commit** — `feat: some-date-v1 프롬프트 계약(대사·assessor·final)`

### Task 8: 통합 — stub 파이프라인 관통 테스트

**Files:**
- Test: `tests/test_some_date_stub_pipeline.py` (신규, `tests/test_first_date_chapter_live.py`의 stub 패턴을 runner 없이 축소 적용 — `SplitModelPipeline` + `SplitChapterRuntime`을 직접 조립)

**Interfaces:**
- Consumes: Tasks 3~7 전부.

- [ ] **Step 1: 실패 테스트** — `SplitModelPipeline(contract=some_date_contract(), assets=...)` + `StubStructuredAuthorClient`로 pass_06 경로를 관통: 대사 생성(존댓말 stub, 미래 초대 없는 문장 — `future_signal_required=True` 경로 확인) → commit → 스크립트된 assessor stub payload(VULNERABILITY_DISCLOSED evidence는 stub 캐릭터 대사의 부분문자열) → 라우터 FINAL → settle `PASS/ACCEPT` → final writer stub(`requiredCharacterAct: "ACCEPT"`) 검증 통과. FAIL 경로 1건(fail_12: 주입 없이 DECLINE final stub).
- [ ] **Step 2: 그린 확인(구현 변경이 필요하면 원인 기록 — glue 갭 발견이 이 Task의 목적) → Step 3: 전체 그린 + ruff → Step 4: Commit** — `test: ch3 stub 파이프라인 관통 검증`

---

## Self-review 결과

- 스펙 §2(계약 골격)→Task 4, §4(코퍼스)→Task 6 replay, §5(교훈)→Task 6·7 반영, §7(범위 밖: PRD·live)은 본 계획에서도 제외 일치.
- 타입/이름 일관성: `some_date_contract`, `VULNERABILITY_DISCLOSED`, `some-date-v1`, 라우터 버전 문자열이 Task 간 동일.
- 실물 우선 원칙: contract/asset 필드명은 `first_date_contract()` 실물이 정답임을 Task 4에 명시.
