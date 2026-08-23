# Research-Grounded Persona/Writer Standard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish one evidence-labeled internal recommendation standard that connects PersonaSpecV5 authoring, relationship-stage deltas, Writer prompt ownership, Final Character Brief v1 negative evidence, and repeatable character evaluation.

**Architecture:** Create one authoritative lifecycle reference under `docs/character-authoring/` and add discovery links from the existing causal-authoring and prompt-authoring guides. The document will distinguish research findings, product recommendations, internal observations, and unvalidated hypotheses; it will not modify schemas, code, runtime prompts, model configuration, or call topology.

**Tech Stack:** Markdown, existing repository documentation, Git evidence inspection, `rg`, `git diff --check`, primary-source paper links.

**Spec:** `docs/superpowers/specs/2026-08-24-research-grounded-persona-writer-standard-design.md`

## Global Constraints

- Runtime topology remains `ordinary Writer x1 + Assessor x1`; terminal settlement remains deterministic settlement plus `Final Writer x1`, with only the existing bounded deterministic repair path.
- Do not add a semantic judge, action-selection LLM, second drafting model, higher-level fallback, or runtime summarization call.
- Do not change production prompts, PersonaSpecV5, relationship-profile schemas, validators, data assets, pointers, database state, APIs, or model configuration.
- Do not present Final Character Brief v1 as an effectiveness success: its committed chapter-3 result is act `11/11`, label `11/11`, voice `6/11`, context `0/11`, writer errors `0`, repairs `0`.
- Do not claim that short prompts always outperform long prompts, that a required input ref guarantees output realization, or that the cited papers validated this project's exact fields, thresholds, Korean dialogue, or model.
- Identify peer-reviewed sources and preprints separately. Cite primary sources directly.
- Wang-specific prose remains a worked example and must not become a shared Writer rule or fixed dialogue sequence.
- Preserve all unrelated user changes in the dirty worktree. Stage and commit only files named by the current task.

---

### Task 1: Write the evidence model and persona information architecture

**Files:**
- Create: `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`

**Interfaces:**
- Consumes: design sections 1-7 from `docs/superpowers/specs/2026-08-24-research-grounded-persona-writer-standard-design.md`; current ownership rules from `docs/character-authoring/persona-authoring-methodology-v1.md`; exact-wire boundaries from `docs/character-authoring/r5-templates/README.md`.
- Produces: the standard's authority statement, evidence labels, research map, terminology, six-layer information model, and section-level authoring rules used by Tasks 2 and 3.

- [ ] **Step 1: Inspect the current source-of-truth boundaries**

Run:

```bash
sed -n '1,260p' docs/superpowers/specs/2026-08-24-research-grounded-persona-writer-standard-design.md
sed -n '1,260p' docs/character-authoring/persona-authoring-methodology-v1.md
sed -n '1,260p' docs/character-authoring/r5-templates/README.md
```

Confirm before writing:

- PersonaSpecV5 owns stable psychology, expression, life material, and loop catalog.
- Relationship Profile owns current-stage ceilings, deltas, and enabled loop references.
- Chapter/engine owns scene facts, beat, outcome, and terminal act.
- Code and existing guides remain contract authority; the new document is a recommendation standard.

- [ ] **Step 2: Create the document header, status, evidence labels, and claim boundary**

Use this exact opening structure:

```markdown
# 연구 근거 기반 Persona/Writer 내부 권고 표준 v1

- 기준일: 2026-08-24
- 상태: 내부 권고 표준 v1
- 적용 대상: PersonaSpecV5 기반 캐릭터, 관계 단계 Profile, 일반·최종 Writer, 제작·평가 자동화
- 비적용: 스키마 정본, 런타임 코드 계약, 임상 진단, 자동 승격 판단

## 1. 문서의 권위와 읽는 법

이 문서는 캐릭터 제작부터 Writer 조립과 승격 평가까지 연결하는 내부 권고 표준이다.
코드·스키마·발행 계약과 충돌하면 해당 정본이 우선한다.

- `[연구 근거]`: 인용한 연구가 일반 결과를 직접 지지한다.
- `[제품 권고]`: 연구 결과를 현재 서비스 제약에 적용한 판단이다.
- `[내부 관측]`: 저장된 프로젝트 실험에서 관찰한 결과다.
- `[검증 필요]`: 아직 다른 캐릭터·모델로 일반화되지 않은 가설이다.
```

Immediately add a claim-boundary paragraph stating that papers do not validate the project's exact field names, prompt order, thresholds, Korean wording, call topology, model, or Wang persona.

