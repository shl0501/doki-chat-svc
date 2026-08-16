# Assessor 사유 어휘 13종 승격 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 서빙 assessor의 사유 어휘를 8종(`relationship-rules-v1`)에서 13종(`relationship-rules-v2`)으로 옮기되, 진행 중 run은 pin한 규칙표를 계속 쓰게 한다.

**Architecture:** 어휘는 (1) 규칙표 `RelationshipRuleSet`, (2) 응답 JSON Schema enum, (3) 발행 split prompt bundle의 assessor 본문 세 곳에 짝으로 산다. 코드는 run이 pin한 번들의 `relationshipRuleSetVersion` 문자열 하나로 validator와 엔진 규칙표를 고르도록 배선하고(`RelationshipRuleSet.for_version`), 콘텐츠는 번들 6 → 챕터 정의 6 → quest 2 → pointer 순으로 **새 revision**을 발행한다. 스펙: `docs/superpowers/specs/2026-08-16-assessor-vocab-13-promotion-design.md`.

**Tech Stack:** Python 3.12, uv, pytest, ruff, SQLAlchemy/Alembic(검증 단계), FastAPI(검증 단계). LLM provider 호출 없음.

## Global Constraints

- versioned 자산(번들·챕터 정의·quest·규칙표 v1/v2·Golden)은 **제자리 수정 금지** — 새 revision 파일만 추가한다. 이미 발행된 revision 본문이 바뀌면 `publish`가 전체 중단한다.
- 번들 필드 짝: `compilerOptions.assessorVocabulary: "v2"` ⇔ `assessment.relationshipRuleSetVersion: "relationship-rules-v1"`, `"v3"` ⇔ `"relationship-rules-v2"`. 이름이 어긋나 보여도 이것이 정본(`_r5_assessor_contract` docstring).
- 신규 번들 `assessment.promptVersion`은 `first-meeting-turn-assessor-r5-v2` / `first-date-turn-assessor-r5-v2` / `some-date-turn-assessor-r5-v2`, `responseSchemaVersion`은 `turn-assessment-v1`(불변).
- `ChapterRuntime()` 기본 생성자·기본 엔진(v1), `RelationshipEngine`, `TurnAssessmentValidator` 시그니처, run pin 스키마는 바꾸지 않는다.
- 정산 문턱·writer/final 프롬프트·모델 설정·Golden 데이터셋 pin·Langfuse mirror는 불변.
- 커밋 메시지는 CLAUDE.md §10 템플릿(`<type>(<scope>): 요약` + `[왜]/[무엇을]/[영향]`, `Refs` 생략, 끝에 `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`).
- JSON 저작 형식: `json.dumps(payload, ensure_ascii=False, indent=2) + "\n"`, UTF-8, LF (현행 파일 전부 이 형식과 byte-round-trip 확인됨).
- 검증은 최소선: 기본 스위트·ruff·로컬 pg publish/verify·`-m pg`·`/ready`·dry-run. provider 호출 금지.
- hex 정렬 프로그램(페이즈 A~E + 별칭 제거)은 **완료**돼 있다(HEAD `525d6dc`, `uv run pytest -q` 1748 passed / 158 skipped). 이 계획은 그 이름을 쓴다: `application/chapter_runtime.py`의 `ChapterRuntime`/`ChapterRuntimeViolation`, `application/chapter_generation.py`의 `ChapterModelPipeline`, `domain/chapter_output_contracts.py`의 `TurnAssessmentValidator`, `assessment_worker/loop.py`, `adapters/http/service.py`의 `RunStore`, `adapters/storage/in_memory.py`의 `InMemoryChapterRunRepository`, `domain/chapter/snapshot.py`의 `ChapterSnapshot`. 별칭 모듈(`split_*`, `chat_worker`, `Poc*`)은 더 이상 없다 — 옛 이름이 보이면 이 계획의 오타다.

---

## File Structure

| 파일 | 역할 | 변경 |
|---|---|---|
| `src/relationship_quest_chat/domain/relationship/rules.py` | 규칙표 v1/v2 정의 | `for_version` classmethod 추가 |
| `src/relationship_quest_chat/domain/prompting/bundles.py` | 번들 파서 | 어휘↔규칙표 짝 검증 |
| `src/relationship_quest_chat/domain/chapter_output_contracts.py` | 세 validator | `TurnAssessmentValidator.relationship_rules` 프로퍼티 |
| `src/relationship_quest_chat/application/chapter_generation.py` | `ChapterModelPipeline` | `relationship_rules` 프로퍼티 |
| `src/relationship_quest_chat/application/pipeline.py` | `PipelineFactory.make` | 번들 규칙표로 validator 주입 |
| `src/relationship_quest_chat/application/chapter_runtime.py` | `ChapterRuntime` | `submit_assessment(relationship_rules=)` |
| `src/relationship_quest_chat/application/turn_intake.py` | 인라인 평가·barrier 재시도 | `rec.pipeline.relationship_rules` 전달 (2곳) |
| `src/relationship_quest_chat/assessment_worker/loop.py` | assessment 워커 | `_assess`가 규칙표도 돌려주고 `_record`가 전달 |
| `data/split_prompt_bundles/*.json` (신규 6) | assessor 본문 13종 | 새 revision |
| `data/chapter_definitions/*-v2.json` (신규 6) | 번들 pin | 새 revision |
| `data/quests/han-seoyun-quest-v3.json`, `data/quests/wang-dagyeong-quest-v4.json` | 챕터 revision pin | 새 revision |
| `data/pointers/content-pointers-v1.json` | 현재 서빙 quest | quest 2줄 이동 |
| `tests/test_relationship_rules_resolver.py` (신규) | Task 1 | |
| `tests/test_split_prompt_bundle_pairing.py` (신규) | Task 2 | |
| `tests/test_assessor_rules_per_run.py` (신규) | Task 3~5 | |
| `tests/test_published_assessor_vocabulary.py` (신규) | Task 6 | |
| `tests/test_poc_live_generation.py`, `tests/test_chat_worker.py` | 파이프라인 더블 | `relationship_rules` 속성 |
| `CLAUDE.md`, `README.md`, `docs/evaluations/assessor-vocab-13-promotion-20260816.md`(신규), `outputs/chat-svc-report-section-short-20260816.md` | 문서 | Task 8 |

---

### Task 1: `RelationshipRuleSet.for_version` — 발행 문자열 → 규칙표

**Files:**
- Modify: `src/relationship_quest_chat/domain/relationship/rules.py` (클래스 `RelationshipRuleSet`, `v2()` 아래)
- Test: `tests/test_relationship_rules_resolver.py` (신규)

