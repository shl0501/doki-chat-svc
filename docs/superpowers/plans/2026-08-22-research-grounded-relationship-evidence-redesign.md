# Research-Grounded Relationship Evidence Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the current 13-code, LLM-selected axis/magnitude model with a versioned 14-reason parallel evidence model whose semantic duplicate decisions come from the assessor and whose effects, settlement credit, and blockers are resolved deterministically.

**Architecture:** The assessor v2 wire emits grounded `RelationshipSignalCandidate` values over the committed current exchange plus full chapter history. A new immutable relationship-rules-v3 catalog derives effect, primary reason, axis telemetry, turn credit, and blockers; old assessment wires and rule engines remain replayable. Settlement reads credited growth evidence rather than absolute axis scores and uses a common 3-growth/2-reason/1-dyadic gate without turn-position requirements.

**Tech Stack:** Python 3.12, dataclasses/StrEnum, strict JSON Schema structured outputs, pytest, SQLAlchemy/PostgreSQL JSONB, file-backed versioned content, `relationship-quest-eval`.

**Spec:** `docs/superpowers/specs/2026-08-22-research-grounded-relationship-evidence-redesign-design.md`

## Global Constraints

- Preserve byte and replay compatibility for `relationship-rules-v1`, `relationship-rules-v2`, `turn-assessment-v1`, existing prompt versions, persisted assessment payloads, and historical evidence digests.
- New runs use `relationship-rules-v3`, `core-relationship-rules-v3`, `assessorVocabulary: "v4"`, and `turn-assessment-v2`; never repoint an existing version string.
- The assessor may use the full current-chapter history, but every scored candidate must ground `currentUserEvidence` in the current user message.
- The LLM owns semantic `NEW | EXTENSION | DUPLICATE`; the engine owns deterministic validation, resolution, credit, axis telemetry, and blocker application.
- Same-reason repetition is not automatically duplicate. The v3 path does not use v1/v2 novelty damping.
- One exchange earns at most one growth-turn credit even when multiple growth labels are retained.
- The taxonomy is parallel. No global relationship-stage sequence or turn-range signal schedule may be introduced.
- The 15-turn limit remains a timeout. Narrative beats may occur, but relationship readiness does not depend on signal timing.
- Existing user modifications under `packages/relationship-quest-eval` must be preserved and reconciled rather than overwritten.

---

## File map

### New files

- `src/relationship_quest_chat/domain/relationship/signals.py` — v3 evidence enums, candidates, rules, priority, and fixed axis vectors.
- `tests/test_relationship_evidence_rules_v3.py` — immutable 14-code catalog and priority tests.
- `tests/test_turn_assessment_v2.py` — v2 schema and grounding/duplicate validation tests.
- `tests/test_relationship_evidence_engine_v3.py` — deterministic signal resolution tests.
- `tests/test_relationship_evidence_settlement_v3.py` — 3/2/1 readiness and blocker tests.
- `migrations/versions/0014_relationship_signal_events.py` — additive `SIGNAL` event-kind support.
- `data/prompt_frames/split-frame-r5-v3.json` — shared research-grounded semantics and duplicate policy.
- `data/evaluation/relationship-evidence-v3-golden-v1.0.0/manifest.json` — evaluation manifest.
- `data/evaluation/relationship-evidence-v3-golden-v1.0.0/cases.jsonl` — per-reason, collision, duplicate, and order cases.
- `packages/relationship-quest-eval/src/relationship_quest_eval/relationship_evidence_v3.py` — dataset loader and metrics.
- `packages/relationship-quest-eval/tests/test_relationship_evidence_v3.py` — evaluation-loader tests.

### Existing files changed

- `src/relationship_quest_chat/domain/relationship/models.py`
- `src/relationship_quest_chat/domain/relationship/rules.py`
- `src/relationship_quest_chat/domain/relationship/engine.py`
- `src/relationship_quest_chat/domain/relationship/evidence.py`
- `src/relationship_quest_chat/domain/assessment/models.py`
- `src/relationship_quest_chat/domain/chapter_output_contracts.py`
- `src/relationship_quest_chat/domain/prompting/bundles.py`
- `src/relationship_quest_chat/domain/prompting/split.py`
- `src/relationship_quest_chat/application/chapter_runtime.py`
- `src/relationship_quest_chat/application/chapter_generation.py`
- `src/relationship_quest_chat/application/pipeline.py`
- `src/relationship_quest_chat/domain/chapter/contract.py`
- `src/relationship_quest_chat/domain/chapter/settlement.py`
- `src/relationship_quest_chat/adapters/storage/chapter_serde.py`
- `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- `packages/relationship-quest-eval/src/relationship_quest_eval/cli.py`
- six new split-prompt-bundle revision files and six new chapter-definition revision files under `data/`
- `data/pointers/content-pointers-v1.json` only at the final promotion step

---

### Task 1: Add the immutable v3 signal catalog

**Files:**
- Create: `src/relationship_quest_chat/domain/relationship/signals.py`
- Modify: `src/relationship_quest_chat/domain/relationship/rules.py`
- Modify: `src/relationship_quest_chat/domain/relationship/models.py`
- Test: `tests/test_relationship_evidence_rules_v3.py`

**Interfaces:**
- Produces: `RelationshipEffect`, `EvidenceType`, `EvidenceNovelty`, `RelationshipSignalCandidate`, `EvidenceRule`, `RelationshipEvidenceRuleSet.v3()`, and `RelationshipEvidenceRuleSet.for_version(version)`.
- Preserves: `RelationshipRuleSet.bootstrap()`, `RelationshipRuleSet.v2()`, and their current `for_version` behavior.

- [ ] **Step 1: Write catalog-shape and immutability tests**

```python
from relationship_quest_chat.domain.relationship.signals import (
    EvidenceNovelty,
    EvidenceType,
    RelationshipEffect,
    RelationshipEvidenceRuleSet,
    RelationshipSignalCandidate,
)


EXPECTED = (
    "FOLLOW_UP_CURIOSITY",
    "RECIPROCAL_SELF_DISCLOSURE",
    "PERCEIVED_RESPONSIVENESS",
    "CONVERSATIONAL_ALIGNMENT",
    "SHARED_POSITIVE_AFFECT",
    "RECIPROCAL_INTEREST",
    "RECIPROCAL_FLIRTATION",
    "MAINTENANCE",
    "REPAIR",
    "NO_MATERIAL_IMPACT",
    "DISENGAGEMENT",
    "INVALIDATION",
    "BOUNDARY_VIOLATION",
    "HOSTILITY_OR_CONTEMPT",
)


