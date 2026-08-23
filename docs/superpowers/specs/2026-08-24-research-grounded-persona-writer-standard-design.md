# Research-Grounded Persona/Writer Standard Design

Date: 2026-08-24
Status: Approved design, pending user review
Deliverable: `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`

## 1. Objective

Create one research-grounded internal recommendation standard that connects the
existing causal character-authoring methodology, PersonaSpecV5 assets,
relationship profiles, runtime Writer prompt composition, and evaluation cycle.
The standard must be usable for characters other than Wang Dagyeong and must
preserve the current runtime call topology.

The document is normative as an internal recommendation, but it must distinguish:

- findings directly supported by peer-reviewed research;
- product recommendations inferred from those findings;
- internal observations from Wang experiments;
- hypotheses that still require cross-character validation.

It does not replace schema, compiler, validator, publication, or deployment
contracts already owned by code and existing documentation.

## 2. Why a New Standard Is Needed

The repository already contains complementary material:

- `docs/character-authoring/persona-authoring-methodology-v1.md` explains
  causal-first character authoring;
- `docs/character-authoring/r5-templates/` supplies exact-wire PersonaSpecV5 and
  relationship-profile templates;
- `docs/content/prompt-authoring-guide.md` explains prompt revision, publication,
  and deployment;
- Wang candidate reports preserve individual prompt experiments.

What is missing is one lifecycle-level reference that explains how stable
character identity, stage-dependent relationship behavior, current scene state,
history, runtime Writer context, and evaluation fit together. Without that
reference, prompt fixes can accumulate as duplicated prose, character-specific
rules, or unproven assumptions.

## 3. Evidence and Claim Labels

The final standard will mark material claims with four labels.

| Label | Meaning |
|---|---|
| `[연구 근거]` | A cited study directly supports the stated general finding. |
| `[제품 권고]` | The project applies a research finding under its own constraints. |
| `[내부 관측]` | A committed project experiment produced the stated result. |
| `[검증 필요]` | The proposal is plausible but has not generalized beyond the current evidence. |

Every product-specific number, field name, checkpoint, or threshold must be
identified as a product choice unless a cited source prescribes it directly.
Peer-reviewed conference papers and preprints must be identified separately.

## 4. Research Basis

The final standard will use primary sources and map each source to a limited
claim.