**Interfaces:**
- Produces: `RelationshipRuleSet.for_version(version: str) -> RelationshipRuleSet` — `"relationship-rules-v1"`→`bootstrap()`, `"relationship-rules-v2"`→`v2()`, 그 외 `RelationshipRuleViolation`. 이후 Task 3·6이 이 이름을 그대로 쓴다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/test_relationship_rules_resolver.py
"""`RelationshipRuleSet.for_version` — 번들·run pin의 발행 문자열을 규칙표로 푼다.

번들 `assessment.relationshipRuleSetVersion`과 run pin `validator_rule_set_version`은
`relationship-rules-v1|v2`이고, 규칙표 자체의 `version`은 `core-relationship-rules-v1|v2`다.
두 이름 체계를 잇는 곳은 이 resolver 하나뿐이어야 한다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet


def test_for_version_maps_published_v1_to_bootstrap() -> None:
    rules = RelationshipRuleSet.for_version("relationship-rules-v1")
    assert rules == RelationshipRuleSet.bootstrap()
    assert rules.version == "core-relationship-rules-v1"
    assert len(rules.reason_rules) == 8


def test_for_version_maps_published_v2_to_thirteen_codes() -> None:
    rules = RelationshipRuleSet.for_version("relationship-rules-v2")
    assert rules == RelationshipRuleSet.v2()
    assert rules.version == "core-relationship-rules-v2"
    codes = {rule.code for rule in rules.reason_rules}
    assert len(codes) == 13
    assert {"AWKWARD_OVERSTEP", "DISENGAGED_RESPONSE", "PRESSURE_OR_HOSTILITY"} <= codes


@pytest.mark.parametrize(
    "version",
    ["core-relationship-rules-v1", "core-relationship-rules-v2", "relationship-rules-v3", "", "v2"],
)
def test_for_version_rejects_internal_or_unknown_names(version: str) -> None:
    with pytest.raises(RelationshipRuleViolation, match="rule set version"):
        RelationshipRuleSet.for_version(version)
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_relationship_rules_resolver.py -q`
Expected: FAIL — `AttributeError: type object 'RelationshipRuleSet' has no attribute 'for_version'`

- [ ] **Step 3: 최소 구현**

`rules.py`의 `RelationshipRuleSet` 클래스 안, `v2()` classmethod 바로 아래에 추가:

```python
    @classmethod
    def for_version(cls, version: str) -> RelationshipRuleSet:
        """Resolve a *published* rule-set pin to its immutable rule set.

        The input is the string a split prompt bundle carries in
        `assessment.relationshipRuleSetVersion` and a run stores in its assessor
        generation pin (`validator_rule_set_version`) — `relationship-rules-v1|v2`.
        The rule sets' own `version` strings (`core-relationship-rules-v*`) are
        deliberately NOT accepted here: pins and bundles are the only callers, and a
        second spelling would let a caller bypass the bundle pairing check.
        """
        if version == "relationship-rules-v1":
            return cls.bootstrap()
        if version == "relationship-rules-v2":
            return cls.v2()
        raise RelationshipRuleViolation(f"unknown relationship rule set version: {version!r}")
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_relationship_rules_resolver.py tests/test_relationship_rules_v2.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/relationship/rules.py tests/test_relationship_rules_resolver.py
git commit -F - <<'EOF'
feat(relationship): resolve published rule set pins to rule sets

[왜]
번들과 run pin은 relationship-rules-v1|v2 문자열을 쓰고 규칙표는
core-relationship-rules-v*를 쓴다. 두 이름을 잇는 곳이 없어 서빙이 v2 규칙표를
고를 길이 없었다.

[무엇을]
- RelationshipRuleSet.for_version(version) 추가 — 발행 문자열 두 개만 받는다
- 내부 이름·미지 문자열은 RelationshipRuleViolation

[영향]
동작 변화 없음(호출자 없음). 이후 파이프라인·런타임이 이 resolver로 규칙표를 고른다.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 2: 번들 파서 — 어휘 ↔ 규칙표 짝 검증

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/bundles.py` (`parse_split_prompt_bundle`)
- Test: `tests/test_split_prompt_bundle_pairing.py` (신규)

**Interfaces:**
- Produces: 모듈 상수 `RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY: dict[str, str] = {"v2": "relationship-rules-v1", "v3": "relationship-rules-v2"}` (Task 6 콘텐츠 테스트가 import). 불일치 시 `SplitPromptBundleError`.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/test_split_prompt_bundle_pairing.py
"""번들 파서는 assessorVocabulary와 relationshipRuleSetVersion의 짝을 강제한다.

v2 ⇔ relationship-rules-v1, v3 ⇔ relationship-rules-v2. 짝이 어긋난 번들은 파일 로드와
publish 양쪽에서 거절돼야 13코드 프롬프트가 8코드 validator와 조용히 짝지어지는 일이 없다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
    SplitPromptBundleError,
    parse_split_prompt_bundle,
)

DATA = Path(__file__).resolve().parents[1] / "data" / "split_prompt_bundles"
BASE_REVISION = "first-meeting-generic-r5-v3"


def _payload() -> dict:
    return json.loads((DATA / f"{BASE_REVISION}.json").read_text(encoding="utf-8"))


def test_pairing_table_is_the_documented_one() -> None:
    assert RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY == {
        "v2": "relationship-rules-v1",
        "v3": "relationship-rules-v2",
    }


def test_published_v2_bundle_still_parses() -> None:
    bundle = parse_split_prompt_bundle(BASE_REVISION, _payload(), "digest")
    assert bundle.assessor_vocabulary == "v2"
    assert bundle.assessment.relationship_rule_set_version == "relationship-rules-v1"


def test_v3_vocabulary_with_rules_v1_is_rejected() -> None:
    payload = copy.deepcopy(_payload())
    payload["compilerOptions"]["assessorVocabulary"] = "v3"
    with pytest.raises(SplitPromptBundleError, match="does not pair"):
        parse_split_prompt_bundle(BASE_REVISION, payload, "digest")


def test_v2_vocabulary_with_rules_v2_is_rejected() -> None:
    payload = copy.deepcopy(_payload())
    payload["assessment"]["relationshipRuleSetVersion"] = "relationship-rules-v2"
    with pytest.raises(SplitPromptBundleError, match="does not pair"):
        parse_split_prompt_bundle(BASE_REVISION, payload, "digest")


def test_v3_vocabulary_with_rules_v2_parses() -> None:
    payload = copy.deepcopy(_payload())
    payload["compilerOptions"]["assessorVocabulary"] = "v3"
    payload["assessment"]["relationshipRuleSetVersion"] = "relationship-rules-v2"
    bundle = parse_split_prompt_bundle(BASE_REVISION, payload, "digest")
    assert bundle.assessor_vocabulary == "v3"
    assert bundle.assessment.relationship_rule_set_version == "relationship-rules-v2"
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_split_prompt_bundle_pairing.py -q`
Expected: FAIL — `ImportError: cannot import name 'RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY'`

- [ ] **Step 3: 최소 구현**

`bundles.py`: `_COMPILER_FIELDS` 정의 아래에 상수 추가, `parse_split_prompt_bundle`에서 `SplitPromptBundle(...)`을 만들기 **직전**에 짝 검증을 넣는다.

```python
# _COMPILER_FIELDS 바로 아래
# 어휘 라벨과 규칙표 이름은 숫자가 어긋난다(`_r5_assessor_contract` docstring이 정본):
# "v2" = 8코드 rule-set v1, "v3" = 13코드 rule-set v2. 이 표가 두 필드를 묶는 유일한 곳이다.
RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY: dict[str, str] = {
    "v2": "relationship-rules-v1",
    "v3": "relationship-rules-v2",
}
```

```python
    # parse_split_prompt_bundle 안, `response_contexts = ...` 뒤 / `return SplitPromptBundle(` 앞
    assessor_vocabulary = _choice(
        compiler["assessorVocabulary"], "compilerOptions.assessorVocabulary", {"v2", "v3"}
    )
    rule_set_version = _text(
        assessment["relationshipRuleSetVersion"], "assessment.relationshipRuleSetVersion"
    )
    expected_rule_set = RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY[assessor_vocabulary]
    if rule_set_version != expected_rule_set:
        raise SplitPromptBundleError(
            f"assessment.relationshipRuleSetVersion {rule_set_version!r} does not pair with "
            f"compilerOptions.assessorVocabulary {assessor_vocabulary!r} "
            f"(expected {expected_rule_set!r})"
        )
