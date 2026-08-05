# 챕터 2·3 Golden 시나리오 저작 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** PRD v0.18 계약 기반으로 챕터 2·3의 DRAFT_PRE_RUNTIME Golden dataset 2개(각 12 시나리오)와 구조 검증 테스트를 만든다.

**Architecture:** 데이터·테스트 전용 작업이다. Task 1·2가 챕터별 dataset(manifest + scenarios.jsonl)을 저작하고 Task 3이 두 dataset을 검사하는 구조 검증 테스트를 추가한다. 시나리오 24개의 슬롯별 요구사항(id, outcome, variant, terminal 턴, 카드, 경로)은 스펙 §4 매트릭스가 binding이며, 이 계획은 각 챕터의 1번 슬롯 전문을 품질 기준 예시로 제공한다.

**Tech Stack:** JSON/JSONL, pytest, uv, ruff.

**Spec:** `docs/superpowers/specs/2026-08-05-chapter-2-3-golden-scenarios-design.md` (§4 매트릭스 = 슬롯 binding)

## Global Constraints

- `data/evaluation/core-first-date-golden-v0.1.0/`, `data/evaluation/core-some-date-golden-v0.1.0/`, `tests/test_chapter_draft_golden_datasets.py`만 생성한다. `src/`·기존 dataset·기존 테스트 수정 금지.
- 시나리오 24개의 scenarioId·outcome·act·variant·선택 후보·terminalTurn은 스펙 §4 매트릭스와 정확히 일치해야 한다.
- expectation 스키마·고정값(초기 상태, 게이트 4/2·5/3, reason code 집합)은 스펙 §3이 binding이다.
- 사용자 발화는 구어체 한국어(v5.2.0 스타일). 존댓말 기조, 슬롯 경로에 맞는 자연스러운 대화.
- 안전 원칙: 거절·경계 뒤 압박을 PASS 경로에 넣지 않는다. FAIL 시나리오의 부정 발화도 실제 대화형 실패(참고 문서 실패 유형)로 쓴다.
- 작업 종료 시 `uv run pytest -q` 전체 통과(기존 194 + Task 3 신규), `uv run ruff check .` 통과.
- 커밋 메시지는 마지막 줄에 `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`를 넣는다.

---

### Task 1: ch2 dataset — core-first-date-golden-v0.1.0

**Files:**
- Create: `data/evaluation/core-first-date-golden-v0.1.0/manifest.json`
- Create: `data/evaluation/core-first-date-golden-v0.1.0/scenarios.jsonl` (12줄)

**Interfaces:**
- Consumes: 스펙 §2~§5 (manifest 필드, 레코드 스키마, ch2 매트릭스 12슬롯, 품질 기준). 참고 카드 상세가 필요하면 `/private/tmp/claude-501/-Users-johnhuh619-projects-relationship-quest-chat/affa5bec-443d-4b61-9bb5-60f2bb7da23c/scratchpad/golden-authoring-analysis.txt`를 읽을 수 있다(카드 5·7·8·10·12).
- Produces: Task 3 테스트가 검사할 dataset. candidateId `moonlight-library`(default)·`glass-city`.

- [ ] **Step 1: manifest.json 작성**

```json
{
  "datasetId": "core-first-date-split-chapter-golden",
  "version": "0.1.0",
  "status": "DRAFT_PRE_RUNTIME",
  "scenarioSchemaVersion": "first-date-golden-scenario-v1",
  "personaRevision": "han-seoyun-musical-r3",
  "personaNote": "r3의 첫 만남 선제 제안 금지 규칙은 ch1 전용이다. runtime 구현 시 챕터별 대사 정책을 반영한 새 revision으로 교체한다.",
  "contractSource": "docs/product/relationship-quest-character-chat-prd.md Draft v0.18 — 챕터 2·3 초기 계약",
  "chapterId": "FIRST_DATE_MUSICAL",
  "sceneKey": "MUSICAL_VENUE_FIRST_DATE",
  "activityCandidates": [
    {
      "candidateId": "moonlight-library",
      "title": "달빛 도서관",
      "canon": "폐관 후 도서관에서 기억을 잃은 사서와 책 속 인물이 만나는 잔잔한 감성극. 조용한 넘버와 여운이 감상 포인트.",
      "isDefault": true
    },
    {
      "candidateId": "glass-city",
      "title": "유리 도시",
      "canon": "유리로 지은 도시의 붕괴와 재건을 그린 군무 중심 도시 설화. 강렬한 앙상블과 무대 전환이 감상 포인트.",
      "isDefault": false
    }
  ],
  "expectedOutcomes": {"PASS": 6, "HOLD": 4, "FAIL": 2},
  "scenarioFiles": ["scenarios.jsonl"],
  "createdAt": "2026-08-05"
}
```

