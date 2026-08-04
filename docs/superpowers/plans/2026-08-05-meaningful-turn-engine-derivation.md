# Meaningful Turn 엔진 파생 (PRD v0.17) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** meaningful turn을 assessor LLM 판단에서 RelationshipEngine 파생 사실로 전환하고, PRD v0.17·SDD v1.6·버전 bump·Golden v5.1.0까지 정합하게 반영한다.

**Architecture:** 엔진 한 줄 변경(`meaningful = has_evidence`)이 유일한 동작 변경이다. assessor 스키마·프롬프트는 그대로 두고 `meaningful` 필드는 수신·기록만 한다. metric 정의 변경이므로 settlement 상수 2종을 bump하고, loader가 manifest pin을 런타임 상수와 대조하므로 Golden v5.1.0(내용 동일, pin만 갱신)을 같은 커밋으로 신설한다. 문서(PRD → SDD → CLAUDE.md)는 SSOT 파생 순서로 갱신한다.

**Tech Stack:** Python 3.12+, uv, pytest, ruff. LLM provider 호출 없음(전부 로컬).

**Spec:** `docs/superpowers/specs/2026-08-05-meaningful-turn-definition-design.md`

## Global Constraints

- 모든 태스크 종료 시 `uv run pytest -q` 전체 통과, `uv run ruff check .` 통과.
- `data/evaluation/core-split-chapter-golden-v5.0.0/`은 불변 보존 — 어떤 파일도 수정 금지.
- live provider 호출 금지. Golden live 재실행은 P2로 별도 계획(스펙 §8).
- assessor 프롬프트(`domain/prompting/split.py`)와 `turn-assessment-v1` 스키마는 수정 금지.
- 커밋 메시지는 마지막 줄에 `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`를 넣는다.
- 확정 정의 문안(모든 문서에 동일하게 사용):
  > meaningful turn은 엔진이 해당 턴에 실제 반영한 evidence — 0이 아닌 적용 delta, 새 flag, 새 blocker — 가 하나 이상 있는 턴이다. positive meaningful turn은 그중 적용 delta 합이 양수이고 새 blocker가 없는 턴이다. meaningful 여부는 RelationshipEngine이 파생하는 결정론적 사실이며, assessor의 `meaningful` 필드는 turn-assessment-v1 호환을 위해 유지하되 판정 입력으로 사용하지 않는다.

---

### Task 1: RelationshipEngine meaningful 파생 전환 (TDD)

**Files:**
- Modify: `src/relationship_quest_chat/domain/relationship/engine.py:61`
- Test: `tests/test_relationship_engine.py` (파일 끝에 테스트 3개 추가)

**Interfaces:**
- Consumes: `RelationshipEngine.apply(run_id, turn_no, state, proposal) -> RelationshipTransition`, `CoreTurnProposal(dialogue, impacts, meaningful, flag_candidates=..., blocker_candidates=...)`, 테스트 파일 상단의 `make_impact(axis, reason_code, *, direction, magnitude)` 헬퍼 (기존 그대로).
- Produces: `TurnEvidenceRecord.meaningful`이 `proposal.meaningful`과 무관하게 반영 evidence 존재 여부로 결정된다. 이후 태스크는 이 의미론을 전제한다. `_proposal_digest`의 `"meaningful": proposal.meaningful` 기록(engine.py:225)은 assessor 원값 감사용으로 유지된다.

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_relationship_engine.py` 파일 끝에 추가:

```python
def test_meaningful_is_derived_from_applied_evidence_not_assessor_flag() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="유효한 긍정 근거가 있지만 assessor는 meaningful을 부정한다.",
            impacts=(make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
            meaningful=False,
        ),
    )

    assert transition.evidence.meaningful is True
    assert transition.evidence.positive is True


def test_meaningful_requires_applied_evidence() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="반영할 evidence가 없는 일상 대화.",
            impacts=(),
            meaningful=True,
        ),
    )

    assert transition.evidence.meaningful is False
    assert transition.evidence.positive is False