```

그리고 `return SplitPromptBundle(...)` 안의 두 자리를 위 지역 변수로 바꾼다:

```python
        assessment=AssessmentPromptDefinition(
            **_role_kwargs(assessment, "assessment"),
            relationship_rule_set_version=rule_set_version,
        ),
        ...
        assessor_vocabulary=assessor_vocabulary,
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_split_prompt_bundle_pairing.py tests/test_content_parsers.py tests/test_content_loader.py tests/test_content_publish.py -q`
Expected: PASS (현행 번들 6개는 전부 v2+rules-v1이라 통과)

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/prompting/bundles.py tests/test_split_prompt_bundle_pairing.py
git commit -F - <<'EOF'
feat(content): pair bundle assessor vocabulary with its rule set

[왜]
assessorVocabulary(v2/v3)와 relationshipRuleSetVersion(rules-v1/v2)은 같은 사실을
두 번 적는다. 짝이 어긋난 번들이 발행되면 13코드 프롬프트가 8코드 validator와
조용히 만난다.

[무엇을]
- RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY 표와 파서 검증
- 불일치는 SplitPromptBundleError → 파일 로드·publish 모두 거절

[영향]
현행 발행 번들 6개는 전부 짝이 맞아 동작 변화 없음.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 3: 파이프라인 — 번들 규칙표로 validator 주입, `relationship_rules` 노출

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter_output_contracts.py` (`TurnAssessmentValidator`, `relationship_rule_set_version` 프로퍼티 옆)
- Modify: `src/relationship_quest_chat/application/chapter_generation.py` (`ChapterModelPipeline`, `assessment_rule_set_version` 프로퍼티 옆)
- Modify: `src/relationship_quest_chat/application/pipeline.py` (`PipelineFactory.make`)
- Test: `tests/test_assessor_rules_per_run.py` (신규)

**Interfaces:**
- Consumes: `RelationshipRuleSet.for_version` (Task 1)
- Produces: `TurnAssessmentValidator.relationship_rules -> RelationshipRuleSet`, `ChapterModelPipeline.relationship_rules -> RelationshipRuleSet` (Task 5 호출부가 읽는다). `PipelineFactory.make`가 `assessment_validator=TurnAssessmentValidator(RelationshipRuleSet.for_version(prompt_bundle.assessment.relationship_rule_set_version))`를 넘긴다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/test_assessor_rules_per_run.py
"""run이 pin한 번들의 relationshipRuleSetVersion 하나로 validator와 엔진 규칙표를 고른다.

Task 3: 팩토리가 번들 규칙표로 validator를 만든다.
Task 4: 런타임 submit_assessment(relationship_rules=)가 그 규칙표로 project한다.
Task 5: 인라인 store와 assessment 워커가 파이프라인의 규칙표를 넘긴다.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClients

DATA = Path(__file__).resolve().parents[1] / "data"


class _StubRoleClients:
    def clients_for(self, _bundle):
        client = StubStructuredAuthorClient([])
        return RoleClients(dialogue=client, assessor=client, final=client)


def _make_pipeline(*, rule_set_version: str, vocabulary: str):
    source = FileContentSource(DATA)
    quest = quest_for_character(source, "han-seoyun")
    binding = quest.binding_for("FIRST_MEETING_CAFE")
    content = resolve_quest_chapter(source, quest, "FIRST_MEETING_CAFE")
    bundle = replace(
        content.prompt_bundle,
        assessment=replace(
            content.prompt_bundle.assessment, relationship_rule_set_version=rule_set_version
        ),
        assessor_vocabulary=vocabulary,
    )
    factory = PipelineFactory(_StubRoleClients(), content_source=source)
    return factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=binding.profile_revision,
        chapter_id="FIRST_MEETING_CAFE",
        assets=content.assets,
        prior_archives=(),
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=bundle,
        required_predecessors=quest.predecessors("FIRST_MEETING_CAFE"),
    )


def test_factory_pipeline_uses_v1_rules_for_a_rules_v1_bundle() -> None:
    pipeline = _make_pipeline(rule_set_version="relationship-rules-v1", vocabulary="v2")
    assert pipeline.relationship_rules == RelationshipRuleSet.bootstrap()
    assert pipeline.assessment_rule_set_version == "core-relationship-rules-v1"


def test_factory_pipeline_uses_v2_rules_for_a_rules_v2_bundle() -> None:
    pipeline = _make_pipeline(rule_set_version="relationship-rules-v2", vocabulary="v3")
    assert pipeline.relationship_rules == RelationshipRuleSet.v2()
    assert pipeline.assessment_rule_set_version == "core-relationship-rules-v2"
    codes = {rule.code for rule in pipeline.relationship_rules.reason_rules}
    assert "SINCERE_COMPLIMENT" in codes
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_rules_per_run.py -q`
Expected: FAIL — `AttributeError: 'ChapterModelPipeline' object has no attribute 'relationship_rules'` (v1 테스트), v2 테스트는 `assessment_rule_set_version == "core-relationship-rules-v1"`로 실패.

- [ ] **Step 3: 최소 구현**

`domain/chapter_output_contracts.py` — `TurnAssessmentValidator.relationship_rule_set_version` 프로퍼티 바로 아래:

```python
    @property
    def relationship_rules(self) -> RelationshipRuleSet:
        """The immutable rule set this validator checks impacts against."""

        return self._relationship_rules
```

`application/chapter_generation.py` — `ChapterModelPipeline.assessment_rule_set_version` 프로퍼티 바로 아래:

```python
    @property
    def relationship_rules(self) -> RelationshipRuleSet:
        """The rule set this run's assessments are validated with — and, because the
        runtime is handed the same object, projected with. Single source: the pinned
        bundle's `relationshipRuleSetVersion` (see `PipelineFactory.make`)."""

        return self._assessment_validator.relationship_rules