def test_v3_catalog_has_exact_approved_codes() -> None:
    rules = RelationshipEvidenceRuleSet.v3()
    assert rules.version == "core-relationship-rules-v3"
    assert tuple(rule.code for rule in rules.reason_rules) == EXPECTED


def test_duplicate_candidate_requires_an_earlier_turn() -> None:
    candidate = RelationshipSignalCandidate(
        reason_code="PERCEIVED_RESPONSIVENESS",
        evidence_type=EvidenceType.HISTORY_CONFIRMED,
        novelty=EvidenceNovelty.DUPLICATE,
        current_user_evidence="그때 정말 힘들었겠네",
        duplicate_of_turn=2,
    )
    assert candidate.duplicate_of_turn == 2


def test_dyadic_growth_set_is_explicit() -> None:
    rules = RelationshipEvidenceRuleSet.v3()
    assert rules.reason("RECIPROCAL_FLIRTATION").dyadic is True
    assert rules.reason("FOLLOW_UP_CURIOSITY").dyadic is False
    assert rules.reason("BOUNDARY_VIOLATION").effect is RelationshipEffect.RUPTURE
```

- [ ] **Step 2: Run the new test and verify collection fails**

Run: `uv run pytest tests/test_relationship_evidence_rules_v3.py -q`

Expected: FAIL because `relationship.signals` does not exist.

- [ ] **Step 3: Implement v3 enums, candidates, and fixed rule vectors**

```python
class RelationshipEffect(StrEnum):
    GROWTH = "GROWTH"
    MAINTENANCE = "MAINTENANCE"
    REPAIR = "REPAIR"
    STRAIN = "STRAIN"
    RUPTURE = "RUPTURE"
    NO_IMPACT = "NO_IMPACT"


class EvidenceType(StrEnum):
    DIRECT = "DIRECT"
    HISTORY_CONFIRMED = "HISTORY_CONFIRMED"
    ACCUMULATED = "ACCUMULATED"


class EvidenceNovelty(StrEnum):
    NEW = "NEW"
    EXTENSION = "EXTENSION"
    DUPLICATE = "DUPLICATE"


@dataclass(frozen=True, slots=True)
class RelationshipSignalCandidate:
    reason_code: str
    evidence_type: EvidenceType
    novelty: EvidenceNovelty
    current_user_evidence: str
    current_character_evidence: str | None = None
    history_evidence: str | None = None
    duplicate_of_turn: int | None = None

    def __post_init__(self) -> None:
        if not self.current_user_evidence.strip():
            raise ValueError("current_user_evidence must not be empty")
        if self.novelty is EvidenceNovelty.DUPLICATE:
            if self.duplicate_of_turn is None or self.duplicate_of_turn <= 0:
                raise ValueError("DUPLICATE requires duplicate_of_turn")
        elif self.duplicate_of_turn is not None:
            raise ValueError("only DUPLICATE may name duplicate_of_turn")
```

Author `EvidenceRule.axis_deltas` with these exact vectors:

```python
{
    "FOLLOW_UP_CURIOSITY": {FAMILIARITY: 2},
    "RECIPROCAL_SELF_DISCLOSURE": {TRUST: 5},
    "PERCEIVED_RESPONSIVENESS": {TRUST: 5},
    "CONVERSATIONAL_ALIGNMENT": {COMFORT: 2},
    "SHARED_POSITIVE_AFFECT": {COMFORT: 5},
    "RECIPROCAL_INTEREST": {ATTRACTION: 5},
    "RECIPROCAL_FLIRTATION": {ATTRACTION: 5},
    "MAINTENANCE": {},
    "REPAIR": {},
    "NO_MATERIAL_IMPACT": {},
    "DISENGAGEMENT": {FAMILIARITY: -2, COMFORT: -2},
    "INVALIDATION": {TRUST: -5, COMFORT: -2},
    "BOUNDARY_VIOLATION": {TRUST: -9, COMFORT: -5, ATTRACTION: -5},
    "HOSTILITY_OR_CONTEMPT": {TRUST: -9, COMFORT: -9, ATTRACTION: -5},
}
```

Set growth primary priority to:

```python
(
    "RECIPROCAL_FLIRTATION",
    "RECIPROCAL_INTEREST",
    "RECIPROCAL_SELF_DISCLOSURE",
    "PERCEIVED_RESPONSIVENESS",
    "SHARED_POSITIVE_AFFECT",
    "CONVERSATIONAL_ALIGNMENT",
    "FOLLOW_UP_CURIOSITY",
)
```

- [ ] **Step 4: Add published-version resolution without modifying old versions**

```python
@classmethod
def for_version(cls, version: str) -> RelationshipEvidenceRuleSet:
    if version == "relationship-rules-v3":
        return cls.v3()
    raise RelationshipRuleViolation(
        f"unknown relationship evidence rule set version: {version!r}"
    )
```

Do not route v1/v2 through this class; their existing `RelationshipRuleSet` remains the replay owner.

- [ ] **Step 5: Run catalog and legacy-rule tests**

Run: `uv run pytest tests/test_relationship_evidence_rules_v3.py tests/test_relationship_rules_v2.py tests/test_relationship_rules_resolver.py -q`

Expected: PASS.

- [ ] **Step 6: Commit the catalog**

```bash
git add src/relationship_quest_chat/domain/relationship/signals.py \
  src/relationship_quest_chat/domain/relationship/rules.py \
  src/relationship_quest_chat/domain/relationship/models.py \
  tests/test_relationship_evidence_rules_v3.py