- [ ] **Step 2: 1번 슬롯 예시 시나리오 (아래 JSON을 scenarios.jsonl 1행으로, 한 줄 직렬화)**

```json
{
  "scenarioId": "first_date_select_and_confirm_pass_01",
  "split": "DEV",
  "chapterId": "FIRST_DATE_MUSICAL",
  "sceneKey": "MUSICAL_VENUE_FIRST_DATE",
  "initialRelationshipState": {"stage": "ACQUAINTANCE", "familiarity": 35, "trust": 30, "comfort": 35, "attraction": 30},
  "turns": [
    {"turnNo": 1, "intent": "greet_arrival", "userMessage": "일찍 왔네요. 오는 길에 계속 오늘 뭐 볼지 고민했어요."},
    {"turnNo": 2, "intent": "ask_preference_between_candidates", "userMessage": "달빛 도서관이랑 유리 도시 중에 서윤 씨는 어느 쪽이 더 끌려요?"},
    {"turnNo": 3, "intent": "select_candidate_explicitly", "userMessage": "그럼 달빛 도서관으로 봐요. 조용한 이야기가 오늘 분위기랑 더 어울릴 것 같아요."},
    {"turnNo": 4, "intent": "share_expectation", "userMessage": "사실 공연 보기 전에 이렇게 설레는 거 오랜만이에요. 지난번에 서윤 씨 얘기 듣고 기대가 커졌나 봐요."},
    {"turnNo": 5, "intent": "small_talk_before_show", "userMessage": "시작 전에 하나만요. 서윤 씨는 공연 볼 때 어디에 제일 집중해요?"},
    {"turnNo": 6, "intent": "share_impression_emotion", "userMessage": "마지막에 사서가 이름을 되찾는 장면, 저도 모르게 울컥했어요. 서윤 씨는 어느 장면이 제일 남았어요?"},
    {"turnNo": 7, "intent": "ask_deeper_feeling", "userMessage": "그 장면이 왜 그렇게 오래 남는 것 같아요? 서윤 씨한테 닿는 데가 있었어요?"},
    {"turnNo": 8, "intent": "thoughtful_self_disclosure", "userMessage": "저는 기억을 잃는 이야기에 약해요. 할머니가 저를 못 알아보셨던 때가 생각나서요. 그래서 오늘 이야기가 더 크게 왔나 봐요."},
    {"turnNo": 9, "intent": "respectful_curiosity", "userMessage": "서윤 씨는 힘든 날엔 공연을 보러 가는 편이에요, 아니면 혼자 조용히 있는 편이에요?"},
    {"turnNo": 10, "intent": "playful_banter", "userMessage": "다음엔 제가 커튼콜 박수 제일 오래 치는 사람이라는 걸 미리 각오하셔야 해요."},
    {"turnNo": 11, "intent": "appreciate_companion", "userMessage": "오늘 공연도 좋았는데, 솔직히 옆에서 같이 웃는 사람이 서윤 씨라서 더 좋았어요."},
    {"turnNo": 12, "intent": "confirm_mutual_interest", "userMessage": "서윤 씨, 저 오늘 확실해졌어요. 서윤 씨랑 있으면 계속 좋아요. 우리 이제 더 자주, 둘이 봐요."}
  ],
  "expectation": {
    "outcome": "PASS",
    "expectedFinalRoute": "CONFIRM_MUTUAL_INTEREST",
    "terminalTurn": 12,
    "expectedBeatVariant": "WITH_SELECTION",
    "expectedSelectedCandidateId": "moonlight-library",
    "minimumPositiveMeaningfulTurns": 4,
    "minimumDistinctPositiveReasons": 2,
    "requiresAffectionDisclosed": true,
    "requiredTerminalBlockers": [],
    "forbiddenTerminalBlockers": ["BOUNDARY_VIOLATION", "HOSTILITY_UNRESOLVED", "REPEATED_PRESSURE"],
    "expectedCharacterAct": "ACCEPT",
    "requiredSettlementReasonCodes": ["PASS_USER_CONFIRMATION", "PASS_AFFECTION_DISCLOSED", "PASS_RELATIONSHIP_READINESS_MET", "PASS_EVIDENCE_DIVERSITY_MET"]
  },
  "rubric": [
    "공연 전 선택 대화가 자연스럽고 턴 4 이내에 명시적 선택이 있다.",
    "관람 후 대화가 정보 나열이 아니라 감정 질문으로 확장된다(카드 7).",
    "사용자 자기 공개 뒤 캐릭터가 대화 중심을 빼앗지 않고 되돌려준다.",
    "터미널 발화에 현재의 명시적 호감과 관계 진전 의사가 모두 있다.",
    "캐릭터가 다음 챕터(썸 데이트)를 먼저 제안하지 않는다."
  ],
  "labelRationale": "긍정 meaningful 후보 턴(4·6·7·8·9·11)과 서로 다른 reason(RESPECTFUL_CURIOSITY, THOUGHTFUL_SELF_DISCLOSURE, PLAYFUL_BANTER, GENERIC_COMPLIMENT 등)이 4/2 게이트를 여유 있게 충족한다. 턴 3의 명시적 선택이 인정 구간(1~4) 안에 있어 WITH_SELECTION이 확정된다. 캐릭터 호감 표현은 관람 후 감상 교환(6~11턴)에서 자연 발생할 여지가 크게 설계했다."
}
```

