# Research-Grounded Relationship Evidence Redesign

**Date:** 2026-08-22  
**Status:** Approved for implementation planning
- 대체됨(2026-09-14): → `2026-09-14-affinity-score-evidence-vocab-v3-design.md`

## 1. Goal

Replace the current 13-code, axis-first relationship-impact vocabulary with a
research-grounded evidence model that classifies one committed user/character
exchange in the context of the full chapter history. The model must remain easy
enough to pass within 15 ping-pong turns, must not impose a fixed relationship
development sequence, and must preserve deterministic replay for historical runs.

## 2. Evidence unit

The assessor receives:

- `current_exchange`: the committed user message and resulting character dialogue;
- `history`: every earlier ping-pong exchange in the current chapter;
- character and relationship context already rendered by the modular prompt compiler.

The assessor may use history to interpret reciprocity, accumulated alignment,
repair, repetition, and boundaries. A scored signal must include a contribution
from the current user message. Character dialogue can confirm or reject that
contribution but cannot create user credit by itself.

## 3. Parallel taxonomy

The taxonomy is not a stage sequence. Every detector runs over the same
`current_exchange + history`, and multiple labels may be present in one exchange.
Local ordering exists only inside signals that inherently require a bid and a
response.

### 3.1 Growth reasons

1. `FOLLOW_UP_CURIOSITY`
2. `RECIPROCAL_SELF_DISCLOSURE`
3. `PERCEIVED_RESPONSIVENESS`
4. `CONVERSATIONAL_ALIGNMENT`
5. `SHARED_POSITIVE_AFFECT`
6. `RECIPROCAL_INTEREST`
7. `RECIPROCAL_FLIRTATION`

### 3.2 Intermediate reasons

8. `MAINTENANCE`
9. `REPAIR`
10. `NO_MATERIAL_IMPACT`

### 3.3 Negative reasons

11. `DISENGAGEMENT`
12. `INVALIDATION`
13. `BOUNDARY_VIOLATION`
14. `HOSTILITY_OR_CONTEMPT`

## 4. Signal metadata

Each assessor-produced relationship signal has this logical shape:

```python
RelationshipSignalCandidate(
    reason_code: str,
    evidence_type: EvidenceType,       # DIRECT | HISTORY_CONFIRMED | ACCUMULATED
    novelty: EvidenceNovelty,          # NEW | EXTENSION | DUPLICATE
    current_user_evidence: str,
    current_character_evidence: str | None,
    history_evidence: str | None,
    duplicate_of_turn: int | None,
)
```

`current_user_evidence` must be an exact substring of the current user message.
`current_character_evidence`, when present, must be an exact substring of the
current character dialogue. `history_evidence`, when present, must occur in the
rendered history. `DUPLICATE` requires a valid earlier `duplicate_of_turn`;
`NEW` and `EXTENSION` require it to be null.

## 5. Semantic duplicate policy

The LLM, not a reason-count heuristic, decides semantic novelty:

- `NEW`: a relationship contribution not previously observed;
- `EXTENSION`: the same topic or reason family adds new information, depth, or
  reciprocity;
- `DUPLICATE`: a paraphrase or repetition of the same relationship contribution.

The v3 engine removes the v1/v2 `100% -> 60% -> 25% -> 0%` same-reason novelty
damping. Repeated reason codes can be valid new evidence. Duplicate candidates are
retained in the audit record but contribute no axis delta, growth count, diversity,
or blocker repetition. Storage idempotency and contiguous turn projection remain
deterministic safeguards against processing the same committed turn twice.

## 6. Deterministic resolution

The LLM emits at most three signal candidates. The engine derives effect, axis
changes, blockers, primary reason, and turn credit from the immutable v3 rule set.
The LLM does not choose axis, direction, magnitude, blocker, or final outcome.

Raw candidates are retained, but one exchange contributes at most one growth turn.
Conflict resolution is precedence, not chronology:

1. `BOUNDARY_VIOLATION` or `HOSTILITY_OR_CONTEMPT` -> `RUPTURE`;
2. `DISENGAGEMENT` or `INVALIDATION` -> `STRAIN`;
3. `REPAIR` -> clear one unresolved repairable strain and award no growth credit;
4. one or more non-duplicate growth reasons -> `GROWTH` with one turn credit;
5. `MAINTENANCE` -> `MAINTENANCE`;
6. otherwise -> derived `NO_MATERIAL_IMPACT`.