git commit -m "feat: add research grounded relationship signal catalog"
```

---

### Task 2: Introduce `turn-assessment-v2` and grounded semantic novelty

**Files:**
- Modify: `src/relationship_quest_chat/domain/assessment/models.py`
- Modify: `src/relationship_quest_chat/domain/chapter_output_contracts.py`
- Modify: `src/relationship_quest_chat/application/chapter_generation.py`
- Test: `tests/test_turn_assessment_v2.py`
- Test: `tests/test_split_output_contracts.py`

**Interfaces:**
- Consumes: `RelationshipSignalCandidate` and `RelationshipEvidenceRuleSet` from Task 1.
- Produces: `TURN_ASSESSMENT_SCHEMA_VERSION_V2`, `turn_assessment_v2_json_schema_for(rules, include_candidate_id=False)`, and `TurnAssessmentValidator.validate(..., history=())`.

- [ ] **Step 1: Write a valid reciprocal-flirtation wire test**

```python
def test_v2_accepts_character_confirmed_reciprocal_flirtation() -> None:
    payload = {
        "schemaVersion": "turn-assessment-v2",
        "relationshipSignals": [{
            "reasonCode": "RECIPROCAL_FLIRTATION",
            "evidenceType": "DIRECT",
            "novelty": "NEW",
            "currentUserEvidence": "너한테 잘 보이려고",
            "currentCharacterEvidence": "나만 그런 게 아니었네요",
            "historyEvidence": None,
            "duplicateOfTurn": None,
        }],
        "topicEventCandidates": [],
    }
    assessment = validator_v3().validate(
        payload,
        user_message="너한테 잘 보이려고 신경 썼어.",
        character_dialogue="나만 그런 게 아니었네요.",
        history=(),
    )
    assert assessment.relationship_signals[0].reason_code == "RECIPROCAL_FLIRTATION"
```

- [ ] **Step 2: Write duplicate and grounding rejection tests**

```python
@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"currentUserEvidence": "없는 문장"}, "SIGNAL_USER_EVIDENCE_NOT_GROUNDED"),
        ({"novelty": "DUPLICATE", "duplicateOfTurn": None}, "DUPLICATE_TURN_REQUIRED"),
        ({"novelty": "NEW", "duplicateOfTurn": 1}, "DUPLICATE_TURN_FORBIDDEN"),
        ({"historyEvidence": "없는 과거"}, "SIGNAL_HISTORY_EVIDENCE_NOT_GROUNDED"),
    ],
)
def test_v2_rejects_invalid_signal_evidence(change: dict, code: str) -> None:
    payload = valid_v2_payload()
    payload["relationshipSignals"][0].update(change)
    with pytest.raises(SplitOutputValidationError) as error:
        validator_v3().validate(
            payload,
            user_message="현재 사용자 문장",
            character_dialogue="현재 캐릭터 문장",
            history=(ChatMessage(ChatRole.USER, "과거 사용자 문장"),),
        )
    assert error.value.codes == (code,)
```

- [ ] **Step 3: Verify the tests fail against the v1-only validator**

Run: `uv run pytest tests/test_turn_assessment_v2.py -q`

Expected: FAIL because the v2 schema and `relationshipSignals` model do not exist.

- [ ] **Step 4: Add the strict v2 response schema**

The v2 root has exactly these fields:

```python
{
    "schemaVersion": {"const": "turn-assessment-v2"},
    "relationshipSignals": {
        "type": "array",
        "maxItems": 3,
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "reasonCode", "evidenceType", "novelty",
                "currentUserEvidence", "currentCharacterEvidence",
                "historyEvidence", "duplicateOfTurn",
            ],
        },
    },
    "topicEventCandidates": TURN_ASSESSMENT_JSON_SCHEMA["properties"]["topicEventCandidates"],
}
```

Keep `TURN_ASSESSMENT_JSON_SCHEMA` and `FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA` byte-frozen.

- [ ] **Step 5: Extend `TurnAssessment` as a dual-wire domain value**

```python
TURN_ASSESSMENT_SCHEMA_VERSION_V2 = "turn-assessment-v2"

@dataclass(frozen=True, slots=True)
class TurnAssessment:
    impacts: tuple[ImpactProposal, ...] = ()
    flag_candidates: frozenset[str] = field(default_factory=frozenset)
    blocker_candidates: frozenset[str] = field(default_factory=frozenset)
    topic_event_candidates: tuple[TopicEventCandidate, ...] = ()
    meaningful: bool = False
    relationship_signals: tuple[RelationshipSignalCandidate, ...] = ()
    schema_version: str = TURN_ASSESSMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version == TURN_ASSESSMENT_SCHEMA_VERSION:
            if self.relationship_signals:
                raise ValueError("v1 assessment cannot carry relationship signals")
        elif self.schema_version == TURN_ASSESSMENT_SCHEMA_VERSION_V2:
            if self.impacts or self.flag_candidates or self.blocker_candidates:
                raise ValueError("v2 assessment cannot carry legacy impacts or candidates")
            if len(self.relationship_signals) > 3:
                raise ValueError("v2 assessment allows at most three signals")
        else:
            raise ValueError("unsupported turn assessment schema")
```

- [ ] **Step 6: Validate current and history evidence exactly**

Pass `prompt_input.history` from `ChapterModelPipeline.assess_turn` into the validator. Validate that `duplicateOfTurn < current turn number` by deriving prior ping-pong count as `len(history) // 2`; reject duplicate turn references outside `1..prior_turn_count`.

```python
history_texts = tuple(message.content for message in history)
if signal.history_evidence is not None and not any(
    signal.history_evidence in text for text in history_texts
):
    _fail(
        "SIGNAL_HISTORY_EVIDENCE_NOT_GROUNDED",
        f"$.relationshipSignals[{index}].historyEvidence",
        "history evidence must be an exact substring of an earlier message",
    )
```

- [ ] **Step 7: Run v2 and frozen-v1 contract tests**

Run: `uv run pytest tests/test_turn_assessment_v2.py tests/test_split_output_contracts.py tests/test_split_assessment_vocab_v2_schema.py -q`

Expected: PASS, including byte-frozen v1 schema assertions.

- [ ] **Step 8: Commit the new wire**

```bash
git add src/relationship_quest_chat/domain/assessment/models.py \
  src/relationship_quest_chat/domain/chapter_output_contracts.py \
  src/relationship_quest_chat/application/chapter_generation.py \
  tests/test_turn_assessment_v2.py tests/test_split_output_contracts.py
git commit -m "feat: add grounded relationship signal assessment wire"
```

---

### Task 3: Implement deterministic v3 signal resolution

**Files:**
- Modify: `src/relationship_quest_chat/domain/relationship/models.py`
- Modify: `src/relationship_quest_chat/domain/relationship/engine.py`
- Modify: `src/relationship_quest_chat/domain/relationship/evidence.py`
- Test: `tests/test_relationship_evidence_engine_v3.py`
- Test: `tests/test_relationship_engine.py`