def test_fully_dampened_repetition_is_not_meaningful() -> None:
    engine = RelationshipEngine()
    state = RelationshipState()
    last = None
    for turn_no in range(1, 5):
        last = engine.apply(
            run_id="run",
            turn_no=turn_no,
            state=state,
            proposal=CoreTurnProposal(
                dialogue="같은 공통 관심사를 반복한다.",
                impacts=(make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
                meaningful=True,
            ),
        )
        state = last.after

    assert last is not None
    assert last.evidence.applied_impacts[0].delta == 0
    assert last.evidence.meaningful is False
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_relationship_engine.py -v -k meaningful`
Expected: `test_meaningful_is_derived_from_applied_evidence_not_assessor_flag` FAIL (`assert False is True` — 현재 엔진은 assessor False를 그대로 통과시킴). 나머지 2개는 PASS (기존 방어 동작의 회귀 고정).

- [ ] **Step 3: 엔진 한 줄 변경**

`src/relationship_quest_chat/domain/relationship/engine.py:61`:

```python
# 변경 전
        meaningful = proposal.meaningful and has_evidence
# 변경 후
        meaningful = has_evidence
```

`proposal.meaningful`은 `_proposal_digest`(engine.py:225)에서 계속 기록되므로 unused가 되지 않는다.

- [ ] **Step 4: 전체 테스트 통과 확인**

Run: `uv run pytest -q && uv run ruff check .`
Expected: 전체 PASS (기존 테스트는 모두 `meaningful=True`로 작성돼 있어 이 변경으로 깨지지 않음), ruff 통과.

- [ ] **Step 5: Commit**

```bash
git add tests/test_relationship_engine.py src/relationship_quest_chat/domain/relationship/engine.py
git commit -m "feat: derive meaningful from applied evidence in RelationshipEngine

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 2: settlement 버전 bump + Golden v5.1.0 신설

**주의:** `split_golden_loader.py:191-202`가 manifest pin을 런타임 상수와 대조해 mismatch 시 실패한다. 상수 bump와 v5.1.0 신설·테스트 repoint는 반드시 이 한 태스크(한 커밋)에서 함께 한다. 중간에 테스트를 돌리면 실패하는 것이 정상이다.

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/settlement.py:20-21`
- Create: `data/evaluation/core-split-chapter-golden-v5.1.0/manifest.json`
- Create: `data/evaluation/core-split-chapter-golden-v5.1.0/scenarios.jsonl` (v5.0.0 복사)
- Modify: `tests/test_split_golden_dataset.py:13,20`
- Modify: `tests/test_split_chapter_live.py:19`
- Modify: `tests/test_evaluation_cli.py:12,147`
- Modify: `tests/test_langfuse_split_dataset.py:13`

**Interfaces:**
- Consumes: Task 1의 엔진 의미론 (버전 bump가 표시하는 대상).
- Produces: `FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v2"`, `FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v5"`. 이후 문서 태스크가 이 이름을 인용한다. settlement 판정표(임계값 4/2)는 변경하지 않는다.

- [ ] **Step 1: settlement 상수 bump**

`src/relationship_quest_chat/domain/chapter/settlement.py:20-21`:

```python
# 변경 전
FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v1"
FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v4"
# 변경 후
FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v2"
FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v5"
```

- [ ] **Step 2: Golden v5.1.0 디렉토리 생성**

```bash
mkdir -p data/evaluation/core-split-chapter-golden-v5.1.0
cp data/evaluation/core-split-chapter-golden-v5.0.0/scenarios.jsonl \
   data/evaluation/core-split-chapter-golden-v5.1.0/scenarios.jsonl
```

`data/evaluation/core-split-chapter-golden-v5.1.0/manifest.json`을 다음 내용으로 생성 (v5.0.0 대비 변경: `version`, `settlementRuleSetVersion`, `metricCatalogVersion` 3개 필드만):

```json
{
  "datasetId": "core-first-meeting-split-chapter-golden",
  "version": "5.1.0",
  "status": "DRAFT_PRODUCT_CANDIDATE",
  "scenarioSchemaVersion": "split-golden-scenario-v1",
  "personaRevision": "han-seoyun-musical-r3",
  "runtimeContractVersion": "split-dialogue-async-assessment-final-settlement-v1",
  "promptVersions": {
    "DIALOGUE": "first-meeting-dialogue-writer-v1",
    "ASSESSOR": "first-meeting-turn-assessor-v1",
    "FINAL_DIALOGUE": "first-meeting-final-dialogue-writer-v1"
  },
  "modelConfigVersions": {
    "DIALOGUE": "dialogue-gemini-3-6-flash-minimal-v1",
    "ASSESSOR": "assessor-gemini-3-6-flash-low-v1",
    "FINAL_DIALOGUE": "final-dialogue-gemini-3-6-flash-minimal-v1"
  },
  "relationshipRuleSetVersion": "core-relationship-rules-v1",
  "chapterTemplateVersion": "first-meeting-cafe-context-v1",
  "proposalRouterVersion": "first-meeting-final-proposal-router-v1",
  "settlementRuleSetVersion": "first-meeting-settlement-rules-v2",
  "metricCatalogVersion": "first-meeting-success-metrics-v5",
  "topicEventRuleSetVersion": "core-topic-event-rules-v1",
  "objectiveEventRuleSetVersion": "core-objective-event-rules-v1",
  "scenarioFiles": [
    "scenarios.jsonl"
  ],
  "expectedOutcomes": {
    "PASS": 6,
    "HOLD": 2,
    "FAIL": 2
  },
  "createdAt": "2026-08-05"
}
```

- [ ] **Step 3: 테스트 4개 파일 repoint**

각 파일에서 문자열 교체:

- `tests/test_split_golden_dataset.py:13` — `"core-split-chapter-golden-v5.0.0"` → `"core-split-chapter-golden-v5.1.0"`
- `tests/test_split_golden_dataset.py:20` — `assert snapshot.manifest.version == "5.0.0"` → `== "5.1.0"`
- `tests/test_split_chapter_live.py:19` — `"core-split-chapter-golden-v5.0.0"` → `"core-split-chapter-golden-v5.1.0"`
- `tests/test_evaluation_cli.py:12` — `"core-split-chapter-golden-v5.0.0"` → `"core-split-chapter-golden-v5.1.0"`
- `tests/test_evaluation_cli.py:147` — `assert output["version"] == "5.0.0"` → `== "5.1.0"`
- `tests/test_langfuse_split_dataset.py:13` — `"core-split-chapter-golden-v5.0.0"` → `"core-split-chapter-golden-v5.1.0"`

- [ ] **Step 4: 잔여 참조 없음 확인 + 전체 테스트**

Run: `grep -rn "core-split-chapter-golden-v5.0.0" src tests scripts`
Expected: 출력 없음 (data/ 안의 v5.0.0 원본은 그대로 남는 것이 정상).

Run: `uv run pytest -q && uv run ruff check .`
Expected: 전체 PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/chapter/settlement.py \
        data/evaluation/core-split-chapter-golden-v5.1.0 \
        tests/test_split_golden_dataset.py tests/test_split_chapter_live.py \
        tests/test_evaluation_cli.py tests/test_langfuse_split_dataset.py
git commit -m "feat: bump settlement metric/rule versions and add Golden v5.1.0

Metric definition change (engine-derived meaningful) requires new
metric catalog and settlement rule versions per PRD; Golden v5.1.0
re-pins the manifest with identical scenarios, v5.0.0 preserved.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 3: PRD v0.17 개정

**Files:**
- Modify: `docs/product/relationship-quest-character-chat-prd.md` (4곳: 3행, 752행 §9.1.2, 1030행 §11.1, 2479행 §23-5)

**Interfaces:**
- Consumes: Global Constraints의 확정 정의 문안, Task 2의 버전 이름.
- Produces: PRD Draft v0.17 — Task 4의 SDD·CLAUDE.md가 이 버전을 인용한다.

**주의:** PRD 2058행 부근의 `first-meeting-success-metrics-v4` 언급은 과거 평가 기록 서술이므로 수정하지 않는다 (소급 수정 금지 원칙).

- [ ] **Step 1: 문서 상태 bump (3행)**

```text
# 변경 전
- 문서 상태: Draft v0.16
# 변경 후
- 문서 상태: Draft v0.17
```

- [ ] **Step 2: §9.1.2 제목과 정의 본문 (752행)**

제목 변경:

```text
# 변경 전
#### 9.1.2 First-meeting Metric Catalog v4
# 변경 후
#### 9.1.2 First-meeting Metric Catalog v5
```

이어서 metric 표 헤더 행(`| metric ID | 타입·범위 | 기준 | 역할 |`) 바로 앞에 다음 단락을 삽입 (앞뒤 빈 줄 포함):

```text
meaningful turn은 엔진이 해당 턴에 실제 반영한 evidence — 0이 아닌 적용 delta, 새 flag,
새 blocker — 가 하나 이상 있는 턴이다. positive meaningful turn은 그중 적용 delta 합이
양수이고 새 blocker가 없는 턴이다. meaningful 여부는 RelationshipEngine이 파생하는
결정론적 사실이며, assessor의 `meaningful` 필드는 turn-assessment-v1 호환을 위해
유지하되 판정 입력으로 사용하지 않는다.
```

- [ ] **Step 3: §11.1 검증 규칙 수정 (1030행)**

```text
# 변경 전
- `meaningful`과 flag·blocker 후보는 LLM의 최종 판정이 아니며 엔진이 evidence와 rule로 재검증한다.
# 변경 후
- flag·blocker 후보는 LLM의 최종 판정이 아니며 엔진이 evidence와 rule로 재검증한다. `meaningful`은 엔진이 반영된 evidence에서 직접 파생하며 LLM 값은 판정에 사용하지 않는다.
```

- [ ] **Step 4: §23-5 확정 마커 (2479행)**

```text
# 변경 전
5. meaningful turn, distinct positive reason, 필수 evidence와 blocker의 초기 정의는 무엇인가?
# 변경 후
5. `[확정 v0.17]` meaningful turn은 엔진이 실제 반영한 evidence에서 파생하는 결정론적 사실로 확정한다. positive meaningful turn은 적용 delta 합이 양수이고 새 blocker가 없는 턴이다. distinct positive reason·필수 evidence·blocker는 기존 reason code enum과 rule set의 운영 정의를 유지한다.
```

- [ ] **Step 5: Commit**

```bash
git add docs/product/relationship-quest-character-chat-prd.md
git commit -m "docs: PRD v0.17 - engine-derived meaningful turn definition

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 4: SDD 06 v1.6 + CLAUDE.md 동기화

**Files:**
- Modify: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md` (3행, 5행, §6, §14)
- Modify: `CLAUDE.md` (SSOT/SDD 버전 표기, §3 정산 규칙, §6 테스트 수)

**Interfaces:**
- Consumes: Task 3의 PRD v0.17, Task 2의 버전 이름, Global Constraints의 정의 문안.
- Produces: 문서 3종이 같은 정의·버전을 가리키는 최종 상태.

- [ ] **Step 1: SDD 헤더 갱신**

3행:

```text
# 변경 전
- 문서 상태: Draft v1.5 — 최종 관계·최종 act Langfuse session score live 검증 완료, DB 검증 전
# 변경 후
- 문서 상태: Draft v1.6 — meaningful turn 엔진 파생 정의 반영, DB 검증 전
```

5행:

```text
# 변경 전
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.16
# 변경 후
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.17
```

- [ ] **Step 2: SDD §6 정의 단락 추가**

§6 소유권 표의 마지막 행 `| objective confirmation | final settlement + ObjectiveEventEngine |` 뒤, `## 7` 제목 앞에 다음 단락 삽입 (앞뒤 빈 줄 포함):

```text
meaningful turn은 엔진이 해당 턴에 실제 반영한 evidence — 0이 아닌 적용 delta, 새 flag,
새 blocker — 가 하나 이상 있는 턴이다. positive meaningful turn은 그중 적용 delta 합이
양수이고 새 blocker가 없는 턴이다. assessor의 `meaningful` 필드는 turn-assessment-v1
호환을 위해 유지하되 판정 입력으로 사용하지 않는다. 이 정의는
`first-meeting-success-metrics-v5`와 `first-meeting-settlement-rules-v2`부터 적용되며,
그 이전 live 결과는 이전 정의 기준의 기록으로 보존한다.
```

- [ ] **Step 3: SDD §14 완료 목록 추가**

완료 목록의 마지막 항목 `- async assessor와 settlement가 추가된 뒤에도 trace 대표 I/O가 사용자 발화·캐릭터 대사를 유지` 뒤에 추가:

```text
- meaningful turn 엔진 파생 전환, settlement metric catalog v5·rules v2 bump, Golden v5.1.0 re-pin
```

- [ ] **Step 4: CLAUDE.md 갱신**

버전 표기 2곳:

```text
# 변경 전
- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.16
- 구현 SDD: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md` Draft v1.4
# 변경 후
- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.17
- 구현 SDD: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md` Draft v1.6
```

§3 정산 규칙에서 `정산은 proposal 발화가 들어오기 직전 state와 ledger만 읽는다. proposal 자체로 readiness를` 로 시작하는 단락 앞에 다음 단락 삽입:

```text
meaningful turn은 엔진이 실제 반영한 evidence(0이 아닌 적용 delta, 새 flag, 새 blocker)가
있는 턴이며 assessor의 meaningful 필드는 판정에 쓰지 않는다. 현행 버전은
`first-meeting-success-metrics-v5`, `first-meeting-settlement-rules-v2`,
Golden `core-split-chapter-golden-v5.1.0`이다.
```

§6 검증 상태의 테스트 수 갱신: `uv run pytest -q`를 실행해 실제 출력 수로 `# 178 passed`를 교체한다 (예상: `# 183 passed` — 기존 180 + Task 1의 3개).

- [ ] **Step 5: 최종 검증 + Commit**

Run: `uv run pytest -q && uv run ruff check .`
Expected: 전체 PASS.

```bash
git add docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md CLAUDE.md
git commit -m "docs: sync SDD 06 v1.6 and CLAUDE.md with meaningful definition

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

## 후속 (이 계획 범위 밖)

- P0 assessor candidate에 프롬프트 meaningful 문구 정리를 비기능 변경으로 편입 (스펙 §6.3).
- P2에서 baseline·candidate를 새 metric 기준으로 live 재실행 (스펙 §8.2, dry-run·call budget 선확인).