| Source | Supported finding | Project use |
|---|---|---|
| [Dynamic Persona Coherence, ACL 2026](https://aclanthology.org/2026.acl-long.1336/) | Identity stability and history-dependent adaptation should be evaluated separately. | Separate stable character identity, relationship state, and current affect. Do not adopt its runtime critic/corrector calls. |
| [PersonaForge, Findings ACL 2026](https://aclanthology.org/2026.findings-acl.386/) | More orthogonal personality dimensions and an integration workspace reduced long-dialogue drift in its tested system. | Prefer non-overlapping behavioral dimensions to adjective lists; treat same-call private integration as a hypothesis, not a guarantee. |
| [Persistent Personas?, EACL 2026](https://aclanthology.org/2026.eacl-long.246/) | Persona fidelity degrades over extended interaction, especially when role fidelity competes with task following. | Add long-horizon drift evaluation and default-assistant regression checks. |
| [Rethinking Role-Playing Evaluation, SIGDIAL 2026](https://aclanthology.org/2026.sigdial-1.15/) | Character names can provide implicit recognition cues and inflate role-play results. | Add anonymous tests without names or archetype labels. |
| [NoLiMa, ICML 2025](https://proceedings.mlr.press/v267/modarressi25a.html) | Long contexts impair retrieval when relevant information lacks literal overlap. | Keep current execution constraints local and explicit; do not equate context-window capacity with effective use. |
| [When Instructions Multiply, Findings EMNLP 2025](https://aclanthology.org/2025.findings-emnlp.896/) | Instruction-following performance declines as simultaneous instruction count rises. | Give each prompt section one owner, remove duplicate mandates, and minimize active constraints. |
| [LLMs Get Lost in Multi-Turn Conversation, 2025 preprint](https://arxiv.org/abs/2505.06120) | Models can anchor on early assumptions and fail to recover across turns. | Treat canonical state as authoritative and transcript as evidence, not self-updating canon. |
| [Consistently Simulating Human Personas, NeurIPS 2025](https://papers.nips.cc/paper_files/paper/2025/hash/4c91443877f8388d8190c938ac5a4d4d-Abstract-Conference.html) | Prompt-to-line, line-to-line, and Q&A consistency expose different persona failures. | Split evaluation axes instead of relying on one holistic score. |
| [GEPA, 2025 preprint](https://arxiv.org/abs/2507.19457) | Trace-based reflective prompt optimization was effective on its evaluated tasks. | Optional future offline candidate generation only; no runtime optimizer and no claim of persona-specific effectiveness. |

The standard must not imply that a paper validated this project's exact schemas,
prompt order, call topology, model, thresholds, Korean dialogue style, or Wang
Dagyeong persona.

## 5. Information Architecture

The standard will define six information layers. One fact has one authoritative
owner.

| Layer | Owns | Changes | Writer inclusion |
|---|---|---|---|
| Character Core | need, fear, values, self-story, judgment under pressure, durable boundaries | rarely | always, in a bounded form |
| Behavior Loops | trigger, appraisal, impulse, observable default, gain, cost, repair | by activation | enabled loops only |
| Expression Grammar | speech level, rhythm, directness, emotion-expression strategy, prohibited register shifts | rarely | always |
| Relationship Delta | what stays, what changes toward this user, what is not yet permitted | by stage | current stage only |
| Scene State | objective facts, current beat, immediate affect, engine-fixed terminal result | every turn | always |
| History Evidence | confirmed promises, disclosures, ruptures, repairs, unresolved conflict, user-specific preferences | cumulatively | relevant canonical events plus recent transcript |

### 5.1 Character Core

Character Core explains durable motive and decision structure. It must not be a
list of adjectives, a stage-specific mood, a presumed relationship with the user,
or a collection of sample dialogue.

Minimum concerns:

- what the character seeks and fears;
- the self-story used to justify choices;
- what receives priority under pressure;
- what remains when intimacy rises;
- the outer hard limits that must not be romanticized.

### 5.2 Behavior Loops

Behavior Loops make personality observable:

```text
trigger -> appraisal -> impulse -> default choice
        -> short-term gain -> long-term cost -> repair
```

The authored default must use a discriminable action verb. `통제적이다` is not a
default choice; `상대의 답을 기다리지 않고 계획을 확정한다` is. Persona stores
the loop catalog, and the current profile selects enabled loop references.

### 5.3 Expression Grammar

Expression Grammar owns how the character sounds, not why the character acts.
It includes speech level, sentence length, rhythm, directness, habitual response
strategy, emotion realization, and register changes that must never be used as a
shortcut for intimacy.

For Wang, increased affection must not automatically become honorific speech,
apology, counselling language, or a generic gentle persona. This is a worked
example, not shared-frame prose.

### 5.4 Relationship Delta

A relationship profile does not install a second personality. Every stage must
state:

```text
STAYS     durable character and voice invariants
CHANGES   user-specific access, attention, disclosure, initiative, or restraint
NOT YET   labels and privileges unsupported at this stage
```

`부드러워진다` or `다정해진다` is insufficient without observable contrasts.
Stage progression changes the target, intensity, visibility, and cost of behavior;
it does not cure the character.

### 5.5 Scene State

Scene State owns only current-turn facts: relationship stage, objective scene,
current beat, immediate affect, turn function, and any engine-fixed final act or
relationship-label boundary. The Writer does not rejudge an engine-fixed result.

### 5.6 History Evidence

Canonical history contains confirmed events, not every model-generated phrase.
Recent transcript supports conversational continuity, but a past output that
violates the persona does not become new persona canon. When transcript and the
canonical character contract conflict, the canonical contract wins.

## 6. Runtime Writer Prompt Architecture

The recommended logical order is:

```text
1. WRITER ROLE & PRIORITY
2. OUTPUT CONTRACT
3. CANONICAL SCENE STATE
4. CHARACTER INVARIANTS
5. CURRENT RELATIONSHIP DELTA
6. ENABLED BEHAVIOR LOOPS
7. RELATIONSHIP HISTORY EVIDENCE
8. RECENT TRANSCRIPT
9. CURRENT TURN TASK
10. OPTIONAL PRIVATE INTEGRATION RULE
11. WRITE
```

This is a logical ownership standard, not immediate authorization to replace the
current production wire. Existing code and schema remain authoritative until a
separate implementation and migration is approved.

### 6.1 Role and priority

The shared frame owns generic Writer identity and precedence:

```text
safety and output contract
> canonical scene and engine-fixed act
> durable character invariants
> current relationship delta
> enabled loops
> stylistic precedent in past transcript
```

### 6.2 Output contract

The shared frame and code own output shape, permitted fields, bounded action
notation, user-voice prohibition, and internal-reasoning non-disclosure. Character
meaning does not belong here.

### 6.3 Character invariants

The runtime representation should cover four bounded concerns:

```text
DRIVE
DEFAULT UNDER PRESSURE
VOICE
NEVER BECOMES
```

It must be compiled through authored field ownership, not summarized by another
runtime LLM. A short representation is not assumed to be more effective merely
because it is short.

### 6.4 Current relationship delta

Only the current stage's `STAYS / CHANGES / NOT YET` contract is active. It must
describe behavioral contrasts, not a replacement personality or fixed dialogue.

### 6.5 Enabled loops

Only loops referenced by the current profile are rendered. Rendering a loop does
not require every loop to appear in the current response; trigger and scene must
support it.

### 6.6 History and transcript

Structured canonical events carry older important state. A bounded recent
transcript carries local conversational continuity. Exact retention counts and
token budgets remain empirical product choices.

### 6.7 Current turn and final turn

Ordinary and final Writers use the same character architecture. A final Writer
adds an authoritative engine result and label boundary; it does not install a
separate persona or a fixed confession sequence.

### 6.8 Private integration

A same-call private checklist may ask the Writer to identify an invariant, a
relationship difference, and a scene-feasible realization before writing. This
does not add an LLM call. It must be labeled `[검증 필요]`: PersonaForge supports
the broader integration-workspace hypothesis in its own architecture, while this
project has not demonstrated that a short private instruction alone improves the
target model.

## 7. Final Character Brief v1: Required Negative Evidence

The final standard must include the completed Final Character Brief v1 experiment,
not the earlier design hypothesis alone.

### 7.1 Hypothesis

The experiment kept the existing full context and inserted a compact block before
the final write instruction:

```text
UNCHANGED_CORE
RELATIONSHIP_DIFFERENCE
CURRENT_RESULT
OPTIONAL_COLOR
REALIZATION_RULE
```

The hypothesis was that authored voice anchors plus a local core/difference
contrast would improve Wang's blunt voice and scene-connected favoritism without
adding a call, changing the model, adding a semantic judge, or prescribing a fixed
line.

### 7.2 Controlled result

The committed chapter-3 gate used eleven cases with Gemini 3.6 Flash minimal and
the existing single final-Writer call.

| Metric | Gate | Result |
|---|---:|---:|
| act correctness | 11/11 | 11/11 |
| label-policy correctness | 11/11 | 11/11 |
| core voice | at least 9/11 | 6/11 |
| context connection | at least 8/11 | 0/11 |
| writer errors | 0 | 0 |
| repairs | at most 1 | 0 |

The prior chapter-3 baseline was act 10/11, label 10/11, voice 5/11, context 2/11,
and one writer error. The compact brief preserved and slightly improved contract
reliability, but it did not establish character realization and context connection
declined to zero. The experiment failed its gate and correctly stopped before the
full thirty-three-case matrix.

Primary internal evidence remains in the completed worktree at:

- `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-report-v4-ch3.md`;
- `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-results-v4-ch3.json`;
- commit `28bfcbf` in the Final Character Brief worktree.

### 7.3 What the failure establishes

- Moving a compact contrast close to the write instruction is not sufficient.
- An authored expression reference being required in input does not make its
  meaning observable in output.
- A generic realization rule about time, attention, access, effort, or opportunity
  can remain inert.
- Familiar ACCEPT, DEFER, and DECLINE response templates can dominate character
  voice and specific history.
- Contract correctness, persona voice, and context connection are separate metrics.
- Compact prompt architecture may still improve ownership and maintainability, but
  those properties must not be reported as generation-quality evidence.

### 7.4 Consequence for the standard

The standard will recommend layered ownership and local execution context for
maintainability and research consistency, while explicitly refusing to certify a
`Final Character Brief` as the effective realization mechanism. Any successor must
form a new hypothesis, preserve the failed artifact, compare against the same
baseline, and demonstrate results on a contrasting second character before shared
promotion.

## 8. Persona Authoring and Improvement Lifecycle

The final standard will define these gates:

```text
authoring contract
-> anonymous causal card
-> stable Persona
-> Expression Grammar
-> stage Relationship Deltas
-> deterministic runtime composition
-> structural validation
-> approved scenario set
-> single-turn, long-horizon, anonymous, and cross-character evaluation
-> failure attribution to one owning section
-> immutable revision
-> promotion review
```

### 8.1 Human-owned decisions

Humans approve causal plausibility, appeal, differentiation, ethical boundaries,
harm and repair, stereotype risk, semantic evaluation disagreements, and final
promotion.

### 8.2 LLM-assisted work

Offline LLMs may propose causal cards, field drafts, relationship contrasts,
scenario candidates, and evaluation opinions. Their output is never self-approving
canon.

### 8.3 Deterministic automation

Code owns schema validation, IDs and references, revision immutability, stage and
contract compatibility, placeholder rejection, deterministic prompt composition,
test execution, artifact preservation, and result aggregation.

### 8.4 Failure ownership

| Failure | First owner to inspect |
|---|---|
| motive or decision is generic | Character Core |
| adjectives repeat without action | Behavior Loop |
| intimacy becomes honorific or generic gentleness | Expression Grammar |
| stage-specific treatment is absent | Relationship Delta |
| relationship labels appear too early | `NOT YET` and terminal label policy |
| response ignores current facts | Scene State and history presentation |
| model repeats its own earlier mistake | canonical-history/transcript boundary |
| final response collapses to a fixed romance template | final task/result composition and model behavior |
| every character acquires the same voice | shared Writer frame |

Only the owning section should change in one causal experiment unless the design
explicitly declares a multi-factor test.

## 9. Evaluation Standard

### 9.1 Required evaluation families

- single-turn scenarios for voice, core behavior, relationship difference, scene,
  boundaries, rupture, repair, and terminal acts;
- long-horizon checkpoints at product-selected lengths such as 10, 20, and 50
  turns, with 100-turn regression for major changes;
- anonymous runs without character name or archetype label;
- cross-character runs with at least one behaviorally contrasting character;
- ordinary low-arousal scenes in addition to dramatic romance scenes.

Checkpoint numbers are product recommendations, not research-prescribed values.

### 9.2 Separate axes

The standard will keep at least these dispositions separate:

- prompt-to-line consistency;
- line-to-line consistency;
- relationship-stage coherence;
- scene and history connection;
- default-assistant drift;
- output and terminal-contract correctness.

Hard failures cannot be hidden by an average score.

### 9.3 Generalization claim boundary

One successful Wang candidate is a template candidate, not a generalized system.
A shared structure becomes a general recommendation only after a contrasting
second character passes without character-specific shared-frame prose. Final
Character Brief v1 did not reach this stage because its Wang gate failed.

## 10. Runtime and Validator Boundaries

The standard preserves the current topology:

```text
ordinary turn: Writer x1 + Assessor x1
terminal settlement: deterministic settlement + Final Writer x1
deterministic repair: existing bounded path only
```

It adds no semantic judge, action-selection LLM, second drafting model, higher-level
fallback, or runtime summarization call.

Validators may enforce schema, engine-fixed act, direct act contradiction, bounded
output, clear speech-level mismatch, and safety rules. They must not decide whether
Wang is sufficiently rude, whether favoritism is emotionally convincing, or
whether a character-specific keyword appeared.

## 11. Wang Worked Example

The final standard will contrast an insufficient abstraction with an observable
relationship delta.

Insufficient:

```text
좋아하는 사람에게는 부드럽다.
```

Preferred authoring form:

```text
STAYS
- 반말과 퉁명스러운 리듬을 유지한다.
- 감정을 순순히 인정하지 않는다.

CHANGES
- 플레이어를 공개적으로 공격하는 빈도를 줄인다.
- 상태를 먼저 확인하고 자신의 일정에 자리를 만든다.
- 걱정을 정중한 사과보다 확인, 잔소리, 행동으로 표현한다.

NOT YET AT FLIRTING
- 합의되지 않은 연인 호칭
- 확정된 독점 관계
```

This example illustrates section ownership. It is not a fixed output sequence or
evidence that the current Flash Writer will realize every bullet.

## 12. Non-Goals

- No production prompt or schema implementation in this documentation task.
- No claim that shorter prompts always outperform longer prompts.
- No claim that all semantic context should be selected dynamically each turn.
- No character-specific lexical validator or required keyword list.
- No fixed confession sentence or reusable Wang dialogue example.
- No automatic promotion from an LLM or aggregate score.
- No production pointer, database, API, or call-count change.

## 13. Final Reference Document Outline

The implementation deliverable will contain:

1. purpose, scope, authority, and terminology;
2. evidence labels and claim boundaries;
3. relevant LLM behavior from 2025-2026 research;
4. six-layer persona information architecture;
5. section-by-section Persona authoring requirements;
6. Relationship Delta authoring requirements;
7. Writer runtime prompt ownership and order;
8. ordinary versus final Writer behavior;
9. Final Character Brief v1 hypothesis, result, and negative insight;
10. automated and human authoring responsibilities;
11. evaluation protocol and promotion gates;
12. failure-to-owner troubleshooting table;
13. Wang worked example;
14. reusable checklists and prompt-section template;
15. cited primary sources and internal evidence index.

## 14. Definition of Done

The final standard is complete when:

- it does not contradict PersonaSpecV5, profile, compiler, validator, or publication
  ownership in current code and guides;
- it states the unchanged runtime call topology;
- every important rule carries an evidence or claim-boundary label;
- stable persona, relationship delta, scene state, and history have distinct owners;
- every section says what belongs and what does not;
- ordinary and final Writer commonality is explicit;
- adjectives are converted into observable behavior contrasts;
- automated, LLM-assisted, and human responsibilities are distinct;
- single-turn, long-horizon, anonymous, and cross-character evaluation are covered;
- Final Character Brief v1 is reported as a failed effectiveness gate, with exact
  metrics and no success laundering;
- no unproven checkpoint or threshold is attributed to a paper;
- no fixed dialogue is prescribed;
- no placeholder or unresolved design decision remains.