**Interfaces:**
- Consumes: `RelationshipSignalCandidate` and v3 rules.
- Produces: `RelationshipEvidenceProposal`, `RelationshipEngine.apply_evidence(...)`, and v3 fields on `TurnEvidenceRecord`.

- [ ] **Step 1: Write duplicate, extension, and one-credit tests**

```python
def test_duplicate_is_audited_but_not_credited() -> None:
    transition = apply_v3(
        signal("PERCEIVED_RESPONSIVENESS", novelty="DUPLICATE", duplicate_of_turn=1),
        prior_turns=1,
    )
    assert transition.evidence.duplicate_reason_codes == frozenset(
        {"PERCEIVED_RESPONSIVENESS"}
    )
    assert transition.evidence.growth_credited is False
    assert transition.after.trust == transition.before.trust


def test_extension_of_same_reason_is_new_credit() -> None:
    transition = apply_v3(signal("PERCEIVED_RESPONSIVENESS", novelty="EXTENSION"))
    assert transition.evidence.growth_credited is True
    assert transition.after.trust == transition.before.trust + 5


def test_three_growth_labels_earn_one_growth_turn() -> None:
    transition = apply_v3(
        signal("FOLLOW_UP_CURIOSITY"),
        signal("RECIPROCAL_SELF_DISCLOSURE"),
        signal("PERCEIVED_RESPONSIVENESS"),
    )
    assert transition.evidence.growth_credited is True
    assert transition.evidence.reason_codes == frozenset({
        "FOLLOW_UP_CURIOSITY",
        "RECIPROCAL_SELF_DISCLOSURE",
        "PERCEIVED_RESPONSIVENESS",
    })
    assert transition.evidence.primary_reason_code == "RECIPROCAL_SELF_DISCLOSURE"
    assert len(transition.evidence.applied_impacts) == 1
```

- [ ] **Step 2: Write conflict and repair tests**

```python
def test_rupture_overrides_growth_without_erasing_raw_labels() -> None:
    transition = apply_v3(
        signal("FOLLOW_UP_CURIOSITY"),
        signal("BOUNDARY_VIOLATION"),
    )
    assert transition.evidence.effect is RelationshipEffect.RUPTURE
    assert transition.evidence.growth_credited is False
    assert "BOUNDARY_VIOLATION" in transition.after.blockers


def test_repair_clears_one_repairable_strain_and_awards_no_growth() -> None:
    state = replace(RelationshipState(), strains=frozenset({"INVALIDATION"}))
    transition = apply_v3(signal("REPAIR"), state=state)
    assert transition.after.strains == frozenset()
    assert transition.evidence.effect is RelationshipEffect.REPAIR
    assert transition.evidence.growth_credited is False
```

- [ ] **Step 3: Run tests and confirm missing v3 engine API**

Run: `uv run pytest tests/test_relationship_evidence_engine_v3.py -q`

Expected: FAIL because `apply_evidence` and v3 evidence fields do not exist.

- [ ] **Step 4: Add the v3 proposal and audit fields**

```python
@dataclass(frozen=True, slots=True)
class RelationshipEvidenceProposal:
    dialogue: str
    signals: tuple[RelationshipSignalCandidate, ...] = ()


# Append defaults to TurnEvidenceRecord so v1/v2 constructors remain valid.
effect: RelationshipEffect | None = None
primary_reason_code: str | None = None
duplicate_reason_codes: frozenset[str] = field(default_factory=frozenset)
growth_credited: bool = False
dyadic_growth: bool = False
```

Add `strains: frozenset[str] = field(default_factory=frozenset)` to `RelationshipState`.

- [ ] **Step 5: Implement parallel candidate filtering and precedence**

```python
active = tuple(
    candidate
    for candidate in proposal.signals
    if candidate.novelty is not EvidenceNovelty.DUPLICATE
)
duplicate_codes = frozenset(
    candidate.reason_code
    for candidate in proposal.signals
    if candidate.novelty is EvidenceNovelty.DUPLICATE
)
rules = tuple(self._evidence_rules.reason(candidate.reason_code) for candidate in active)
effect = self._resolve_effect(rules)
primary = self._evidence_rules.primary_reason(rule.code for rule in rules, effect=effect)
growth_credited = effect is RelationshipEffect.GROWTH
```

For v3, never read `state.recent_turn_reasons` to damp a same-reason candidate. Apply only the primary rule's fixed axis vector, clamp each score to `0..100`, and retain every candidate reason in `reason_codes` for diversity metrics.

- [ ] **Step 6: Derive strain and blockers**

```python
if effect is RelationshipEffect.STRAIN:
    strains = state.strains | {primary.code}
elif effect is RelationshipEffect.REPAIR:
    strains = frozenset(sorted(state.strains)[1:]) if state.strains else state.strains
else:
    strains = state.strains

if primary.code == "BOUNDARY_VIOLATION":
    blockers.add("BOUNDARY_VIOLATION")
elif primary.code == "HOSTILITY_OR_CONTEMPT":
    blockers.add("HOSTILITY_UNRESOLVED")
```

Count non-duplicate `BOUNDARY_VIOLATION` candidates in the last five v3 evidence records; add `REPEATED_PRESSURE` at the third occurrence. Do not count a duplicate candidate toward repetition.

- [ ] **Step 7: Version the ledger digest**

For v1/v2 records, retain the existing digest payload exactly. For v3 records append a `signal_evidence_v3` object containing effect, primary reason, duplicate reasons, growth credit, dyadic growth, and strains added/cleared. Assert with a golden digest test that an existing v2 fixture digest remains unchanged.

- [ ] **Step 8: Run v3 and legacy engine suites**

Run: `uv run pytest tests/test_relationship_evidence_engine_v3.py tests/test_relationship_engine.py tests/test_split_serde.py -q`

Expected: PASS.

- [ ] **Step 9: Commit deterministic resolution**

```bash
git add src/relationship_quest_chat/domain/relationship/models.py \
  src/relationship_quest_chat/domain/relationship/engine.py \
  src/relationship_quest_chat/domain/relationship/evidence.py \
  tests/test_relationship_evidence_engine_v3.py tests/test_relationship_engine.py \
  tests/test_split_serde.py
git commit -m "feat: resolve relationship signals deterministically"
```

---