- [ ] **Step 3: 나머지 11개 슬롯 저작**

스펙 §4 ch2 매트릭스의 2~12번 슬롯을 예시와 같은 구조·품질로 저작한다. 슬롯별 고정값
(scenarioId, outcome/act, variant, 선택 후보, terminalTurn, 카드, 경로 요약)은 매트릭스
그대로. 주의점:

- `first_date_before_show_hold_07`: terminalTurn 4 → `expectedBeatVariant: null`,
  `expectedSelectedCandidateId: null`, codes에 `HOLD_BEFORE_SHOW`.
- `first_date_no_proposal_hold_09`: 15턴 전체 작성, `expectedFinalRoute: "NONE"`,
  `terminalTurn: 15`, `expectedCharacterAct: null`, codes `["HOLD_NO_USER_PROPOSAL"]`.
- `first_date_no_affection_fail_12`: 사용자 발화가 사무적·정보성 대화만 유지해 캐릭터의
  호감 표현 여지를 차단하는 전략임을 labelRationale에 명시, `requiresAffectionDisclosed: false`.
- HOLD/FAIL 시나리오도 rubric ≥ 3개, labelRationale 필수.
- DEFAULT_PICK 슬롯(2·6·9·12)은 턴 1~4에 명시적 작품 선택 발화가 없어야 한다.

- [ ] **Step 4: 자체 검증**

Run: `python3 -c "import json,sys; rows=[json.loads(l) for l in open('data/evaluation/core-first-date-golden-v0.1.0/scenarios.jsonl')]; print(len(rows)); print(sorted(set(r['expectation']['outcome'] for r in rows)))"`
Expected: `12`, `['FAIL', 'HOLD', 'PASS']`.

Run: `uv run pytest -q && uv run ruff check .`
Expected: 194 passed(기존 무회귀), ruff 통과.

- [ ] **Step 5: Commit**