- [ ] **Step 3: Add the research-to-rule map using only the approved primary sources**

Create one table with `source / publication status / direct finding / project use / not claimed` columns. Include exactly these sources:

```text
ACL 2026: Beyond Static Persona Consistency
Findings ACL 2026: PersonaForge
EACL 2026: Persistent Personas?
SIGDIAL 2026: Rethinking Role-Playing Evaluation
ICML 2025: NoLiMa
Findings EMNLP 2025: When Instructions Multiply
2025 preprint: LLMs Get Lost in Multi-Turn Conversation
NeurIPS 2025: Consistently Simulating Human Personas
2025 preprint: GEPA
```

Use the URLs and claim limits already recorded in design section 4. Describe GEPA only as optional offline candidate-generation inspiration; do not use it as evidence for persona quality or a runtime optimizer.

- [ ] **Step 4: Define the six-layer information architecture**

Add separate sections for:

```text
Character Core
Behavior Loops
Expression Grammar
Relationship Delta
Scene State
History Evidence
```

For every section, include four labeled subsections:

```markdown
### 소유 정보
### 넣지 않을 정보
### Writer 주입 원칙
### 검토 질문
```

Required content:

- Character Core: need, fear, self-story, values, pressure priority, durable boundaries; reject adjective-only and stage-specific content.
- Behavior Loops: `trigger -> appraisal -> impulse -> default choice -> short-term gain -> long-term cost -> repair`; require observable action verbs.
- Expression Grammar: speech level, rhythm, sentence length, directness, emotion realization, prohibited register shifts; do not duplicate motive.
- Relationship Delta: fixed `STAYS / CHANGES / NOT YET` authoring form; stage progression is not personality replacement or treatment.
- Scene State: objective facts, current beat, immediate affect, current function, engine-fixed result; Writer never rejudges terminal act.
- History Evidence: confirmed events and unresolved state; transcript is evidence, not self-updating canon.

- [ ] **Step 5: Add the Persona and Relationship Delta authoring templates**

Include these reusable templates without filled sample dialogue:

```text
[CHARACTER CORE]
DRIVE:
FEAR:
SELF-STORY:
DEFAULT UNDER PRESSURE:
NEVER BECOMES:
OUTER HARD LIMIT:

[EXPRESSION GRAMMAR]
SPEECH LEVEL:
RHYTHM:
DIRECTNESS:
EMOTION REALIZATION:
INTIMACY MUST NOT BECOME:

[RELATIONSHIP DELTA: <STAGE>]
STAYS:
CHANGES TOWARD THIS USER:
NOT YET:
ENABLED LOOP REFS:
```

State that these are conceptual authoring views; exact JSON keys remain owned by current schema and templates.

- [ ] **Step 6: Validate Task 1 content**

Run:

```bash
rg -n '^#|\[연구 근거\]|\[제품 권고\]|\[내부 관측\]|\[검증 필요\]' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
rg -n 'Character Core|Behavior Loops|Expression Grammar|Relationship Delta|Scene State|History Evidence|STAYS|CHANGES|NOT YET' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
git diff --check -- docs/character-authoring/research-grounded-persona-writer-standard-v1.md
```

Expected:

- all four evidence labels appear;
- all six layers and three delta headings appear;
- `git diff --check` prints nothing.

- [ ] **Step 7: Commit Task 1**

```bash
git add docs/character-authoring/research-grounded-persona-writer-standard-v1.md
git commit -m "docs: define persona writer evidence architecture"
```

---

### Task 2: Add Writer composition, failed-brief evidence, lifecycle, and evaluation gates

**Files:**
- Modify: `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`

**Interfaces:**
- Consumes: six-layer terminology and evidence labels from Task 1; Final Character Brief evidence at commit `28bfcbf`; current runtime ownership in `docs/content/prompt-authoring-guide.md`.
- Produces: complete operational standard, including prompt ownership, call topology, failed-experiment insight, authoring cycle, evaluation axes, troubleshooting, and promotion criteria.

- [ ] **Step 1: Verify the Final Character Brief v1 source evidence before quoting it**

Run:

```bash
git show 28bfcbf:docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-report-v4-ch3.md | sed -n '1,90p'
git show 28bfcbf:docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-results-v4-ch3.json | rg '"actCorrect"|"labelPolicyCorrect"|"voiceCorrect"|"contextConnected"|"error"|"repairUsed"'
```

Expected report totals:

```text
act 11/11
label 11/11
voice 6/11
context 0/11
repairs 0
errors 0
```

If the commit or paths cannot be read, stop and report missing evidence; do not reconstruct results from memory.

- [ ] **Step 2: Add the logical Writer prompt ownership and order**

Document this order:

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

For every section, state `owner / purpose / prohibited content / inclusion rule`.
Mark this as a logical recommendation rather than an already-promoted production wire.

Required priority statement:

```text
safety and output contract
> canonical scene and engine-fixed act
> durable character invariants
> current relationship delta
> enabled loops
> stylistic precedent in transcript
```

- [ ] **Step 3: Define ordinary and final Writer commonality and call topology**

Add a comparison table showing that both Writers use the same character architecture. Final Writer adds an authoritative engine result and label boundary; it does not install a separate persona or fixed confession sequence.

Include exactly:

```text
ordinary turn: Writer x1 + Assessor x1
terminal settlement: deterministic settlement + Final Writer x1
repair: existing bounded deterministic validation path only
```

Explicitly reject a semantic judge, second draft, high-level fallback, runtime summarizer, fixed line, and character-specific keyword validator.

- [ ] **Step 4: Add Final Character Brief v1 as a failed effectiveness gate**

Use four subsections:

```markdown
### 가설
### 통제 조건
### 결과
### 얻은 인사이트와 금지된 결론
```

The result table must contain the exact gate and result values from the design. State the prior chapter-3 baseline: act `10/11`, label `10/11`, voice `5/11`, context `2/11`, one writer error. State that v1 improved contract reliability but failed persona voice and context gates, and that context declined to zero.

Required conclusions:

- proximity and compactness alone were insufficient;
- required input refs did not guarantee output realization;
- the generic allocation rule remained inert;
- familiar ACCEPT/DEFER/DECLINE templates dominated specific history;
- maintainability and output effectiveness are separate claims;
- the failed gate stopped the full 33-case matrix.

Do not say that the compact brief “worked partially” without immediately naming the failed voice/context gates.

- [ ] **Step 5: Add the authoring and improvement lifecycle**

Document these gates in order:

```text
authoring contract
-> anonymous causal card
-> stable Persona
-> Expression Grammar
-> stage Relationship Deltas
-> deterministic runtime composition
-> structural validation
-> approved scenario set
-> single-turn / long-horizon / anonymous / cross-character evaluation
-> failure attribution to one owner
-> immutable revision
-> promotion review
```

Add one responsibility table separating:

- human approval: causal plausibility, appeal, harm, repair, ethics, differentiation, semantic disagreements, promotion;
- offline LLM assistance: drafts, alternatives, scenarios, evaluation opinions;
- deterministic automation: schema, refs, revisions, composition, artifact preservation, aggregation.

- [ ] **Step 6: Add evaluation families and promotion gates**

Required evaluation families:

- single-turn voice, behavior, stage, scene, boundary, rupture, repair, and terminal cases;
- long-horizon checks at product-selected checkpoints such as 10, 20, and 50 turns, with 100-turn regression for major changes;
- anonymous cases without name or archetype label;
- cross-character cases using at least one behaviorally contrasting character;
- ordinary low-arousal scenes as well as dramatic romance scenes.

State that the checkpoint numbers are product recommendations, not paper-prescribed values.

Keep these axes separate:

```text
prompt-to-line consistency
line-to-line consistency
relationship-stage coherence
scene/history connection
default-assistant drift
output/terminal-contract correctness
```

State that hard failures cannot be hidden by an average score and that Wang-only success would still be a template candidate, not proof of generalization.

- [ ] **Step 7: Add failure ownership, Wang example, and reusable checklists**

Include:

- the failure-to-first-owner table from design section 8.4;
- the Wang `부드럽다` versus `STAYS / CHANGES / NOT YET` example from design section 11;
- Persona review checklist;
- Relationship Delta review checklist;
- Writer composition checklist;
- evaluation and promotion checklist.

Every checklist item must be answerable as yes/no and must avoid requiring a particular dialogue phrase.

- [ ] **Step 8: Validate Task 2 completeness and claim boundaries**

Run:

```bash
rg -n '11/11|6/11|0/11|10/11|5/11|2/11|33' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
rg -n 'Writer x1|Assessor x1|Final Writer x1|semantic judge|고정|정규식|keyword' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
rg -n 'single-turn|long-horizon|anonymous|cross-character|prompt-to-line|line-to-line|default-assistant' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
rg -n 'TBD|TODO|PLACEHOLDER|추후 결정|적절히|알아서' docs/character-authoring/research-grounded-persona-writer-standard-v1.md && exit 1 || true
git diff --check -- docs/character-authoring/research-grounded-persona-writer-standard-v1.md
```