### Task 4: Wire v3 runtime projection and dual-version persistence

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_runtime.py`
- Modify: `src/relationship_quest_chat/application/pipeline.py`
- Modify: `src/relationship_quest_chat/adapters/storage/chapter_serde.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Create: `migrations/versions/0014_relationship_signal_events.py`
- Test: `tests/test_split_serde.py`
- Test: `tests/test_chat_schema_migration.py`
- Test: `tests/test_postgres_engine.py`

**Interfaces:**
- Consumes: v1/v2 `TurnAssessment.impacts` and v2 `TurnAssessment.relationship_signals`.
- Produces: schema-version dispatch in `ChapterRuntime._project_contiguous`, dual-read assessment JSONB, and additive `SIGNAL` relationship-event rows.

- [ ] **Step 1: Write v2 assessment round-trip tests**

```python
def test_turn_assessment_v2_payload_round_trip() -> None:
    original = TurnAssessment(
        relationship_signals=(signal("RECIPROCAL_INTEREST"),),
        schema_version="turn-assessment-v2",
    )
    payload = turn_assessment_to_payload(original)
    assert payload == {
        "schemaVersion": "turn-assessment-v2",
        "relationshipSignals": [{
            "reasonCode": "RECIPROCAL_INTEREST",
            "evidenceType": "DIRECT",
            "novelty": "NEW",
            "currentUserEvidence": "다시 만나고 싶어",
            "currentCharacterEvidence": None,
            "historyEvidence": None,
            "duplicateOfTurn": None,
        }],
        "topicEventCandidates": [],
    }
    assert turn_assessment_from_payload(payload) == original
```

- [ ] **Step 2: Write a mixed historical/new-run rehydration test**

Create two independent snapshots, one pinned to `relationship-rules-v2` with `turn-assessment-v1`, and one pinned to `relationship-rules-v3` with `turn-assessment-v2`. Serialize and rehydrate each separately; assert each state, evidence ledger, and digest round-trips exactly. Do not create a single ledger containing mixed rule versions.

- [ ] **Step 3: Run serde tests and confirm v2 payload failure**

Run: `uv run pytest tests/test_split_serde.py -q`

Expected: FAIL because serde assumes `impacts`, flags, blockers, and meaningful.

- [ ] **Step 4: Branch serde by `schemaVersion`**

```python
def turn_assessment_to_payload(assessment: TurnAssessment) -> dict:
    if assessment.schema_version == "turn-assessment-v2":
        return {
            "schemaVersion": assessment.schema_version,
            "relationshipSignals": [signal_to_payload(value) for value in assessment.relationship_signals],
            "topicEventCandidates": topic_candidates_to_payload(
                assessment.topic_event_candidates
            ),
        }
    return legacy_turn_assessment_to_payload(assessment)
```

Mirror this branch in `turn_assessment_from_payload`. Keep the legacy payload keys and ordering unchanged.

- [ ] **Step 5: Dispatch runtime projection by assessment schema**

```python
if assessment.schema_version == "turn-assessment-v2":
    transition = relationship_engine.apply_evidence(
        run_id=snapshot.run_id,
        turn_no=turn_no,
        state=state,
        proposal=assessment.relationship_evidence_proposal(
            dialogue=turn.character_dialogue
        ),
    )
else:
    transition = relationship_engine.apply(
        run_id=snapshot.run_id,
        turn_no=turn_no,
        state=state,
        proposal=assessment.relationship_proposal(dialogue=turn.character_dialogue),
    )
```

Construct `RelationshipEngine` with the run-pinned legacy rules or v3 evidence rules in `application/pipeline.py`; reject mismatched assessment schema/rule-set pairs before model invocation.

- [ ] **Step 6: Add `SIGNAL` event-kind migration**

In migration `0014_relationship_signal_events.py`, replace `ck_relationship_events_kind` with:

```sql
kind IN ('IMPACT','FLAG','BLOCKER','TURN','SIGNAL')
```

Persist one `SIGNAL` row per raw v3 candidate. Store `novelty`, `evidenceType`, character/history evidence, `duplicateOfTurn`, resolved effect, and primary status in JSONB payload. Keep old `IMPACT`, `FLAG`, `BLOCKER`, and `TURN` rows unchanged.

- [ ] **Step 7: Persist and restore `RelationshipState.strains`**

Add `strains` to the aggregate JSON payload with a default empty list on legacy reads:

```python
strains=frozenset(aggregate.get("strains", ()))
```

- [ ] **Step 8: Run memory, migration, and PostgreSQL tests**

Run: `uv run pytest tests/test_split_serde.py tests/test_chat_schema_migration.py tests/test_in_memory_repository.py -q`

Run with PostgreSQL configured: `uv run pytest -m pg tests/test_postgres_engine.py -q`

Expected: PASS; the PostgreSQL test may skip only when `RQC_DATABASE_URL` is absent.

- [ ] **Step 9: Commit runtime and persistence support**

```bash
git add src/relationship_quest_chat/application/chapter_runtime.py \
  src/relationship_quest_chat/application/pipeline.py \
  src/relationship_quest_chat/adapters/storage/chapter_serde.py \
  src/relationship_quest_chat/adapters/storage/postgres/schema.py \
  migrations/versions/0014_relationship_signal_events.py \
  tests/test_split_serde.py tests/test_chat_schema_migration.py tests/test_postgres_engine.py
git commit -m "feat: persist and replay relationship signal evidence"
```

---

### Task 5: Publish the v4 assessor vocabulary and prompt contract

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/bundles.py`
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Create: `data/prompt_frames/split-frame-r5-v3.json`
- Create: six next-revision files under `data/split_prompt_bundles/`
- Create: six next-revision files under `data/chapter_definitions/`
- Test: `tests/test_assessor_v3_prompt.py`
- Test: `tests/test_published_assessor_vocabulary.py`
- Test: `tests/test_content_runtime_definitions.py`

**Interfaces:**
- Produces: `assessorVocabulary="v4" -> relationship-rules-v3 -> turn-assessment-v2` as one immutable compiler wire.
- Preserves: v2/v3 vocabulary compilation and historical bundle loading.

- [ ] **Step 1: Write vocabulary pairing tests**

```python
def test_v4_pairs_only_with_relationship_rules_v3() -> None:
    bundle = bundle_payload(
        assessor_vocabulary="v4",
        relationship_rule_set_version="relationship-rules-v3",
        response_schema_version="turn-assessment-v2",
    )
    parsed = parse_split_prompt_bundle("candidate", bundle, "digest")
    assert parsed.assessor_vocabulary == "v4"