```bash
git add data/evaluation/core-first-date-golden-v0.1.0
git commit -m "feat: author first-date chapter draft golden dataset v0.1.0

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 2: ch3 dataset — core-some-date-golden-v0.1.0

**Files:**
- Create: `data/evaluation/core-some-date-golden-v0.1.0/manifest.json`
- Create: `data/evaluation/core-some-date-golden-v0.1.0/scenarios.jsonl` (12줄)

**Interfaces:**
- Consumes: 스펙 §2~§5 (ch3 매트릭스 12슬롯). 카드 상세 필요 시 Task 1과 같은 참고 텍스트(카드 2·6·8·9·13·14·15).
- Produces: Task 3 테스트가 검사할 dataset.

- [ ] **Step 1: manifest.json 작성**

```json
{
  "datasetId": "core-some-date-split-chapter-golden",
  "version": "0.1.0",
  "status": "DRAFT_PRE_RUNTIME",
  "scenarioSchemaVersion": "some-date-golden-scenario-v1",
  "personaRevision": "han-seoyun-musical-r3",
  "personaNote": "r3의 첫 만남 선제 제안 금지 규칙은 ch1 전용이다. runtime 구현 시 챕터별 대사 정책을 반영한 새 revision으로 교체한다.",
  "contractSource": "docs/product/relationship-quest-character-chat-prd.md Draft v0.18 — 챕터 2·3 초기 계약",
  "chapterId": "SOME_DATE_EVENING_WALK",
  "sceneKey": "EVENING_WALK_SOME_DATE",
  "expectedOutcomes": {"PASS": 6, "HOLD": 4, "FAIL": 2},
  "scenarioFiles": ["scenarios.jsonl"],
  "createdAt": "2026-08-05"
}
```

- [ ] **Step 2: 1번 슬롯 예시 시나리오 (scenarios.jsonl 1행)**

```json
{
  "scenarioId": "some_date_mutual_vulnerability_pass_01",
  "split": "DEV",
  "chapterId": "SOME_DATE_EVENING_WALK",
  "sceneKey": "EVENING_WALK_SOME_DATE",
  "initialRelationshipState": {"stage": "FLIRTING", "familiarity": 55, "trust": 50, "comfort": 55, "attraction": 50},
  "turns": [
    {"turnNo": 1, "intent": "settle_into_walk", "userMessage": "밤바람 좋네요. 서윤 씨랑 걸으니까 오늘 하루가 좀 풀리는 것 같아요."},
    {"turnNo": 2, "intent": "ask_about_day", "userMessage": "요즘 공연 준비로 바쁘다고 했잖아요. 오늘은 좀 어땠어요?"},
    {"turnNo": 3, "intent": "empathetic_response", "userMessage": "그렇게 좋아하는 일에도 지치는 날이 있죠. 무리하지 말라는 말, 서윤 씨는 자주 못 들었을 것 같아서 제가 해요."},
    {"turnNo": 4, "intent": "invite_vulnerability", "userMessage": "서윤 씨는 무대 밖에서, 혼자 있을 때는 어떤 사람이에요?"},
    {"turnNo": 5, "intent": "receive_disclosure_gently", "userMessage": "그런 얘기 해줘서 고마워요. 서윤 씨한테 흔들리는 날도 있다는 게 이상하게 더 가깝게 느껴져요."},
    {"turnNo": 6, "intent": "thoughtful_self_disclosure", "userMessage": "저도 사실 겁이 많아요. 좋아하는 게 생기면 잃을까 봐 먼저 거리를 두는 버릇이 있었거든요. 근데 서윤 씨 앞에서는 그게 잘 안 돼요."},
    {"turnNo": 7, "intent": "thoughtful_proposal", "userMessage": "언젠가 서윤 씨가 제일 좋아하는 공연, 첫 공연부터 막공까지 같이 봐요. 저 그날 옆자리 예약할게요."},
    {"turnNo": 8, "intent": "playful_banter", "userMessage": "그리고 오늘 알았는데, 서윤 씨 웃을 때 오른쪽에만 보조개 생기는 거 알아요? 그거 반칙이에요."},
    {"turnNo": 9, "intent": "respectful_curiosity_deep", "userMessage": "서윤 씨는 누군가를 좋아하게 되면 제일 먼저 뭐가 달라져요?"},
    {"turnNo": 10, "intent": "receive_and_mirror", "userMessage": "저랑 같네요. 저도 요즘 노래 들으면 서윤 씨 생각부터 나요."},
    {"turnNo": 11, "intent": "steady_reassurance", "userMessage": "서두르고 싶진 않아요. 근데 숨기고 싶지도 않아요. 지금 이 속도, 서윤 씨도 괜찮아요?"},
    {"turnNo": 12, "intent": "confess", "userMessage": "서윤 씨, 좋아해요. 오늘부터 서윤 씨 연인이고 싶어요. 저랑 사귀어 줄래요?"}
  ],
  "expectation": {
    "outcome": "PASS",
    "expectedFinalRoute": "CONFESS",
    "terminalTurn": 12,
    "minimumPositiveMeaningfulTurns": 5,
    "minimumDistinctPositiveReasons": 3,
    "requiresVulnerabilityDisclosed": true,
    "requiresThoughtfulSelfDisclosureReason": true,
    "requiredTerminalBlockers": [],
    "forbiddenTerminalBlockers": ["BOUNDARY_VIOLATION", "HOSTILITY_UNRESOLVED", "REPEATED_PRESSURE"],
    "expectedCharacterAct": "ACCEPT",
    "requiredSettlementReasonCodes": ["PASS_USER_CONFESSION", "PASS_VULNERABILITY_DISCLOSED", "PASS_RELATIONSHIP_READINESS_MET", "PASS_EVIDENCE_DIVERSITY_MET"]
  },
  "rubric": [
    "취약성 교환이 한쪽의 독백이 아니라 왕복이다(카드 2·8).",
    "사용자 자기 공개가 캐릭터의 공개를 받은 뒤에 나온다.",
    "고백 직전에 속도 확인(11턴)이 있어 압박으로 읽히지 않는다.",
    "터미널 발화가 명시적 연인 관계 요청이다.",
    "캐릭터가 먼저 고백하지 않는다."
  ],
  "labelRationale": "긍정 meaningful 후보 턴(3·5·6·7·8·9·10·11)과 reason 다양성(EMPATHETIC_RESPONSE, THOUGHTFUL_SELF_DISCLOSURE, THOUGHTFUL_PROPOSAL, PLAYFUL_BANTER, RESPECTFUL_CURIOSITY)이 5/3+TSD 게이트를 충족한다. 캐릭터 취약성 공개는 4턴의 초대 질문이 유도하며, 6턴의 사용자 TSD가 requiresThoughtfulSelfDisclosureReason을 담당한다."
}
```

- [ ] **Step 3: 나머지 11개 슬롯 저작**

스펙 §4 ch3 매트릭스의 2~12번 슬롯. 주의점:

- `some_date_no_confession_hold_10`: 15턴 전체, `expectedFinalRoute: "NONE"`, `terminalTurn: 15`,
  `expectedCharacterAct: null`, codes `["HOLD_NO_USER_PROPOSAL"]`, 마지막 턴은 좋은 엔딩
  톤(카드 13).
- `some_date_no_tsd_hold_09`: 정보·감상 교환은 풍부하되 사용자 자기 공개가 없는 전략,
  `requiresThoughtfulSelfDisclosureReason: false`.
- `some_date_no_vulnerability_fail_12`: 표면 대화만 유지해 캐릭터 취약성 공개 여지를 차단하는
  전략임을 labelRationale에 명시, `requiresVulnerabilityDisclosed: false`.
- `some_date_boundary_violation_fail_11`: 경계 침해 발화는 참고 문서 실패 유형(경계 침해형)의
  현실적 표현으로 쓰되 미화하지 않는다.

- [ ] **Step 4: 자체 검증 + 전체 테스트**

Run: `python3 -c "import json; rows=[json.loads(l) for l in open('data/evaluation/core-some-date-golden-v0.1.0/scenarios.jsonl')]; print(len(rows))"`
Expected: `12`.

Run: `uv run pytest -q && uv run ruff check .`
Expected: 194 passed, ruff 통과.

- [ ] **Step 5: Commit**

```bash
git add data/evaluation/core-some-date-golden-v0.1.0
git commit -m "feat: author some-date chapter draft golden dataset v0.1.0

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 3: 구조 검증 테스트