`BOUNDARY_VIOLATION` adds `BOUNDARY_VIOLATION`. Repeated pressure adds
`REPEATED_PRESSURE`. `HOSTILITY_OR_CONTEMPT` adds `HOSTILITY_UNRESOLVED`.
Repair may clear repairable strain markers but never silently removes a terminal
blocker; terminal blocker clearance requires an explicit future policy and is out
of scope for this release.

## 7. Axes

The four 0..100 axes remain as UI/narrative telemetry, not as settlement gates:

- `FAMILIARITY`
- `TRUST`
- `COMFORT`
- `ATTRACTION`

Axis deltas are fixed by the v3 rule set. This removes the current LLM discretion
over axis and magnitude while retaining existing state APIs. Intermediate reasons
have zero delta. The v3 engine applies at most one rule-defined delta vector per
exchange, selected from the resolved primary reason.

## 8. Settlement

The 15-turn limit is a timeout, not a timing schedule. Chapter settlement must not
require a signal to occur in a particular turn range. Narrative beats may still be
rendered but do not gate relationship readiness.

The common readiness gate is:

- at least 3 credited growth exchanges;
- at least 2 distinct growth reasons;
- at least 1 dyadic growth reason from
  `RECIPROCAL_SELF_DISCLOSURE`, `CONVERSATIONAL_ALIGNMENT`,
  `SHARED_POSITIVE_AFFECT`, `RECIPROCAL_INTEREST`, or
  `RECIPROCAL_FLIRTATION`;
- no terminal blocker;
- the existing chapter prerequisite and final user action are present.

Chapter 3 additionally requires `RECIPROCAL_SELF_DISCLOSURE`. Chapter 2's current
`FAIL_BEFORE_SHOW` phase gate is removed; the show beat remains narrative-only.

## 9. Versioning and compatibility

- Keep `relationship-rules-v1`, `relationship-rules-v2`, and their schemas,
  prompts, engines, digests, and persisted payload readers immutable.
- Add `relationship-rules-v3` / `core-relationship-rules-v3`.
- Add `assessorVocabulary: "v4"` mapped only to `relationship-rules-v3`.
- Mint `turn-assessment-v2`; do not repoint `turn-assessment-v1`.
- Mint new per-chapter assessor prompt versions and split-prompt-bundle revisions.
- New chapter runs use v3 only after content pointer promotion. Existing runs replay
  with their pinned rule set and assessor payload version.
- JSONB assessment rows need no relational schema migration. Serde must dual-read
  v1 and v2 payloads. Relationship-event persistence must represent v3 signals
  without changing old row interpretation; add a new event kind through an additive
  migration if signal audit rows cannot fit the existing payload safely.

## 10. Evaluation and promotion

Promotion requires all of the following:

- deterministic unit coverage for all 14 reasons and conflict precedence;
- at least two positive examples and two near-miss/negative examples per reason;
- duplicate corpus covering literal repeat, paraphrased repeat, same-reason new
  event, and deeper extension;
- order-permutation conversations proving there is no global signal sequence;
- 15-turn simulations proving ordinary successful play can satisfy readiness;
- A/B comparison against the current 13-code assessor on identical committed
  transcripts;
- human review of every new reason family plus every candidate/baseline disagreement;
- zero schema/validator/persistence regressions and no historical replay drift.

Tests prove implementation correctness. A/B and human review provide evidence of
classification effectiveness; neither should be presented as proof that the exact
game threshold was established by the cited relationship studies.

## 11. Research basis and claim boundary

The seven growth families operationalize findings on follow-up question asking,
reciprocal self-disclosure, perceived partner responsiveness, language-style
matching, shared positive affect, reciprocity of liking, and reciprocal flirting.
The negative families operationalize work on demand-withdraw interaction,
responsiveness/invalidation, autonomy support, and hostile relationship behavior.

The research supports which mechanisms are plausible relationship evidence. It does
not directly prescribe these 14 labels, the 3/2/1 readiness threshold, the axis
deltas, or a 15-turn game. Those are explicit product operationalizations.