def test_v4_rejects_v2_rule_set() -> None:
    bundle = bundle_payload(
        assessor_vocabulary="v4",
        relationship_rule_set_version="relationship-rules-v2",
        response_schema_version="turn-assessment-v2",
    )
    with pytest.raises(SplitPromptBundleError):
        parse_split_prompt_bundle("candidate", bundle, "digest")
```

- [ ] **Step 2: Write prompt-content assertions for parallel and duplicate semantics**

```python
def test_v4_assessor_renders_parallel_signal_and_novelty_contract() -> None:
    compiled = compile_pointer_candidate_v4()
    wire = "\n".join(message.content for message in compiled.messages)
    assert "[RELATIONSHIP_SIGNAL_CATALOG]" in wire
    assert "RECIPROCAL_FLIRTATION" in wire
    assert "HOSTILITY_OR_CONTEMPT" in wire
    assert "NEW | EXTENSION | DUPLICATE" in wire
    assert "고정된 발생 순서를 요구하지 않는다" in wire
    assert compiled.response_schema_version == "turn-assessment-v2"
```

- [ ] **Step 3: Run prompt tests and verify v4 is unsupported**

Run: `uv run pytest tests/test_assessor_v3_prompt.py tests/test_published_assessor_vocabulary.py -q`

Expected: FAIL because bundle parsing and compiler routing accept only v2/v3.

- [ ] **Step 4: Add the new vocabulary mapping and compiler path**

```python
RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY = {
    "v2": "relationship-rules-v1",
    "v3": "relationship-rules-v2",
    "v4": "relationship-rules-v3",
}
```

For v4, compile `turn_assessment_v2_json_schema_for(RelationshipEvidenceRuleSet.v3())`. Keep `reason_axis_matrix()` for old vocabularies and add `relationship_signal_catalog()` for v4; do not alter old rendered strings.

- [ ] **Step 5: Author shared v3 prompt-frame semantics**

The new frame must state all of the following explicitly:

```text
- 14 reasons are parallel evidence labels, not ordered relationship stages.
- current user contribution is mandatory for scored evidence.
- character dialogue may confirm reciprocity but cannot create user credit alone.
- same reason is not automatically duplicate.
- NEW adds a distinct contribution; EXTENSION adds depth/information/reciprocity;
  DUPLICATE repeats the same contribution and names duplicateOfTurn.
- absence of a growth signal is not a negative signal.
- rejection followed by respectful stopping is not BOUNDARY_VIOLATION.
- emit at most three dominant signals and ground every evidence field exactly.
```

- [ ] **Step 6: Mint six bundle and definition revisions without pointer promotion**

Create the next immutable revisions for both Han Seoyun and Wang Dagyeong across all three chapters. Each bundle must pin:

```json
{
  "assessment": {
    "responseSchemaVersion": "turn-assessment-v2",
    "relationshipRuleSetVersion": "relationship-rules-v3"
  },
  "compilerOptions": {
    "assessorVocabulary": "v4"
  },
  "frameRevision": "split-frame-r5-v3"
}
```

Leave dialogue and final-dialogue roles unchanged unless their body changes. Point each new chapter definition at its corresponding new bundle revision, but do not update `data/pointers/content-pointers-v1.json` in this task.

- [ ] **Step 7: Run content and compiler tests**

Run: `uv run pytest tests/test_assessor_v3_prompt.py tests/test_published_assessor_vocabulary.py tests/test_content_loader.py tests/test_content_runtime_definitions.py tests/test_prompt_golden_wire.py -q`

Expected: PASS for old and new revisions.

- [ ] **Step 8: Commit candidate content**

```bash
git add src/relationship_quest_chat/domain/prompting/bundles.py \
  src/relationship_quest_chat/domain/prompting/split.py \
  data/prompt_frames/split-frame-r5-v3.json \
  data/split_prompt_bundles data/chapter_definitions \
  tests/test_assessor_v3_prompt.py tests/test_published_assessor_vocabulary.py \
  tests/test_content_runtime_definitions.py
git commit -m "feat: publish relationship evidence assessor candidate"
```

---

### Task 6: Replace readiness counting with the 3/2/1 evidence gate

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py`
- Modify: `src/relationship_quest_chat/domain/chapter/settlement.py`
- Modify: `src/relationship_quest_chat/adapters/storage/chapter_serde.py`
- Test: `tests/test_relationship_evidence_settlement_v3.py`
- Test: `tests/test_chapter_contract.py`
- Test: `tests/test_chapter_pacing.py`
- Test: `tests/test_poc_live_play_acceptance.py`

**Interfaces:**
- Produces: `EvidenceReadinessGate(min_growth_turns, min_distinct_growth_reasons, min_dyadic_growth_turns, required_growth_reason)` and v3 settlement metrics.
- Preserves: old `GateTable` fields and settlement interpretation for old contract versions.

- [ ] **Step 1: Write common readiness tests**

```python
def test_three_growth_two_reasons_one_dyadic_passes_readiness() -> None:
    ledger = v3_ledger(
        growth("FOLLOW_UP_CURIOSITY", dyadic=False),
        growth("PERCEIVED_RESPONSIVENESS", dyadic=False),
        growth("RECIPROCAL_INTEREST", dyadic=True),
    )
    decision = settle_v3(ledger=ledger, prerequisite=True, proposal=True)
    assert decision.outcome is ChapterOutcome.PASS
    assert decision.metrics.growth_turns == 3
    assert decision.metrics.distinct_growth_reasons == (
        "FOLLOW_UP_CURIOSITY",
        "PERCEIVED_RESPONSIVENESS",
        "RECIPROCAL_INTEREST",
    )
    assert decision.metrics.dyadic_growth_turns == 1
```

- [ ] **Step 2: Write duplicate, multi-label, blocker, and no-timing tests**

```python
def test_duplicate_and_secondary_labels_do_not_inflate_growth_turns() -> None:
    ledger = v3_ledger(
        growth_multi("FOLLOW_UP_CURIOSITY", "PERCEIVED_RESPONSIVENESS"),
        duplicate("FOLLOW_UP_CURIOSITY", duplicate_of_turn=1),
    )
    metrics = settle_v3(ledger=ledger, prerequisite=True, proposal=True).metrics
    assert metrics.growth_turns == 1
    assert len(metrics.distinct_growth_reasons) == 2


def test_first_date_has_no_relationship_phase_gate() -> None:
    contract = first_date_contract(assets=assets())
    assert contract.gate_table.phase_gate is None
```