```

(`RelationshipRuleSet`이 `chapter_generation.py`에 아직 import돼 있지 않으면
`from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet` 추가.)

`pipeline.py` — import 추가:

```python
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.chapter_output_contracts import TurnAssessmentValidator
```

`PipelineFactory.make`의 `return ChapterModelPipeline(` 직전에:

```python
        # 이 run의 validator와(런타임에 넘겨질) 엔진 규칙표는 pin한 번들의
        # relationshipRuleSetVersion 하나에서 나온다. 기본값(v1)에 맡기면 13코드 번들이
        # 8코드 validator와 조용히 짝지어진다.
        assessment_validator = TurnAssessmentValidator(
            RelationshipRuleSet.for_version(prompt_bundle.assessment.relationship_rule_set_version)
        )
```

그리고 `ChapterModelPipeline(...)` 호출에 `assessment_validator=assessment_validator,` 인자를 추가한다(`prompt_compiler=compiler,` 다음 줄).

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_assessor_rules_per_run.py tests/test_content_runtime_definitions.py tests/test_split_generation.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/chapter_output_contracts.py src/relationship_quest_chat/application/chapter_generation.py src/relationship_quest_chat/application/pipeline.py tests/test_assessor_rules_per_run.py
git commit -F - <<'EOF'
feat(pipeline): validate assessments with the bundle's pinned rule set

[왜]
PipelineFactory는 validator를 기본값(8코드)에 맡겨, 번들이 13코드 어휘를 pin해도
신규 코드가 전부 거절됐다.

[무엇을]
- make()가 bundle.assessment.relationshipRuleSetVersion으로 validator를 만든다
- ChapterModelPipeline.relationship_rules / TurnAssessmentValidator.relationship_rules 노출

[영향]
현행 번들은 rules-v1이라 동작 동일. 런타임 엔진 전달은 다음 태스크.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 4: 런타임 — `submit_assessment(relationship_rules=)`로 run별 엔진

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_runtime.py` (`__init__`, `submit_assessment`, `_project_contiguous`)
- Test: `tests/test_assessor_rules_per_run.py` (추가)

**Interfaces:**
- Produces: `ChapterRuntime.submit_assessment(snapshot, *, turn_no, assessment, relationship_rules: RelationshipRuleSet | None = None)`. `None`이면 생성자 엔진(기존 동작).

- [ ] **Step 1: 실패하는 테스트 추가**

`tests/test_assessor_rules_per_run.py` 끝에 추가:

```python
import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from tests.content_contracts import start_kwargs
from tests.test_poc_live_generation import simple_assessment


def _one_turn_snapshot(runtime: ChapterRuntime):
    snap = runtime.start("run-rules", **start_kwargs())
    return runtime.commit_dialogue(
        snap, user_message="오늘 반짝이던 얘기 너무 좋았어요", character_dialogue="고마워요."
    )


def test_submit_assessment_projects_a_v2_code_with_v2_rules() -> None:
    runtime = ChapterRuntime()  # 기본 엔진은 v1 그대로
    snap = _one_turn_snapshot(runtime)
    after = runtime.submit_assessment(
        snap,
        turn_no=1,
        assessment=simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION),
        relationship_rules=RelationshipRuleSet.v2(),
    )
    assert after.assessed_through_turn == 1
    assert after.state.attraction > snap.state.attraction
    assert after.evidence_ledger.rule_set_version == "core-relationship-rules-v2"


def test_submit_assessment_without_rules_keeps_the_v1_default() -> None:
    runtime = ChapterRuntime()
    snap = _one_turn_snapshot(runtime)
    with pytest.raises(RelationshipRuleViolation, match="unknown reason code"):
        runtime.submit_assessment(
            snap,
            turn_no=1,
            assessment=simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION),
        )


def test_submit_assessment_refuses_to_mix_rule_sets_on_one_ledger() -> None:
    """v1 장부가 이미 있는 run에 v2 규칙표를 넘기면 EvidenceLedger가 거절한다 —
    per-run 규칙표를 pin에서 고르지 않으면 이 오류가 진행 중 run에서 터진다."""

    runtime = ChapterRuntime()
    snap = _one_turn_snapshot(runtime)
    snap = runtime.submit_assessment(snap, turn_no=1, assessment=simple_assessment())
    assert snap.evidence_ledger.rule_set_version == "core-relationship-rules-v1"
    snap = runtime.commit_dialogue(snap, user_message="두 번째", character_dialogue="네.")
    with pytest.raises(ValueError, match="cannot mix relationship rule set versions"):
        runtime.submit_assessment(
            snap,
            turn_no=2,
            assessment=simple_assessment(),
            relationship_rules=RelationshipRuleSet.v2(),
        )
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_rules_per_run.py -q`
Expected: 새 테스트 3개 중 첫·셋째가 `TypeError: ... unexpected keyword argument 'relationship_rules'`로 FAIL, 둘째는 PASS.

- [ ] **Step 3: 최소 구현**

`application/chapter_runtime.py`:

```python
    def __init__(self, *, relationship_rules: RelationshipRuleSet | None = None) -> None:
        self._relationship_engine = RelationshipEngine(relationship_rules)
        # ... 나머지 그대로
```

`submit_assessment` 시그니처와 마지막 줄:

```python
    def submit_assessment(
        self,
        snapshot: ChapterSnapshot,
        *,
        turn_no: int,
        assessment: TurnAssessment,
        relationship_rules: RelationshipRuleSet | None = None,
    ) -> ChapterSnapshot:
        """...기존 docstring/본문 그대로...

        `relationship_rules`는 이 run이 pin한 규칙표다(파이프라인의
        `relationship_rules`). 주지 않으면 생성자 엔진(v1)을 쓴다 — 서빙 호출부는 항상
        넘기고, 기본값은 규칙표를 명시하지 않는 기존 테스트·평가 경로를 위한 것이다.
        """
        ...
        engine = (
            self._relationship_engine
            if relationship_rules is None
            else RelationshipEngine(relationship_rules)
        )
        return self._project_contiguous(
            replace(snapshot, assessment_submissions=submissions), engine=engine
        )
```

`_project_contiguous`:

```python
    def _project_contiguous(
        self,
        snapshot: ChapterSnapshot,
        *,
        engine: RelationshipEngine | None = None,
    ) -> ChapterSnapshot:
        relationship_engine = engine or self._relationship_engine
        ...
            transition = relationship_engine.apply(
                run_id=snapshot.run_id,
                ...
```

(`_project_contiguous`를 부르는 다른 곳이 있으면 인자 없이 그대로 두면 된다 — 기본값이 생성자 엔진이다.)

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_assessor_rules_per_run.py tests/test_split_chapter_runtime.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/application/chapter_runtime.py tests/test_assessor_rules_per_run.py
git commit -F - <<'EOF'
feat(runtime): project assessments with a per-run rule set

[왜]
ChapterRuntime은 프로세스당 엔진 하나라 v1 장부 run과 v2 번들 run이 한 워커에
섞이면 어느 한쪽이 EvidenceLedger의 규칙 버전 혼합 거절에 걸린다.

[무엇을]
- submit_assessment(..., relationship_rules=None) — 주어지면 그 규칙표 엔진으로 project
- _project_contiguous가 엔진을 인자로 받는다

[영향]
기본값 경로(None)는 기존과 byte-동일. 호출부 전달은 다음 태스크.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 5: 호출부 — 인라인 store와 assessment 워커가 파이프라인 규칙표를 넘긴다

**Files:**
- Modify: `src/relationship_quest_chat/application/turn_intake.py` (`submit_assessment` 호출 2곳: 인라인 평가, `_retry_pending_assessment` 계열 barrier 재시도)
- Modify: `src/relationship_quest_chat/assessment_worker/loop.py` (`_process`, `_assess`, `_record`)
- Modify: `tests/test_poc_live_generation.py` (`ScriptedPipeline`), `tests/test_chat_worker.py` (`TurnKeyedPipeline`) — 더블에 `relationship_rules` 속성
- Test: `tests/test_assessor_rules_per_run.py` (추가)

**Interfaces:**
- Consumes: `ChapterModelPipeline.relationship_rules` (Task 3), `submit_assessment(relationship_rules=)` (Task 4)
- Produces: 워커 `_assess(persisted, turn_no) -> tuple[TurnAssessment, RelationshipRuleSet]`, `_record(persisted, job, assessment, rules)`.

- [ ] **Step 1: 더블에 속성 추가 (테스트 준비)**

`tests/test_poc_live_generation.py`의 `ScriptedPipeline.__init__`에 키워드 인자와 속성 추가:

```python
    def __init__(
        self,
        *,
        dialogue_script: list[object] | None = None,
        assess_script: list[object] | None = None,
        final_script: list[object] | None = None,
        user_final_script: list[object] | None = None,
        relationship_rules: RelationshipRuleSet | None = None,
    ) -> None:
        # 실 파이프라인처럼 "이 run의 규칙표"를 노출한다. 기본은 v1 — 기존 스크립트가
        # 쓰는 8코드 그대로.
        self.relationship_rules = relationship_rules or RelationshipRuleSet.bootstrap()
        ...
```

(파일 상단 import에 `from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet` 추가.)

`tests/test_chat_worker.py`의 `TurnKeyedPipeline.__init__`에도 같은 방식으로 `relationship_rules: RelationshipRuleSet | None = None` 인자와 `self.relationship_rules = relationship_rules or RelationshipRuleSet.bootstrap()` 추가 (import 동일).

- [ ] **Step 2: 실패하는 테스트 추가**

`tests/test_assessor_rules_per_run.py` 끝에 추가:

```python
from relationship_quest_chat.adapters.http.service import ASSESSMENT_MODE_ENQUEUE, RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from tests.test_chat_worker import FakeClock, TurnKeyedPipeline
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
)

_USER = "오늘 반짝이던 얘기 너무 좋았어요"
_LINE = "고마워요, 그렇게 말해주시니 기분 좋네요."


def test_inline_store_projects_a_v2_code_when_the_pipeline_pins_v2_rules() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(_LINE)],
        assess_script=[
            StubAssessment(simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION))
        ],
        relationship_rules=RelationshipRuleSet.v2(),
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    dto = store.send_message(run["runId"], _USER)

    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["relationship"]["deltas"]["attraction"] > 0


def test_worker_projects_a_v2_code_when_the_pipeline_pins_v2_rules() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline(
        dialogue={_USER: _LINE},
        assessments={_USER: simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION)},
        relationship_rules=RelationshipRuleSet.v2(),
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=None,
        repository=repository,
        assessment_mode=ASSESSMENT_MODE_ENQUEUE,
        final_barrier_timeout_seconds=5.0,
    )
    run_id = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")["runId"]
    before = store.send_message(run_id, _USER)["relationship"]["axes"]["attraction"]

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=FileContentSource(DATA),
        config=WorkerConfig(),
    )
    assert worker.run_once() == 1

    dto = store.get(run_id)
    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["relationship"]["axes"]["attraction"] > before
    assert repository.load_run(run_id).snapshot.evidence_ledger.rule_set_version == (
        "core-relationship-rules-v2"
    )
```

- [ ] **Step 3: 실패 확인**

Run: `uv run pytest tests/test_assessor_rules_per_run.py -q`
Expected: 새 테스트 2개가 `RelationshipRuleViolation: unknown reason code: SINCERE_COMPLIMENT`로 FAIL (store 테스트는 `RuntimeUseCaseError`/`PocGenerationFailure`로 감싸져 나올 수 있다 — 어느 쪽이든 attraction 미반영으로 실패).

- [ ] **Step 4: 호출부 구현**

`turn_intake.py` — 두 호출 모두 `relationship_rules=rec.pipeline.relationship_rules` 추가:

```python
            snap = self._handle._runtime.submit_assessment(
                snap,
                turn_no=turn_no,
                assessment=assessment,
                relationship_rules=rec.pipeline.relationship_rules,
            )
```

```python
            snap = self._handle._runtime.submit_assessment(
                snap,
                turn_no=pending.turn_no,
                assessment=generated_assessment.assessment,
                relationship_rules=rec.pipeline.relationship_rules,
            )
```

`assessment_worker/loop.py`:

```python
    def _process(self, job: AssessmentJob) -> None:
        ...
        try:
            assessment, rules = self._assess(persisted, job.turn_no)
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            ...
        try:
            self._record(persisted, job, assessment, rules)
        ...

    def _record(
        self,
        persisted: PersistedRun,
        job: AssessmentJob,
        assessment: TurnAssessment,
        rules: RelationshipRuleSet,
    ) -> None:
        ...
            after = self._runtime.submit_assessment(
                snapshot,
                turn_no=job.turn_no,
                assessment=assessment,
                relationship_rules=rules,
            )
        ...

    def _assess(
        self, persisted: PersistedRun, turn_no: int
    ) -> tuple[TurnAssessment, RelationshipRuleSet]:
        ...
        pipeline = self._pipeline_for(persisted, prior_archives)
        generated = pipeline.assess_turn(
            persona=self._pipeline_factory.persona_for(self._persona_revision(persisted)),
            prompt_input=prompt_input,
        )
        # 이 run이 pin한 번들의 규칙표. validator가 방금 이 규칙표로 통과시킨 assessment를
        # 같은 규칙표로 project해야 장부 버전이 섞이지 않는다.
        return generated.assessment, pipeline.relationship_rules
```

(`RelationshipRuleSet` import: `from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet`. `_record`의 docstring은 그대로 둔다.)

- [ ] **Step 5: 통과 확인**

Run: `uv run pytest tests/test_assessor_rules_per_run.py tests/test_chat_worker.py tests/test_poc_live_generation.py tests/test_poc_store_persistence.py tests/test_async_turn_output_api.py tests/test_hexagonal_boundaries.py -q`
Expected: PASS

- [ ] **Step 6: 커밋**

```bash
git add src/relationship_quest_chat/application/turn_intake.py src/relationship_quest_chat/assessment_worker/loop.py tests/test_assessor_rules_per_run.py tests/test_poc_live_generation.py tests/test_chat_worker.py
git commit -F - <<'EOF'
feat(assessment): project with the run's pinned rule set at every call site

[왜]
validator는 번들 규칙표를 쓰게 됐지만 엔진은 여전히 프로세스 기본(v1)이라
13코드 assessment가 통과 직후 project에서 거절됐다.

[무엇을]
- turn_intake 인라인 평가·barrier 재시도가 rec.pipeline.relationship_rules를 넘긴다
- assessment_worker _assess가 (assessment, rules)를 돌려주고 _record가 전달
- 파이프라인 더블 2종에 relationship_rules 속성(기본 v1)

[영향]
현행 번들(rules-v1) 아래 동작 동일. 콘텐츠가 rules-v2로 넘어가면 새 run만 13코드.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 6: 콘텐츠 revision — 번들 6 · 챕터 정의 6 · quest 2 · pointer

**Files:**
- Create: `data/split_prompt_bundles/first-meeting-generic-r5-v4.json`, `first-date-musical-r5-v3.json`, `some-date-yajang-r5-v3.json`, `wang-first-meeting-night-store-r2.json`, `wang-first-date-photo-booth-r2.json`, `wang-some-date-pojang-r2.json`
- Create: `data/chapter_definitions/first-meeting-cafe-han-musical-v2.json`, `first-date-musical-v2.json`, `some-date-yajang-v2.json`, `wang-first-meeting-night-store-v2.json`, `wang-first-date-photo-booth-v2.json`, `wang-some-date-pojang-v2.json`
- Create: `data/quests/han-seoyun-quest-v3.json`, `data/quests/wang-dagyeong-quest-v4.json`
- Modify: `data/pointers/content-pointers-v1.json` (quest 2 항목의 `revision`)
- Test: `tests/test_published_assessor_vocabulary.py` (신규); 기존 테스트의 revision 이름 pin 갱신
- 임시 스크립트: scratchpad(`/private/tmp/claude-501/.../scratchpad/render_vocab13_content.py`) — 저장소에 남기지 않는다

**Interfaces:**
- Consumes: `RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY` (Task 2), `_r5_assessor_contract` (기존 렌더러), `load_chapter_assets`, `validate_tree(load_data_tree(...))`.

- [ ] **Step 1: 실패하는 콘텐츠 테스트 작성**

```python
# tests/test_published_assessor_vocabulary.py
"""발행 콘텐츠의 assessor 어휘 승격 상태.

pointer가 가리키는 두 캐릭터 팩의 챕터 6장은 전부 13코드 번들(assessorVocabulary v3,
relationship-rules-v2, r5-v2 prompt version)을 pin해야 하고, 한서윤 번들 본문은 컴파일러
v3 렌더와 byte-동일해야 한다(v2 번들이 v2 렌더와 동일했던 규약의 연장). 왕다경 번들은
`[TOPIC_EVIDENCE]`와 장면 예시만 다르므로 어휘 13코드 전부 포함으로 고정한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
)
from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

DATA = Path(__file__).resolve().parents[1] / "data"
SOURCE = FileContentSource(DATA)

PACKS = {
    "han-seoyun": ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"),
    "wang-dagyeong": (
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    ),
}
EXPECTED_BUNDLES = {
    "FIRST_MEETING_CAFE": "first-meeting-generic-r5-v4",
    "FIRST_DATE_MUSICAL": "first-date-musical-r5-v3",
    "SOME_DATE_YAJANG": "some-date-yajang-r5-v3",
    "WANG_FIRST_MEETING_NIGHT_STORE": "wang-first-meeting-night-store-r2",
    "WANG_FIRST_DATE_PHOTO_BOOTH": "wang-first-date-photo-booth-r2",
    "WANG_SOME_DATE_POJANG": "wang-some-date-pojang-r2",
}
V2_CODES = {rule.code for rule in RelationshipRuleSet.v2().reason_rules}


def _all_bindings():
    for character_id, chapter_ids in PACKS.items():
        quest = quest_for_character(SOURCE, character_id)
        for chapter_id in chapter_ids:
            yield character_id, chapter_id, resolve_quest_chapter(SOURCE, quest, chapter_id)


def test_pointer_quests_are_the_promoted_revisions() -> None:
    assert quest_for_character(SOURCE, "han-seoyun").revision == "han-seoyun-quest-v3"
    assert quest_for_character(SOURCE, "wang-dagyeong").revision == "wang-dagyeong-quest-v4"


@pytest.mark.parametrize("character_id,chapter_id,content", list(_all_bindings()))
def test_every_served_chapter_pins_a_thirteen_code_bundle(character_id, chapter_id, content):
    bundle = content.prompt_bundle
    assert bundle.revision == EXPECTED_BUNDLES[chapter_id]
    assert bundle.assessor_vocabulary == "v3"
    assert bundle.assessment.relationship_rule_set_version == (
        RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY["v3"]
    )
    assert bundle.assessment.prompt_version.endswith("-turn-assessor-r5-v2")
    assert bundle.assessment.response_schema_version == "turn-assessment-v1"
    missing = {code for code in V2_CODES if code not in bundle.assessment.contract}
    assert missing == set()


@pytest.mark.parametrize(
    "chapter_id,policy_id",
    [
        ("FIRST_MEETING_CAFE", "first-meeting-v1"),
        ("FIRST_DATE_MUSICAL", "first-date-v1"),
        ("SOME_DATE_YAJANG", "some-date-v1"),
    ],
)
def test_han_bundle_contract_is_the_compiler_v3_render(chapter_id, policy_id):
    quest = quest_for_character(SOURCE, "han-seoyun")
    content = resolve_quest_chapter(SOURCE, quest, chapter_id)
    rendered, _ = _r5_assessor_contract(policy_id, load_chapter_assets(chapter_id), vocabulary="v3")
    assert content.prompt_bundle.assessment.contract == rendered


def test_data_tree_still_validates() -> None:
    validate_tree(load_data_tree(DATA))
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_published_assessor_vocabulary.py -q`
Expected: FAIL — pointer가 아직 quest-v2/v3, 번들이 v2 어휘.

- [ ] **Step 3: 렌더 스크립트로 새 revision 생성**

scratchpad에 아래 스크립트를 쓰고 저장소 루트에서 `uv run python <scratchpad>/render_vocab13_content.py`로 실행한다. 스크립트는 (a) 한서윤 번들은 v3 렌더를 그대로, (b) 왕다경 번들은 현행 r1 본문에 "v2 렌더→v3 렌더" diff를 그대로 적용해(교체 대상 조각이 정확히 1회 등장해야 함) 만든다.

```python
# render_vocab13_content.py — 일회성. 결과 JSON만 저장소에 남긴다.
from __future__ import annotations

import difflib
import json
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

ROOT = Path.cwd()
BUNDLES = ROOT / "data" / "split_prompt_bundles"
DEFS = ROOT / "data" / "chapter_definitions"
QUESTS = ROOT / "data" / "quests"
POINTERS = ROOT / "data" / "pointers" / "content-pointers-v1.json"

PROMPT_VERSION = {
    "first-meeting-v1": "first-meeting-turn-assessor-r5-v2",
    "first-date-v1": "first-date-turn-assessor-r5-v2",
    "some-date-v1": "some-date-turn-assessor-r5-v2",
}
# (old bundle, new bundle, policy, chapter_id, old def, new def)
ROWS = [
    ("first-meeting-generic-r5-v3", "first-meeting-generic-r5-v4", "first-meeting-v1",
     "FIRST_MEETING_CAFE", "first-meeting-cafe-han-musical-v1", "first-meeting-cafe-han-musical-v2"),
    ("first-date-musical-r5-v2", "first-date-musical-r5-v3", "first-date-v1",
     "FIRST_DATE_MUSICAL", "first-date-musical-v1", "first-date-musical-v2"),
    ("some-date-yajang-r5-v2", "some-date-yajang-r5-v3", "some-date-v1",
     "SOME_DATE_YAJANG", "some-date-yajang-v1", "some-date-yajang-v2"),
    ("wang-first-meeting-night-store-r1", "wang-first-meeting-night-store-r2", "first-meeting-v1",
     "WANG_FIRST_MEETING_NIGHT_STORE", "wang-first-meeting-night-store-v1", "wang-first-meeting-night-store-v2"),
    ("wang-first-date-photo-booth-r1", "wang-first-date-photo-booth-r2", "first-date-v1",
     "WANG_FIRST_DATE_PHOTO_BOOTH", "wang-first-date-photo-booth-v1", "wang-first-date-photo-booth-v2"),
    ("wang-some-date-pojang-r1", "wang-some-date-pojang-r2", "some-date-v1",
     "WANG_SOME_DATE_POJANG", "wang-some-date-pojang-v1", "wang-some-date-pojang-v2"),
]
QUEST_ROWS = [("han-seoyun-quest-v2", "han-seoyun-quest-v3"), ("wang-dagyeong-quest-v3", "wang-dagyeong-quest-v4")]
DEF_RENAME = {old: new for _, _, _, _, old, new in ROWS}


def dump(path: Path, payload: object) -> None:
    assert not path.exists(), f"refusing to overwrite {path}"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def apply_render_diff(old_text: str, v2_render: str, v3_render: str) -> str:
    """v2 렌더→v3 렌더의 변경 조각을 old_text(왕다경 손질본)에 그대로 적용한다.

    replace/delete는 옛 조각을 그대로 찾고, insert는 직전 줄을 anchor로 붙인다.
    찾은 조각이 정확히 1회 등장하지 않으면 멈춘다(손질본이 예상 밖으로 다르다는 뜻).
    """
    a, b = v2_render.splitlines(keepends=True), v3_render.splitlines(keepends=True)
    out = old_text
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            assert i1 > 0, "insert at start of contract is unexpected"
            anchor = a[i1 - 1]
            before, after = anchor, anchor + "".join(b[j1:j2])
        else:  # replace / delete
            before, after = "".join(a[i1:i2]), "".join(b[j1:j2])
        assert out.count(before) == 1, (tag, before[:80])
        out = out.replace(before, after, 1)
    return out


for old_bundle, new_bundle, policy, chapter_id, _, _ in ROWS:
    payload = json.loads((BUNDLES / f"{old_bundle}.json").read_text(encoding="utf-8"))
    assets = load_chapter_assets(chapter_id)
    v2_text, _ = _r5_assessor_contract(policy, assets, vocabulary="v2")
    v3_text, _ = _r5_assessor_contract(policy, assets, vocabulary="v3")
    old_text = payload["assessment"]["contract"]
    new_text = v3_text if old_text == v2_text else apply_render_diff(old_text, v2_text, v3_text)
    assert new_text.startswith(f"[TURN_ASSESSOR: {PROMPT_VERSION[policy]}]"), new_bundle
    for code in ("SINCERE_COMPLIMENT", "FLIRTATIOUS_TENSION", "BOUNDARY_RESPECT",
                 "AWKWARD_OVERSTEP", "DISENGAGED_RESPONSE"):
        assert code in new_text, (new_bundle, code)
    payload["splitPromptBundleRevision"] = new_bundle
    payload["assessment"]["contract"] = new_text
    payload["assessment"]["promptVersion"] = PROMPT_VERSION[policy]
    payload["assessment"]["relationshipRuleSetVersion"] = "relationship-rules-v2"
    payload["compilerOptions"]["assessorVocabulary"] = "v3"
    dump(BUNDLES / f"{new_bundle}.json", payload)

for old_bundle, new_bundle, _, _, old_def, new_def in ROWS:
    payload = json.loads((DEFS / f"{old_def}.json").read_text(encoding="utf-8"))
    assert payload["splitPromptBundleRevision"] == old_bundle
    payload["chapterRevision"] = new_def
    payload["splitPromptBundleRevision"] = new_bundle
    dump(DEFS / f"{new_def}.json", payload)

for old_quest, new_quest in QUEST_ROWS:
    payload = json.loads((QUESTS / f"{old_quest}.json").read_text(encoding="utf-8"))
    payload["questRevision"] = new_quest
    for chapter in payload["chapters"]:
        chapter["chapterRevision"] = DEF_RENAME[chapter["chapterRevision"]]
    dump(QUESTS / f"{new_quest}.json", payload)

pointers = json.loads(POINTERS.read_text(encoding="utf-8"))
moved = {old: new for old, new in QUEST_ROWS}
for pointer in pointers["pointers"]:
    if pointer["kind"] == "quest":
        pointer["revision"] = moved[pointer["revision"]]
POINTERS.write_text(json.dumps(pointers, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
print("done")
```

실행 뒤 확인:

```bash
git status --short data/   # 신규 14 + pointer 1 (M) 외에 변경이 없어야 한다
git diff data/pointers/content-pointers-v1.json   # quest revision 2줄만
```

- [ ] **Step 4: 콘텐츠 테스트 통과 확인**

Run: `uv run pytest tests/test_published_assessor_vocabulary.py tests/test_split_prompt_bundle_pairing.py tests/test_content_loader.py tests/test_content_publish.py -q`
Expected: PASS

- [ ] **Step 5: 전체 스위트에서 revision 이름 pin 갱신**

Run: `uv run pytest -q -x --no-header -p no:cacheprovider 2>&1 | tail -30` 를 반복하며 실패를 처리한다. 허용되는 수정은 **두 종류뿐**이다:

1. 현행 revision 이름을 단언하는 테스트 → 새 이름으로 (`han-seoyun-quest-v2`→`-v3`, `wang-dagyeong-quest-v3`→`-v4`, `first-meeting-generic-r5-v3`→`-v4`, `first-date-musical-r5-v2`→`-v3`, `some-date-yajang-r5-v2`→`-v3`, `wang-*-r1`→`-r2`, 챕터 정의 `-v1`→`-v2`). 예상 파일: `tests/test_quest_assets.py`, `tests/test_content_loader.py`, `tests/test_content_publish.py`, `tests/test_poc_quest_wiring.py`, `tests/test_wang_pack_assets.py`, `tests/test_wang_pack_runtime.py`, `tests/test_run_content_pins_v2.py`, `tests/test_chat_worker.py`, `tests/test_chat_generation_worker.py`, `tests/test_split_run_repository_contract.py`, `tests/test_content_registry_contract.py`, `tests/test_poc_carryover_lineage.py`, `tests/test_file_content_source.py`, `tests/test_legacy_path_retired.py`, `tests/content_fixtures.py`(복사 목록에 `first-date-musical-v1`/`-r5-v2`가 있으면 그대로 두어도 된다 — 옛 파일은 남아 있다).
2. pointer-현행 번들로 컴파일한 assessor 프롬프트의 **어휘/버전 기대값**을 단언하는 테스트 → `r5-v1`→`r5-v2`, 8코드 enum→13코드 enum, `assessorVocabulary` `v2`→`v3`. 옛 revision을 **이름으로 명시 로드**하는 테스트(Langfuse mirror byte-일치 등)는 손대지 않는다 — 옛 파일이 그대로 있으므로 통과해야 한다.

위 두 종류가 아닌 실패(예: 정산 outcome 변화, guard 오탐, serde 불일치)가 나오면 **멈추고** 원인을 조사한다 — 콘텐츠 승격이 그런 실패를 만들면 안 된다.

- [ ] **Step 6: 전체 초록 + ruff**

Run: `uv run pytest -q` → 전부 PASS (skip은 `pg` 마커만). `uv run ruff check .` → clean.

- [ ] **Step 7: 커밋 (콘텐츠 + 테스트 pin 갱신을 한 커밋으로)**

```bash
git add data/split_prompt_bundles data/chapter_definitions data/quests data/pointers/content-pointers-v1.json tests/
git commit -F - <<'EOF'
feat(content): promote assessor reason vocabulary to 13 codes

[왜]
서빙 번들 6개가 8코드 본문(rules-v1)을 pin하고 있었다. 13코드 어휘(rules-v2)는
A/B 후보로만 있었고, 사용자 결정(2026-08-16)으로 서빙 기본값으로 올린다.
발행본은 제자리 수정 금지라 새 revision을 발행한다.

[무엇을]
- 번들 6 신규 revision: assessorVocabulary v3, relationship-rules-v2,
  *-turn-assessor-r5-v2, 본문은 컴파일러 v3 렌더(왕다경은 기존 TOPIC_EVIDENCE·장면
  예시만 유지)
- 챕터 정의 6 · quest 2 신규 revision, pointer 이동
- 발행 어휘 상태 테스트 추가, 현행 revision 이름 pin 갱신

[영향]
publish 후 카탈로그와 이후 새 run만 13코드. 진행 중 run은 v1 pin 유지.
정산 문턱·writer/final·Golden pin 불변.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 7: 검증 게이트 (최소선) — 로컬 pg publish/verify, `-m pg`, `/ready`, dry-run

**Files:** 없음(검증만). 실패 시 이전 태스크로 돌아간다.

- [ ] **Step 1: 로컬 Postgres 기동·마이그레이션·발행**

```bash
docker compose -f compose.yaml -f compose.local.yaml up -d postgres
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc
uv run alembic upgrade head
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify
```

Expected: publish가 신규 revision 14개 + pointer 2 이동을 보고하고 중단 없음, `verify`가 `driftCount: 0`.

- [ ] **Step 2: pg 계약 테스트 → 반드시 재발행**

```bash
uv run pytest -q -m pg
uv run relationship-quest-content publish --data-dir data   # pg_content_clean이 콘텐츠를 비운다
uv run relationship-quest-content verify
```

Expected: pg 스위트 PASS, 재발행 후 `driftCount: 0`.

- [ ] **Step 3: API `/ready`와 카탈로그**

```bash
export RQC_ASSESSMENT_MODE=inline RQC_AUTH_MODE=local
uv run relationship-quest-chat-api &   # 다른 셸이면 & 없이
curl -s localhost:8010/ready
curl -s -H "X-User-Id: dev" localhost:8010/v1/characters/han-seoyun | head -c 400
curl -s -H "X-User-Id: dev" localhost:8010/v1/characters/wang-dagyeong | head -c 400
```

Expected: `/ready` 200, 두 카탈로그가 챕터 3장씩. (로컬 auth 모드가 내부 토큰을 요구하면 `X-RQC-Internal-Token`을 환경값으로 붙인다.) 끝나면 API 프로세스를 종료한다.

- [ ] **Step 4: dry-run 컴파일 확인 (provider 호출 없음)**

```bash
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1
uv run relationship-quest-eval run-split-chapter-live \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1 \
  --scenario-id split_arranged_early_proposal_hold_07
```

Expected: 둘 다 dry-run으로 종료(`--execute` 없음), 오류 없음. 두 번째 출력의 assessor prompt version이 pointer-현행 번들을 따르는지(`r5-v2`) 또는 Golden pin(v1 계열)을 따르는지는 **기록만** 한다 — 어느 쪽이든 이 태스크의 실패 조건이 아니다(Golden re-pin은 범위 밖).

- [ ] **Step 5: 결과를 메모**

Task 8 작업일지에 넣을 수치를 적어 둔다: pytest 총계(passed/skipped), publish 보고(신규 revision 수), verify driftCount, `/ready` 상태, dry-run 결과.

---

### Task 8: 문서 — CLAUDE.md, README, 작업일지, 보고서 각주

**Files:**
- Modify: `CLAUDE.md` (§1 항목 16 근처 현행 어휘 언급, §4.2, §5 파일 목록, §9 함정)
- Modify: `README.md` (콘텐츠 절의 예시 revision 이름)
- Create: `docs/evaluations/assessor-vocab-13-promotion-20260816.md`
- Modify: `outputs/chat-svc-report-section-short-20260816.md` (어휘 각주)

- [ ] **Step 1: CLAUDE.md**

`## 4.2 Async assessment` 항목에 다음을 추가/치환:

```markdown
- 서빙 어휘(2026-08-16 승격): 발행 번들 6개가 `assessorVocabulary: v3` +
  `relationshipRuleSetVersion: relationship-rules-v2`(13코드, `RelationshipRuleSet.v2()`) +
  `*-turn-assessor-r5-v2`를 pin한다. run이 pin한 번들의 규칙표로 validator와 엔진을
  고르므로(`RelationshipRuleSet.for_version`, `ChapterModelPipeline.relationship_rules`,
  `submit_assessment(relationship_rules=)`), 승격 이전 run은 8코드(rules-v1) 그대로다.
```

`## 5. 구현된 핵심 파일`의 `data/split_prompt_bundles/` 항목 옆에 현행 6개 revision 이름을 적는다:
`first-meeting-generic-r5-v4`, `first-date-musical-r5-v3`, `some-date-yajang-r5-v3`,
`wang-first-meeting-night-store-r2`, `wang-first-date-photo-booth-r2`, `wang-some-date-pojang-r2`
(quest `han-seoyun-quest-v3`, `wang-dagyeong-quest-v4`).

`## 9. 알려진 제한과 함정` 끝에 항목 추가:

```markdown
20. **번들 `assessorVocabulary`와 규칙표 번호는 어긋난다.** `"v2"` = `relationship-rules-v1`
    (8코드), `"v3"` = `relationship-rules-v2`(13코드). 파서가 짝을 강제한다
    (`RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY`). 규칙표를 고르는 유일한 입력은 pin
    문자열이며, 진행 중 run의 장부는 규칙 버전 혼합을 거절하므로 프로세스 전역 기본값을
    바꾸는 방식으로 어휘를 올리지 않는다.
```

§6 검증 상태의 pytest 수치는 Task 7에서 얻은 값으로 갱신한다.

- [ ] **Step 2: README.md**

`### 챕터 넣기` 마지막 문단의 예시를 현행에 맞춘다:

```markdown
한서윤 게이트 숫자(15턴, meaningful 4 등)를 바꾸려면
`data/chapter_definitions/first-meeting-cafe-han-musical-v2.json`을 고치지 말고
`…-v3`를 만든 뒤 `han-seoyun-quest-v4`가 그걸 pin하게 한다.
```

`## 콘텐츠` 표의 pointer 예시(`han-seoyun → han-seoyun-quest-v2`)를 `han-seoyun-quest-v3`로.

- [ ] **Step 3: 작업일지 작성**

`docs/evaluations/assessor-vocab-13-promotion-20260816.md`:

```markdown
# Assessor 사유 어휘 13종 승격 — 작업일지 (2026-08-16)

- 스펙: `docs/superpowers/specs/2026-08-16-assessor-vocab-13-promotion-design.md`
- 계획: `docs/superpowers/plans/2026-08-16-assessor-vocab-13-promotion.md`
- 시작 HEAD: `525d6dc`(hex 정렬 완료, 1748 passed / 158 skipped) / 종료 HEAD: `<Task 8 커밋 직전 해시>`

## 1. 결정과 근거
사용자 결정으로 서빙 기본값을 8코드(rules-v1)에서 13코드(rules-v2)로 올렸다.
08-10 설계 §5 승격 기준: ①회귀 게이트 충족(라운드 2 후보 35/38, 어휘 귀속 이탈 0),
②사람 리뷰 캘리브레이션 **미수행**, ③유효성 v2 동급 **미충족**(라운드 2 repair 61 = 2.7배,
유효성 중단 3판). ②③은 후속 live 반복에서 계측한다.

## 2. 바뀐 것
- 코드: `RelationshipRuleSet.for_version`, 번들 파서 짝 검증, `PipelineFactory.make`
  validator 주입, `ChapterModelPipeline.relationship_rules`, `submit_assessment(relationship_rules=)`,
  turn_intake·assessment_worker 전달.
- 콘텐츠: 번들 6 / 챕터 정의 6 / quest 2 신규 revision, pointer 이동. (이름 표는 스펙 §3.1)
- 불변: 정산 문턱, writer/final 프롬프트, 모델 설정, Golden pin, Langfuse mirror.

## 3. 검증 (Task 7 수치)
| 검사 | 결과 |
|---|---|
| `uv run pytest -q` | <passed>/<skipped> |
| `ruff` | clean |
| publish / verify | 신규 revision 14 + pointer 2, drift 0 |
| `-m pg` → 재발행 | PASS, drift 0 |
| `/ready`, 카탈로그 2 | 200 |
| dry-run | 정상 |

## 4. 진행 중 run
pin이 rules-v1인 run은 8코드 validator·엔진으로 끝까지 간다. 새 run만 13코드.

## 5. 후속
1. live smoke(ch1 hold_07·pass_01, ch2·ch3 각 1건)로 유효성 중단률·repair율 계측.
2. Golden loader pin(v5.3.1/v0.2.0)과 Langfuse `split-runtime-*` label의 13코드 재발급 여부 결정.
3. 평가 CLI `--assessor-vocabulary` 기본값을 서빙과 맞출지 결정.
4. `distinctPositiveReasons` 공급 7→10 증가에 따른 문턱 재검토(로드맵 4단계 입력).
```

- [ ] **Step 4: 보고서 각주**

`outputs/chat-svc-report-section-short-20260816.md`의 어휘 문장을 현행으로 바꾼다: "사유 코드는 13종 고정(긍정 10 / 부정 3: `PRESSURE_OR_HOSTILITY`, `AWKWARD_OVERSTEP`, `DISENGAGED_RESPONSE`)" — 그리고 "확장 어휘 … A/B 후보" 각주를 "2026-08-16 승격 이전 run은 8종" 한 줄로 교체.

- [ ] **Step 5: 커밋**

```bash
git add CLAUDE.md README.md docs/evaluations/assessor-vocab-13-promotion-20260816.md
git commit -F - <<'EOF'
docs(assessor): record 13-code vocabulary promotion

[왜]
서빙 어휘가 바뀐 이유·미충족 게이트·검증 수치·후속이 diff에는 없다.

[무엇을]
- CLAUDE.md §4.2/§5/§9 현행 어휘·pin 규칙·함정
- README 챕터 넣기 예시 revision 갱신
- 작업일지 신규

[영향]
문서만.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

(`outputs/`는 untracked 산출물이므로 커밋하지 않는다.)

---

## Self-Review

- 스펙 §3.1 콘텐츠 → Task 6. §3.2 1~5 → Task 1·2·3·4·5. §3.3 진행 중 run → Task 4·5 테스트(혼합 거절 회귀, per-run 전달). §3.4 테스트 목록 → Task 1~6 각각. §3.5 검증 순서 → Task 7. §3.6 문서 → Task 8. §4 병행 순서 → Global Constraints. §5 범위 밖 → 어느 태스크도 건드리지 않음.
- 이름 일관성: `RelationshipRuleSet.for_version` / `RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY` / `ChapterModelPipeline.relationship_rules` / `TurnAssessmentValidator.relationship_rules` / `submit_assessment(..., relationship_rules=)` / 워커 `_assess -> (assessment, rules)`, `_record(persisted, job, assessment, rules)` — Task 3·4·5·6 전부 같은 철자.
- 플레이스홀더: 작업일지의 `<passed>/<skipped>`·`<해시>`는 Task 7 실측값을 넣는 자리이며 Task 8 Step 3에서 채운다(Task 7 Step 5가 값을 만든다).