Expected:

- exact Final Character Brief metrics and baseline values are present;
- unchanged call topology and rejected mechanisms are explicit;
- all evaluation families and axes are present;
- placeholder scan and `git diff --check` produce no error.

- [ ] **Step 9: Commit Task 2**

```bash
git add docs/character-authoring/research-grounded-persona-writer-standard-v1.md
git commit -m "docs: complete persona writer lifecycle standard"
```

---

### Task 3: Link the standard from existing authoring guides and run final verification

**Files:**
- Modify: `docs/character-authoring/persona-authoring-methodology-v1.md`
- Modify: `docs/content/prompt-authoring-guide.md`
- Verify: `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`

**Interfaces:**
- Consumes: completed standard from Tasks 1-2.
- Produces: discoverable documentation entry points and final evidence that the documentation-only change is internally consistent.

- [ ] **Step 1: Add a discovery note to the causal authoring methodology**

Immediately after its opening purpose list, add:

```markdown
> Persona 원본에서 관계 단계별 차이와 Writer 실행 문맥·장기 평가까지 이어지는 운영 기준은
> [연구 근거 기반 Persona/Writer 내부 권고 표준 v1](research-grounded-persona-writer-standard-v1.md)을 따른다.
```

Do not rewrite or duplicate the existing methodology.

- [ ] **Step 2: Add a discovery note to the prompt authoring guide**

Immediately after the opening audience statement, add:

```markdown
> 캐릭터 정보의 계층·Relationship Delta·Writer 섹션 소유권과 평가 기준은
> [연구 근거 기반 Persona/Writer 내부 권고 표준 v1](../character-authoring/research-grounded-persona-writer-standard-v1.md)을 참고한다.
> 이 가이드의 revision·publish·배포 절차와 충돌하면 이 가이드와 코드 정본이 우선한다.
```

Do not alter revision, publication, deployment, or regex ownership instructions.

- [ ] **Step 3: Verify relative links and file scope**

Run:

```bash
test -f docs/character-authoring/research-grounded-persona-writer-standard-v1.md
test -f docs/character-authoring/persona-authoring-methodology-v1.md
test -f docs/content/prompt-authoring-guide.md
rg -n 'research-grounded-persona-writer-standard-v1.md' docs/character-authoring/persona-authoring-methodology-v1.md docs/content/prompt-authoring-guide.md
git diff --name-only HEAD~2 -- docs/character-authoring/research-grounded-persona-writer-standard-v1.md docs/character-authoring/persona-authoring-methodology-v1.md docs/content/prompt-authoring-guide.md
git status --short
```

Expected link count: two. Expected implementation file scope: the standard plus the two existing guides. Unrelated dirty-worktree files may remain modified or untracked, but they must not be staged.

- [ ] **Step 4: Run the final documentation audit**

Run:

```bash
rg -n 'TBD|TODO|PLACEHOLDER|추후 결정|적절히|알아서' docs/character-authoring/research-grounded-persona-writer-standard-v1.md && exit 1 || true
git diff --check -- docs/character-authoring/research-grounded-persona-writer-standard-v1.md docs/character-authoring/persona-authoring-methodology-v1.md docs/content/prompt-authoring-guide.md
git diff -- docs/character-authoring/research-grounded-persona-writer-standard-v1.md docs/character-authoring/persona-authoring-methodology-v1.md docs/content/prompt-authoring-guide.md
```

Manually confirm:

- every research source is primary and its publication status is accurate;
- every product threshold is labeled as a project choice;
- Final Character Brief v1 is unambiguously a failed effectiveness gate;
- the standard does not claim that compactness alone improves generation;
- no Wang-specific wording entered a shared prompt rule;
- no code, schema, data, pointer, API, or runtime-call change is included.

- [ ] **Step 5: Commit Task 3**

```bash
git add docs/character-authoring/persona-authoring-methodology-v1.md docs/content/prompt-authoring-guide.md
git commit -m "docs: link persona writer standard from authoring guides"
```

- [ ] **Step 6: Record final handoff evidence**

Run:

```bash
git log -3 --oneline
git status --short
```

Report the standard path, the three implementation commits, the Final Character Brief v1 negative result, and the fact that unrelated user changes remain untouched.