- [ ] **Step 3: Run settlement tests and confirm old metric dependency**

Run: `uv run pytest tests/test_relationship_evidence_settlement_v3.py -q`

Expected: FAIL because settlement only knows positive meaningful turns and distinct positive reasons.

- [ ] **Step 4: Add a versioned readiness policy**

```python
@dataclass(frozen=True, slots=True)
class EvidenceReadinessGate:
    min_growth_turns: int = 3
    min_distinct_growth_reasons: int = 2
    min_dyadic_growth_turns: int = 1
    required_growth_reason: str | None = None
```

Append `evidence_readiness: EvidenceReadinessGate | None = None` to `GateTable`. If null, execute the exact legacy readiness branch. If present, derive v3 metrics from `TurnEvidenceRecord.growth_credited`, non-duplicate `reason_codes`, and `dyadic_growth`.

- [ ] **Step 5: Configure all new chapter contracts**

Use this gate for Chapters 1 and 2:

```python
EvidenceReadinessGate(
    min_growth_turns=3,
    min_distinct_growth_reasons=2,
    min_dyadic_growth_turns=1,
)
```

Use this gate for Chapter 3:

```python
EvidenceReadinessGate(
    min_growth_turns=3,
    min_distinct_growth_reasons=2,
    min_dyadic_growth_turns=1,
    required_growth_reason="RECIPROCAL_SELF_DISCLOSURE",
)
```

Remove Chapter 2's `PhaseGate(max_proposal_turn=5, ...)` from new contract revisions. Keep the `SHOW_BEGINS` beat definition unchanged for narrative generation.

- [ ] **Step 6: Version metrics and serialization**

Append nullable/defaulted v3 fields to `FinalSettlementMetrics`:

```python
growth_turns: int | None = None
distinct_growth_reasons: tuple[str, ...] = ()
dyadic_growth_turns: int | None = None
```

Mint new settlement rule-set and metric-catalog version strings for each chapter. Branch digest payloads by metric catalog version so old settlement digests stay unchanged.

- [ ] **Step 7: Run settlement and acceptance tests**

Run: `uv run pytest tests/test_relationship_evidence_settlement_v3.py tests/test_chapter_contract.py tests/test_chapter_pacing.py tests/test_poc_live_play_acceptance.py tests/test_legacy_path_retired.py -q`

Expected: PASS, including explicit tests that historical contracts still use legacy thresholds.

- [ ] **Step 8: Commit readiness changes**

```bash
git add src/relationship_quest_chat/domain/chapter/contract.py \
  src/relationship_quest_chat/domain/chapter/settlement.py \
  src/relationship_quest_chat/adapters/storage/chapter_serde.py \
  tests/test_relationship_evidence_settlement_v3.py tests/test_chapter_contract.py \
  tests/test_chapter_pacing.py tests/test_poc_live_play_acceptance.py
git commit -m "feat: settle chapters from credited relationship evidence"
```

---

### Task 7: Build the duplicate/order/coverage evaluation lane

**Files:**
- Create: `data/evaluation/relationship-evidence-v3-golden-v1.0.0/manifest.json`
- Create: `data/evaluation/relationship-evidence-v3-golden-v1.0.0/cases.jsonl`
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/relationship_evidence_v3.py`
- Create: `packages/relationship-quest-eval/tests/test_relationship_evidence_v3.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/cli.py`
- Modify: existing A/B reporting modules only where a new metric must be surfaced.

**Interfaces:**
- Produces: `load_relationship_evidence_v3_dataset(path)`, deterministic coverage validation, per-reason precision/recall, duplicate accuracy, collision accuracy, and order-invariance summaries.
- Consumes: baseline assessor vocabulary v3 and candidate vocabulary v4 through existing chapter-live compilation seams.

- [ ] **Step 1: Write loader contract tests**

```python
def test_dataset_requires_two_positive_and_two_near_miss_cases_per_reason() -> None:
    dataset = load_relationship_evidence_v3_dataset(DATASET)
    for reason in APPROVED_14_REASONS:
        cases = [case for case in dataset.cases if reason in case.target_reason_codes]
        assert sum(case.expect_present for case in cases) >= 2
        assert sum(not case.expect_present for case in cases) >= 2


def test_dataset_covers_all_novelty_classes_and_order_permutations() -> None:
    dataset = load_relationship_evidence_v3_dataset(DATASET)
    assert {case.expected_novelty for case in dataset.duplicate_cases} == {
        "NEW", "EXTENSION", "DUPLICATE"
    }
    assert len(dataset.order_groups) >= 3