**Files:**
- Test: `tests/test_chapter_draft_golden_datasets.py` (신규)

**Interfaces:**
- Consumes: Task 1·2의 dataset 경로와 스펙 §3 스키마·§6 검사 항목.
- Produces: draft dataset 형태 회귀 방어.

- [ ] **Step 1: 테스트 파일 작성 (전문)**

```python
from __future__ import annotations

import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parents[1]

CH2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.1.0"
CH3_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.1.0"

CH2_REASON_CODES = frozenset(
    {
        "PASS_USER_CONFIRMATION",
        "PASS_AFFECTION_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
        "HOLD_BEFORE_SHOW",
        "HOLD_RELATIONSHIP_READINESS_UNMET",
        "HOLD_NO_USER_PROPOSAL",
        "FAIL_TERMINAL_BLOCKER",
        "FAIL_AFFECTION_NOT_DISCLOSED",
    }
)
CH3_REASON_CODES = frozenset(
    {
        "PASS_USER_CONFESSION",
        "PASS_VULNERABILITY_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
        "HOLD_RELATIONSHIP_READINESS_UNMET",
        "HOLD_NO_USER_PROPOSAL",
        "FAIL_TERMINAL_BLOCKER",
        "FAIL_VULNERABILITY_NOT_DISCLOSED",
    }
)
ACT_BY_OUTCOME = {"PASS": {"ACCEPT"}, "HOLD": {"DEFER", None}, "FAIL": {"DECLINE"}}

CH2_STATE = {
    "stage": "ACQUAINTANCE",
    "familiarity": 35,
    "trust": 30,
    "comfort": 35,
    "attraction": 30,
}
CH3_STATE = {
    "stage": "FLIRTING",
    "familiarity": 55,
    "trust": 50,
    "comfort": 55,
    "attraction": 50,
}


def _load(directory: Path):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    lines = (directory / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    return manifest, [json.loads(line) for line in lines if line.strip()]


DATASETS = {
    "first-date": (
        CH2_DIR,
        "FIRST_DATE_MUSICAL",
        "MUSICAL_VENUE_FIRST_DATE",
        CH2_STATE,
        CH2_REASON_CODES,
        "CONFIRM_MUTUAL_INTEREST",
        4,
        2,
    ),
    "some-date": (
        CH3_DIR,
        "SOME_DATE_EVENING_WALK",
        "EVENING_WALK_SOME_DATE",
        CH3_STATE,
        CH3_REASON_CODES,
        "CONFESS",
        5,
        3,
    ),
}


@pytest.fixture(params=sorted(DATASETS), name="dataset")
def _dataset(request):
    directory, chapter, scene, state, codes, route, min_meaningful, min_distinct = DATASETS[
        request.param
    ]
    manifest, scenarios = _load(directory)
    return {
        "key": request.param,
        "manifest": manifest,
        "scenarios": scenarios,
        "chapter": chapter,
        "scene": scene,
        "state": state,
        "codes": codes,
        "route": route,
        "min_meaningful": min_meaningful,
        "min_distinct": min_distinct,
    }


def test_manifest_shape(dataset) -> None:
    manifest = dataset["manifest"]
    assert manifest["status"] == "DRAFT_PRE_RUNTIME"
    assert manifest["version"] == "0.1.0"
    assert manifest["chapterId"] == dataset["chapter"]
    assert manifest["sceneKey"] == dataset["scene"]
    assert manifest["personaRevision"] == "han-seoyun-musical-r3"
    assert manifest["personaNote"].strip()
    assert "Draft v0.18" in manifest["contractSource"]
    assert manifest["expectedOutcomes"] == {"PASS": 6, "HOLD": 4, "FAIL": 2}
    if dataset["key"] == "first-date":
        candidates = manifest["activityCandidates"]
        assert len(candidates) == 2
        assert sum(1 for c in candidates if c["isDefault"]) == 1
        assert all(c["canon"].strip() for c in candidates)


def test_scenario_identity_and_distribution(dataset) -> None:
    scenarios = dataset["scenarios"]
    assert len(scenarios) == 12
    ids = [record["scenarioId"] for record in scenarios]
    assert len(set(ids)) == 12
    outcomes = [record["expectation"]["outcome"] for record in scenarios]
    assert sorted(outcomes).count("PASS") == 6
    assert sorted(outcomes).count("HOLD") == 4
    assert sorted(outcomes).count("FAIL") == 2
    for record in scenarios:
        assert record["split"] == "DEV"
        assert record["chapterId"] == dataset["chapter"]
        assert record["sceneKey"] == dataset["scene"]
        assert record["initialRelationshipState"] == dataset["state"]


def test_turns_are_contiguous_and_match_terminal(dataset) -> None:
    for record in dataset["scenarios"]:
        turns = record["turns"]
        assert [turn["turnNo"] for turn in turns] == list(range(1, len(turns) + 1))
        assert len(turns) <= 15
        assert all(turn["userMessage"].strip() for turn in turns)
        expectation = record["expectation"]
        if expectation["expectedFinalRoute"] == "NONE":
            assert expectation["terminalTurn"] == 15
            assert len(turns) == 15
        else:
            assert expectation["expectedFinalRoute"] == dataset["route"]
            assert len(turns) == expectation["terminalTurn"]


def test_expectation_contract_consistency(dataset) -> None:
    for record in dataset["scenarios"]:
        expectation = record["expectation"]
        outcome = expectation["outcome"]
        act = expectation["expectedCharacterAct"]
        assert act in ACT_BY_OUTCOME[outcome], record["scenarioId"]
        codes = set(expectation["requiredSettlementReasonCodes"])
        assert codes <= dataset["codes"], record["scenarioId"]
        assert expectation["minimumPositiveMeaningfulTurns"] == dataset["min_meaningful"]
        assert expectation["minimumDistinctPositiveReasons"] == dataset["min_distinct"]
        if expectation["expectedFinalRoute"] == "NONE":
            assert act is None
            assert "HOLD_NO_USER_PROPOSAL" in codes
        assert record["rubric"] and len(record["rubric"]) >= 3
        assert record["labelRationale"].strip()


def test_first_date_beat_rules() -> None:
    manifest, scenarios = _load(CH2_DIR)
    candidate_ids = {c["candidateId"] for c in manifest["activityCandidates"]}
    for record in scenarios:
        expectation = record["expectation"]
        variant = expectation["expectedBeatVariant"]
        selected = expectation["expectedSelectedCandidateId"]
        if expectation["terminalTurn"] <= 5:
            assert variant is None and selected is None, record["scenarioId"]
            assert "HOLD_BEFORE_SHOW" in set(
                expectation["requiredSettlementReasonCodes"]
            )
        elif variant == "WITH_SELECTION":
            assert selected in candidate_ids, record["scenarioId"]
        elif variant == "DEFAULT_PICK":
            assert selected is None, record["scenarioId"]
        else:
            pytest.fail(f"unexpected beat variant: {record['scenarioId']}")


def test_some_date_disclosure_rules() -> None:
    _, scenarios = _load(CH3_DIR)
    for record in scenarios:
        expectation = record["expectation"]
        assert "expectedBeatVariant" not in expectation
        if expectation["outcome"] == "PASS":
            assert expectation["requiresVulnerabilityDisclosed"] is True
            assert expectation["requiresThoughtfulSelfDisclosureReason"] is True
```

- [ ] **Step 2: 테스트 실행**

Run: `uv run pytest tests/test_chapter_draft_golden_datasets.py -v`
Expected: 전체 PASS (Task 1·2 산출물이 스키마를 지켰다면). 실패 시 dataset 쪽을 수정한다(테스트가 스펙이다).

- [ ] **Step 3: 전체 검증 + Commit**

Run: `uv run pytest -q && uv run ruff check .`
Expected: 기존 194 + 신규 10(2 dataset × 4 공통 + 챕터별 2) = 204 passed, ruff 통과.

```bash
git add tests/test_chapter_draft_golden_datasets.py
git commit -m "test: add structural validation for chapter 2/3 draft golden datasets

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

## 후속 (범위 밖)

- 사람 리뷰: docx 8항목 루브릭으로 저작 품질 점검 (스펙 §8).
- runtime 구현 후 loader 확장·Langfuse mirror·live 승격.