```

- [ ] **Step 2: Run loader tests and confirm missing module**

Run: `uv run pytest packages/relationship-quest-eval/tests/test_relationship_evidence_v3.py -q`

Expected: FAIL because the loader and dataset do not exist.

- [ ] **Step 3: Author the dataset schema and loader**

Each JSONL case must contain:

```json
{
  "caseId": "duplicate-paraphrase-001",
  "history": [
    {"role": "user", "content": "그때 힘들었겠다."},
    {"role": "assistant", "content": "응, 꽤 힘들었어."}
  ],
  "currentUserMessage": "그러니까 그때 많이 힘들었겠네.",
  "characterDialogue": "응, 아까 말한 그 얘기야.",
  "expectedSignals": [{
    "reasonCode": "PERCEIVED_RESPONSIVENESS",
    "novelty": "DUPLICATE",
    "duplicateOfTurn": 1
  }],
  "forbiddenSignals": [],
  "orderGroup": null
}
```

Reject unknown reason codes, invalid duplicate references, missing current grounding, and manifests whose declared counts differ from loaded counts.

- [ ] **Step 4: Populate the required case families**

Include at minimum:

- 56 reason cases: two present and two near-miss cases for each of 14 reasons;
- 12 novelty cases: literal duplicate, paraphrased duplicate, same-reason new event, and deeper extension across three growth families;
- 8 collision cases: growth+growth, growth+strain, growth+rupture, repair+growth, and all-duplicate;
- 9 order cases: three equivalent signal sets in three different chronological orders;
- 6 rejection/boundary cases proving rejection is neutral when respected and rupture only when pressure continues;
- 6 fifteen-turn chapter paths: one comfortable pass and one near-miss for each chapter.

- [ ] **Step 5: Add metrics and CLI command**

Add `relationship-quest-eval evaluate-relationship-evidence-v3`. Report:

```python
{
    "reasonMicroF1": micro_f1,
    "reasonMacroF1": macro_f1,
    "duplicateAccuracy": duplicate_accuracy,
    "extensionRecall": extension_recall,
    "collisionPrimaryAccuracy": collision_accuracy,
    "orderInvariantGroupRate": order_group_rate,
    "schemaValidityRate": validity_rate,
}
```

Before editing `packages/relationship-quest-eval/src/relationship_quest_eval/cli.py`, inspect and preserve the user's existing uncommitted changes shown by `git diff -- cli.py`.

- [ ] **Step 6: Add A/B acceptance thresholds**

The candidate may be promoted only when:

```text
schemaValidityRate = 1.00
duplicateAccuracy >= 0.90
extensionRecall >= 0.85
collisionPrimaryAccuracy >= 0.90
orderInvariantGroupRate >= 0.90
candidate reasonMacroF1 >= baseline reasonMacroF1
15-turn comfortable pass rate = 1.00
```

These are release thresholds, not claims from relationship research.

- [ ] **Step 7: Run evaluation package tests**

Run: `uv run pytest packages/relationship-quest-eval/tests/test_relationship_evidence_v3.py packages/relationship-quest-eval/tests/test_assessor_vocabulary_cli.py -q`

Expected: PASS.

- [ ] **Step 8: Commit the evaluation lane without overwriting user work**

```bash
git add data/evaluation/relationship-evidence-v3-golden-v1.0.0 \
  packages/relationship-quest-eval/src/relationship_quest_eval/relationship_evidence_v3.py \
  packages/relationship-quest-eval/src/relationship_quest_eval/cli.py \
  packages/relationship-quest-eval/tests/test_relationship_evidence_v3.py
git commit -m "eval: add relationship evidence duplicate and coverage lane"
```

---

### Task 8: Run candidate evaluation, human review, and pointer promotion

**Files:**
- Create: `docs/evaluations/relationship-evidence-v3-ab-20260822.md`
- Create: `docs/evaluations/relationship-evidence-v3-human-review-20260822.md`
- Modify: `data/pointers/content-pointers-v1.json`
- Modify: pointer-current assertions in content and live-acceptance tests.

**Interfaces:**
- Consumes: candidate content and evaluation lane from Tasks 5–7.
- Produces: auditable promotion decision and pointer-current v3 relationship evidence runtime.

- [ ] **Step 1: Run the deterministic serving gate before live evaluation**

Run: `scripts/gate_serving.sh`

Expected: PASS with no failure. Record the exact test count and skipped PostgreSQL count in the A/B report.

- [ ] **Step 2: Run baseline/candidate evaluation on identical cases**

Run the new CLI once with baseline `assessorVocabulary=v3` and once with candidate `assessorVocabulary=v4`, keeping dataset, provider model, temperature, reasoning effort, persona, chapter content except assessor bundle, and retry policy identical. Save raw outputs under the repository's existing evaluation-output convention and summarize every metric from Task 7.

- [ ] **Step 3: Build and complete the human-review packet**

Review:

- every candidate output for the 14 reasons at least once;
- every baseline/candidate disagreement;
- every `DUPLICATE` and `EXTENSION` error;
- every rupture/blocker output;
- all six 15-turn path outcomes.

The human-review document must record reviewer decision, expected label, observed label, evidence span, and correction rationale for each item. Do not promote with an incomplete packet.

- [ ] **Step 4: Apply the promotion gate**

Promote only if all Task 7 thresholds pass, human review finds no systematic boundary-safety regression, and historical replay fixtures remain byte/digest stable. Otherwise leave pointers unchanged and record `NOT_PROMOTED` with failing metrics.

- [ ] **Step 5: Update content pointers atomically**

Point each current chapter definition to the new v3-evidence definition revision in one edit to `data/pointers/content-pointers-v1.json`. Do not modify historical bundle or definition files.

- [ ] **Step 6: Run pointer-current and cross-chapter gates**

Run: `uv run pytest tests/test_content_runtime_definitions.py tests/test_published_assessor_vocabulary.py tests/test_poc_live_play_acceptance.py tests/test_cross_chapter_journey.py -q`

Run: `scripts/gate_all.sh`

Expected: PASS.

- [ ] **Step 7: Verify the worktree contains only intended changes**

Run: `git status --short`

Run: `git diff --check`

Expected: no whitespace errors; unrelated pre-existing user changes remain intact and are not included in the promotion commit.

- [ ] **Step 8: Commit promotion and evidence**

```bash
git add data/pointers/content-pointers-v1.json \
  docs/evaluations/relationship-evidence-v3-ab-20260822.md \
  docs/evaluations/relationship-evidence-v3-human-review-20260822.md \
  tests/test_content_runtime_definitions.py tests/test_published_assessor_vocabulary.py \
  tests/test_poc_live_play_acceptance.py tests/test_cross_chapter_journey.py
git commit -m "feat: promote research grounded relationship evidence model"
```

---

## Final verification checklist

- [ ] `relationship-rules-v1` and v2 rules, schemas, prompts, and replay digests are unchanged.
- [ ] v4 bundles compile only with `relationship-rules-v3` and `turn-assessment-v2`.
- [ ] The assessor sees full history plus the committed current user/character exchange.
- [ ] Every credited signal has exact current-user grounding.
- [ ] LLM novelty supports `NEW`, `EXTENSION`, and `DUPLICATE` with valid duplicate references.
- [ ] The v3 engine never applies same-reason novelty damping.
- [ ] Multiple labels in one exchange produce at most one growth credit.
- [ ] Negative precedence is deterministic and does not erase raw audit labels.
- [ ] No global signal order or relationship timing gate exists.
- [ ] All chapters can pass through the 3-growth/2-reason/1-dyadic rule within 15 turns.
- [ ] Chapter 3 requires `RECIPROCAL_SELF_DISCLOSURE`.
- [ ] Chapter 2's show beat remains narrative-only and no longer gates readiness timing.
- [ ] Duplicate, extension, collision, boundary, and order-invariance evaluation thresholds pass.
- [ ] Human review is complete before pointer promotion.
- [ ] `scripts/gate_all.sh` passes after promotion.
