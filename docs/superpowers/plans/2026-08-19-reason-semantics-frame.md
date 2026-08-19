# Reason 설명을 prompt_frame으로 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 공유 assessor reason 설명을 `prompt_frame`으로 모으고, 번들 compact 목록 줄을 제거해 복사를 끊는다. 제품 동작은 같다.

**Architecture:** 표(축·크기)는 코드 `RelationshipRuleSet`이 정본이고 `REASON_AXIS_MATRIX`가 렌더한다. LLM 설명은 새 프레임 필드 `assessment.reasonSemantics`다. 챕터 로컬 문장은 번들 `assessment.contract`에 남긴다. 옛 프레임 revision은 필드 없이 파싱되고 컴파일은 빈 문자열을 건너뛴다. 서빙 쓰기는 계속 `publish`만.

**Tech Stack:** Python 3.12, pytest, `relationship-quest-content bump/publish`, served-wire 스냅샷

**Spec:** `docs/superpowers/specs/2026-08-19-content-document-vs-relational-design.md` §5·§8 D7–D8·§9·§11

## Global Constraints

- 이미 발행된 `(kind, revision)` 본문을 제자리 수정하지 않는다. 새 revision만.
- `split-frame-r5-v1` JSON 바이트를 바꾸지 않는다. 새 파일 `split-frame-r5-v2`를 추가한다.
- `relationship_rule_set` kind를 만들지 않는다. reason 코드 목록은 코드에 남긴다.
- 본문 3NF, 서빙 `UPDATE`, admin API, 챕터 중 단계 핫스왑을 하지 않는다.
- 역사 번들(pointer가 가리키지 않는 r5-v2/v3, wang r1/r2 등)은 그대로 둔다.
- 한 이름 = 한 wire. assessor `promptVersion`과 계약 헤더 `[TURN_ASSESSOR: ...]`를 함께 올린다.
- digest는 원본 바이트 sha256. JSON을 재직렬화해 해시를 다시 계산하지 않는다.

## File map

- Modify: `src/relationship_quest_chat/domain/prompting/frame.py` — `AssessmentFrame.reason_semantics`, 파서가 필드 부재를 허용
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` — 평가 시스템 메시지에 설명 삽입
- Modify: `src/relationship_quest_chat/content_cli/loader.py` — 계약 부분문자열 포함 검사 삭제
- Modify: `tests/test_prompt_frame.py`, `tests/test_assessor_v3_prompt.py`, `tests/test_content_loader.py`, `tests/test_served_bundle_invariants.py`
- Create: `data/prompt_frames/split-frame-r5-v2.json`
- Create: pointer-현행 6번들의 다음 revision (계약에서 공유 10불릿 + compact 줄 제거, `frameRevision: split-frame-r5-v2`)
- Modify: bump가 재발급하는 chapter_definition / quest / pointer
- Modify: `docs/content/prompt-authoring-guide.md`, `CLAUDE.md` 해당 절
- Regenerate: `tests/fixtures/prompt_hashes/served-wire.json`

---

### Task 1: 프레임 파서가 reasonSemantics를 읽는다

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/frame.py`
- Test: `tests/test_prompt_frame.py`

**Interfaces:**
- Consumes: 현행 `parse_prompt_frame`, `AssessmentFrame(archive_boundary, reason_axis_matrix_intro, current_turn_tail)`
- Produces: `AssessmentFrame.reason_semantics: str` — 필드 없으면 `""`. JSON 키 `reasonSemantics`. 있으면 비어 있지 않은 문자열(`_text` 규칙).

- [ ] **Step 1: Write the failing tests**

`tests/test_prompt_frame.py`에 추가한다. 기존 `test_parses_the_authored_v1_frame`는 깨지면 안 되므로, 먼저 그 테스트에 `assert frame.assessment.reason_semantics == ""`를 넣고 실패하는 것을 확인한다.

```python
def test_parses_the_authored_v1_frame() -> None:
    frame = parse_prompt_frame(REVISION, _payload(), "digest")
    assert frame.assessment.reason_semantics == ""


def test_parses_reason_semantics_when_present() -> None:
    payload = _payload()
    payload["assessment"]["reasonSemantics"] = "- FLIRTATIOUS_TENSION은 테스트다.\n"
    frame = parse_prompt_frame(REVISION, payload, "digest")
    assert "FLIRTATIOUS_TENSION" in frame.assessment.reason_semantics


def test_rejects_empty_reason_semantics() -> None:
    payload = _payload()
    payload["assessment"]["reasonSemantics"] = "   "
    with pytest.raises(PromptFrameError, match="reasonSemantics"):
        parse_prompt_frame(REVISION, payload, "digest")
```

기존 `test_rejects_extra_and_missing_fields`는 writer extra / root missing을 본다. assessment에 모르는 키를 넣으면 여전히 거절해야 한다. 한 테스트를 추가한다.

```python
def test_rejects_unknown_assessment_field() -> None:
    payload = _payload()
    payload["assessment"]["extra"] = "x"
    with pytest.raises(PromptFrameError, match="assessment fields differ"):
        parse_prompt_frame(REVISION, payload, "digest")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_prompt_frame.py::test_parses_the_authored_v1_frame tests/test_prompt_frame.py::test_parses_reason_semantics_when_present tests/test_prompt_frame.py::test_rejects_empty_reason_semantics tests/test_prompt_frame.py::test_rejects_unknown_assessment_field -v`

Expected: FAIL — `AssessmentFrame` has no `reason_semantics` / unexpected keyword / extra field still using exact 3 keys so `reasonSemantics` is unknown.

- [ ] **Step 3: Write minimal implementation**

`AssessmentFrame`에 `reason_semantics: str`을 추가한다.

`parse_prompt_frame`의 assessment 블록에서 `_exact(assessment, _ASSESSMENT_FIELDS, "assessment")`를 다음으로 바꾼다.

```python
_ASSESSMENT_OPTIONAL = frozenset({"reasonSemantics"})

def _exact_with_optional(
    payload: dict[str, Any], required: frozenset[str], optional: frozenset[str], path: str
) -> None:
    actual = frozenset(payload)
    missing = required - actual
    unknown = actual - required - optional
    if missing or unknown:
        raise PromptFrameError(
            f"{path} fields differ; missing={sorted(missing)}, unknown={sorted(unknown)}"
        )
```

assessment는 `_exact_with_optional(assessment, _ASSESSMENT_FIELDS, _ASSESSMENT_OPTIONAL, "assessment")`.

`reason_semantics` 값: `assessment`에 `reasonSemantics`가 있으면 `field(assessment, "reasonSemantics", "assessment.reasonSemantics")`, 없으면 `""`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_prompt_frame.py -v`

Expected: PASS (기존 extra-field 테스트 포함)

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/prompting/frame.py tests/test_prompt_frame.py
git commit -m "feat(prompt): allow optional reasonSemantics on prompt_frame assessment"
```

---

### Task 2: 컴파일러가 설명을 평가 시스템 메시지에 넣는다

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` (`_compile_modular_assessment` 시스템 메시지, 대략 591행)
- Test: `tests/test_assessor_v3_prompt.py`

**Interfaces:**
- Consumes: `PromptFrame.assessment.reason_semantics`
- Produces: 평가 SYSTEM 메시지 = `contract + (\n\n + reason_semantics if 비지 않음) + \n\n + archive_boundary`. 빈 설명이면 현행 `contract + "\n\n" + archive_boundary`와 바이트가 같다.

- [ ] **Step 1: Write the failing test**

pointer-현행 한서윤 첫 만남을 컴파일하면 지금은 설명이 번들 계약 안에 있다. Task 2에서는 프레임에만 있는 경우를 픽스처로 검증한다. 기존 컴파일 헬퍼 `split_compiler` / `chapter_content`를 쓰되, 프레임을 복사해 `reason_semantics`를 채운 뒤 컴파일러에 넘긴다.

`tests/test_assessor_v3_prompt.py`에:

```python
def test_assessment_system_message_inserts_frame_reason_semantics() -> None:
    from dataclasses import replace
    from tests.content_contracts import chapter_content, split_compiler
    from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput

    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    marker = "- UNITTEST_REASON_SEMANTICS_ONLY"
    frame = replace(
        content.prompt_frame,
        assessment=replace(content.prompt_frame.assessment, reason_semantics=marker),
    )
    compiler = split_compiler(prompt_bundle=content.prompt_bundle, prompt_frame=frame)
    compiled = compiler.compile_assessment(
        persona=content.persona,
        relationship_profile=content.relationship_profile,
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key=content.contract.scene_key,
            character_dialogue="테스트 대사입니다.",
            current_user_message="테스트 발화입니다.",
            history=(),
            meeting_context="소개팅",
        ),
        contract=content.contract,
        assets=content.assets,
        model_config_version="test-model",
    )
    system_blobs = [m.content for m in compiled.messages if m.role.value == "system"]
    joined = "\n".join(system_blobs)
    assert marker in joined
    assert content.prompt_frame.assessment.archive_boundary in joined
```

`split_compiler`와 `AssessmentPromptInput` 생성자 인자가 다르면 `tests/content_contracts.py`와 `tests/test_assessor_v3_prompt.py` 기존 테스트를 보고 맞춘다. 시그니처를 추측으로 바꾸지 말고 현행 호출을 복사한다.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_assessor_v3_prompt.py::test_assessment_system_message_inserts_frame_reason_semantics -v`

Expected: FAIL — marker not in compiled system messages.

- [ ] **Step 3: Write minimal implementation**

`_compile_modular_assessment`에서

```python
assessor_contract_text + "\n\n" + self._frame.assessment.archive_boundary
```

를 다음으로 교체한다.

```python
def _assessment_system_contract(frame, contract_text: str) -> str:
    parts = [contract_text]
    semantics = frame.assessment.reason_semantics
    if semantics.strip():
        parts.append(semantics)
    parts.append(frame.assessment.archive_boundary)
    return "\n\n".join(parts)
```

헬퍼를 모듈 레벨에 두거나 메서드로 둔다. 빈 설명 경로는 현행과 동일한 문자열이어야 한다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_assessor_v3_prompt.py tests/test_served_wire_snapshot.py -v`

Expected: 새 테스트 PASS. 스냅샷은 아직 콘텐츠를 안 바꿨으므로 PASS (빈 설명 → wire 불변).

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/prompting/split.py tests/test_assessor_v3_prompt.py
git commit -m "feat(prompt): insert prompt_frame reasonSemantics into assessor compile"
```

---

### Task 3: 포함 검사를 계약 부분문자열에서 컴파일 행렬로 옮긴다

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/loader.py` (대략 389–395행)
- Modify: `tests/test_content_loader.py::test_rejects_a_bundle_whose_contract_omits_a_pinned_reason_code`
- Modify: `tests/test_served_bundle_invariants.py`

**Interfaces:**
- Consumes: `RelationshipRuleSet.for_version`, `reason_axis_matrix`
- Produces: `validate_tree`는 계약에 코드 문자열이 없어도 통과한다. pointer-현행 컴파일 USER 메시지의 행렬에 규칙표 코드가 전부 있다.

- [ ] **Step 1: Write the failing tests**

`test_served_bundle_invariants.py`의

```python
assert {code for code in codes if code not in bundle.assessment.contract} == set()
```

를 컴파일 행렬 검사로 바꾼다.

```python
from relationship_quest_chat.domain.prompting.split import reason_axis_matrix

rules = RelationshipRuleSet.for_version(bundle.assessment.relationship_rule_set_version)
matrix = reason_axis_matrix(rules, intro=content.prompt_frame.assessment.reason_axis_matrix_intro)
missing = {rule.code for rule in rules.reason_rules if rule.code not in matrix}
assert missing == set()
```

`test_content_loader.py`의 omit 테스트는 **더 이상 거절하지 않아야** 한다. 이름을 `test_allows_a_bundle_contract_that_omits_a_reason_code_name`으로 바꾸고 `validate_tree`가 예외 없이 끝나게 한다. (픽스처 계약에서 `SHARED_INTEREST`만 지워도, 모델 설정 교차검증 등 다른 검사가 통과하는 한 tree는 valid.)

거절을 유지하면 Task 4에서 계약을 비운 뒤 publish가 막힌다.

- [ ] **Step 2: Run tests to verify the new invariant still passes and the old omit test would fail if unchanged**

Run: `uv run pytest tests/test_served_bundle_invariants.py tests/test_content_loader.py::test_rejects_a_bundle_whose_contract_omits_a_pinned_reason_code -v`

omit 테스트를 새 이름으로 바꾼 뒤 아직 loader를 안 고치면 새 allow 테스트가 FAIL (예외가 난다).

- [ ] **Step 3: Remove the loader substring check**

`loader.py`에서 다음 블록을 삭제한다.

```python
rules = RelationshipRuleSet.for_version(bundle.assessment.relationship_rule_set_version)
missing_codes = [
    rule.code for rule in rules.reason_rules if rule.code not in bundle.assessment.contract
]
if missing_codes:
    raise ContentLoadError(...)
```

쓰이지 않게 된 import가 있으면 정리한다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_content_loader.py tests/test_served_bundle_invariants.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/content_cli/loader.py tests/test_content_loader.py tests/test_served_bundle_invariants.py
git commit -m "fix(content): stop requiring reason codes to appear in bundle contract text"
```

---

### Task 4: 서빙 프레임 v2와 6번들을 재발급한다

**Files:**
- Create: `data/prompt_frames/split-frame-r5-v2.json`
- Create: 아래 6개 새 번들 revision
- Modify via bump: 해당 chapter_definition, quest, `data/pointers/content-pointers-v1.json`

**Interfaces:**
- Consumes: Task 1 파서, Task 2 컴파일러, Task 3 loader
- Produces: pointer-현행 6챕터가 `frameRevision=split-frame-r5-v2`이고, 계약에 compact 줄과 공유 10불릿이 없으며, 그 10불릿은 프레임 `reasonSemantics`에 있다.

현행 pointer 번들:

| chapterId | 현재 번들 | 새 번들 |
|---|---|---|
| FIRST_MEETING_CAFE | first-meeting-generic-r5-v5 | first-meeting-generic-r5-v6 |
| FIRST_DATE_MUSICAL | first-date-musical-r5-v4 | first-date-musical-r5-v5 |
| SOME_DATE_YAJANG | some-date-yajang-r5-v4 | some-date-yajang-r5-v5 |
| WANG_FIRST_MEETING_NIGHT_STORE | wang-first-meeting-night-store-r3 | wang-first-meeting-night-store-r4 |
| WANG_FIRST_DATE_PHOTO_BOOTH | wang-first-date-photo-booth-r3 | wang-first-date-photo-booth-r4 |
| WANG_SOME_DATE_POJANG | wang-some-date-pojang-r3 | wang-some-date-pojang-r4 |

Assessor promptVersion은 본문이 바뀌므로 한 단계 올린다. 예: `first-meeting-turn-assessor-r5-v2` → `first-meeting-turn-assessor-r5-v3`. 계약 첫 줄 `[TURN_ASSESSOR: ...]`도 같은 문자열.

- [ ] **Step 1: Author split-frame-r5-v2**

`split-frame-r5-v1.json`을 복사해 `promptFrameRevision`만 `split-frame-r5-v2`로 바꾸고, `assessment.reasonSemantics`에 아래 텍스트를 넣는다. v3 12개 번들과 바이트가 같던 공유 10불릿이다. compact 줄은 넣지 않는다.

```
- impact는 현재 사용자 발화가 캐릭터 관계에 준 영향만 평가한다. 캐릭터가 잘 답한 것을 사용자 공으로 평가하지 않는다. evidence는 현재 userMessage의 정확한 부분문자열이다.
- FLIRTATIOUS_TENSION은 되받아진 기류만 인정한다: 현재 사용자 발화의 기류를 같은 턴 characterDialogue가 되받았거나, 직전 턴 캐릭터가 만든 기류를 현재 사용자 발화가 되받은 경우다. 캐릭터가 어색해하거나 화제를 돌린 일방 기류는 무변화이며, 과했다면 AWKWARD_OVERSTEP 후보다. evidence는 항상 현재 userMessage의 부분문자열이다.
- SINCERE_COMPLIMENT는 상대의 구체적 특질·행동·말을 짚은 근거 있는 칭찬만이다. 근거 없는 외모·분위기 칭찬은 GENERIC_COMPLIMENT다.
- BOUNDARY_RESPECT는 캐릭터의 경계·속도 신호를 알아채고 존중하거나 스스로 물러서는 발화다.
- AWKWARD_OVERSTEP은 적대가 아닌 눈치 없는 과속·상황에 안 맞는 무리수다. 적대·압박·불쾌 유발은 PRESSURE_OR_HOSTILITY다.
- DISENGAGED_RESPONSE는 상대의 화제·질문·공개를 성의 없이 받거나 회피·차단하는 발화다. 짧은 수긍 한 번은 여전히 무변화다.
- 겹침 축 선택: 고민·약점·감정을 다루는 문맥의 EMPATHETIC_RESPONSE·RESPECTFUL_CURIOSITY는 TRUST 축을 우선 선택한다. 가벼운 농담·취향·놀이 문맥은 COMFORT나 ATTRACTION을 선택한다.
- 일상 정보·짧은 수긍·근거 없는 호의는 무변화가 기본이다. 독립된 효과가 명확하지 않으면 가장 지배적인 impact 하나만 쓴다.
- flag 후보는 SHARED_INTEREST_DISCOVERED, NEXT_DATE_PROPOSAL_SUPPORTED만 허용한다. blocker 후보는 BOUNDARY_VIOLATION, HOSTILITY_UNRESOLVED만 허용한다.
- 앞선 갈등 뒤 구체적인 책임 인정과 사과는 제한적 회복이다. 현재 발화가 수습이라면 해소된 모욕 blocker를 다시 만들지 않는다.
```

JSON 문자열 안의 줄바꿈은 현행 프레임 필드와 같이 `\n`이다. 파일 끝 개행은 기존 프레임과 맞춘다.

Run: `uv run pytest tests/test_prompt_frame.py -v` — v1 파일은 그대로 파싱. v2는 아직 테스트가 revision 상수를 v1만 보므로 별도 테스트 한 줄을 추가해도 된다.

```python
def test_parses_the_authored_v2_frame() -> None:
    payload = json.loads((DATA / "split-frame-r5-v2.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame("split-frame-r5-v2", payload, "digest")
    assert frame.assessment.reason_semantics.startswith("- impact는")
    assert "이유와 최대 크기" not in frame.assessment.reason_semantics
```

- [ ] **Step 2: Author six stripped bundles**

각 현재 번들을 복사해 새 파일명을 만든다. 변경점만:

1. `splitPromptBundleRevision` = 새 이름
2. `frameRevision` = `split-frame-r5-v2`
3. `assessment.promptVersion` = 다음 r5-vN
4. `assessment.contract`에서 (a) `- 이유와 최대 크기: ...` 줄 전체 삭제 (b) Step 1의 10불릿과 바이트가 같은 줄을 삭제 (c) 첫 줄 `[TURN_ASSESSOR: <새 promptVersion>]`
5. 챕터 로컬 줄(장면 운영, 술 강권, topic 사건)은 남긴다

한 스크립트로 검증한다. 계획 실행 시 저장하지 않고 먼저 dry-run diff를 본다.

```python
SHARED_PREFIXES = (
    "- impact는 현재 사용자 발화가",
    "- FLIRTATIOUS_TENSION은",
    "- SINCERE_COMPLIMENT는",
    "- BOUNDARY_RESPECT는",
    "- AWKWARD_OVERSTEP은",
    "- DISENGAGED_RESPONSE는",
    "- 겹침 축 선택:",
    "- 일상 정보·짧은 수긍",
    "- flag 후보는",
    "- 앞선 갈등 뒤 구체적인",
    "- 이유와 최대 크기:",
)
```

계약 줄을 이 prefix로 지우면 로컬 줄만 남아야 한다. first-meeting-generic는 topic 3줄, wang night store는 topic 없음 2줄, yajang/pojang는 장면+술+vulnerability topic이 남아야 한다.

- [ ] **Step 3: bump --bundle --write**

Dry-run 먼저:

```bash
uv run relationship-quest-content bump --data-dir data \
  --bundle FIRST_MEETING_CAFE=first-meeting-generic-r5-v6 \
  --bundle FIRST_DATE_MUSICAL=first-date-musical-r5-v5 \
  --bundle SOME_DATE_YAJANG=some-date-yajang-r5-v5 \
  --bundle WANG_FIRST_MEETING_NIGHT_STORE=wang-first-meeting-night-store-r4 \
  --bundle WANG_FIRST_DATE_PHOTO_BOOTH=wang-first-date-photo-booth-r4 \
  --bundle WANG_SOME_DATE_POJANG=wang-some-date-pojang-r4
```

Expected: chapter_definition·quest·pointer 계획만 출력. 그다음 `--write`.

`bump --frame`을 이 태스크에서 쓰지 않는다. 번들이 이미 새 frameRevision을 들고 있다.

- [ ] **Step 4: Run content tests**

Run: `uv run pytest tests/test_served_bundle_invariants.py tests/test_content_bump.py tests/test_prompt_frame.py tests/test_assessor_v3_prompt.py -v`

Expected: invariants PASS. 스냅샷은 아직 FAIL할 수 있다 — Task 5.

- [ ] **Step 5: Commit**

```bash
git add data/prompt_frames/split-frame-r5-v2.json data/split_prompt_bundles data/chapter_definitions data/quests data/pointers tests/test_prompt_frame.py
git commit -m "content: move shared assessor reason prose onto prompt_frame v2"
```

---

### Task 5: 스냅샷·가이드·서빙 게이트

**Files:**
- Regenerate: `tests/fixtures/prompt_hashes/served-wire.json`
- Modify: `docs/content/prompt-authoring-guide.md` §1 코드에 남는 것 / §3 assessor 계약 문단
- Modify: `CLAUDE.md` 번들 계약 SSOT·reason 포함 검사 문장

**Interfaces:**
- Consumes: Task 4 서빙 wire
- Produces: 스냅샷이 새 wire와 일치. 가이드가 “공유 reason 설명은 프레임, 목록은 행렬, 장면 규칙은 번들”을 말한다.

- [ ] **Step 1: Freeze served wire**

```bash
uv run python scripts/freeze_served_wire.py
uv run pytest tests/test_served_wire_snapshot.py -v
```

Expected: PASS. PR에 fixture diff가 포함된다. 의도한 변경이다.

컴파일된 평가 시스템 메시지에 10불릿이 한 번만 있는지, compact 줄이 없는지, `[REASON_AXIS_MATRIX]`에 13코드가 있는지 스냅샷 또는 단언으로 확인한다. `test_assessor_v3_prompt.py`에 pointer-현행 단언을 하나 추가해도 된다.

```python
def test_served_assessor_contract_does_not_repeat_the_reason_table() -> None:
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    assert "이유와 최대 크기" not in content.prompt_bundle.assessment.contract
    assert "FLIRTATIOUS_TENSION은" not in content.prompt_bundle.assessment.contract
    assert "FLIRTATIOUS_TENSION은" in content.prompt_frame.assessment.reason_semantics
```

- [ ] **Step 2: Docs**

저작 가이드: 공유 reason 정의는 `prompt_frame.assessment.reasonSemantics`. 축·크기 표는 코드가 행렬로 렌더. 번들 계약은 챕터 로컬만. “코드가 아는 reason을 계약에서 빼먹으면 publish가 거절한다” 문장은 삭제하거나 “행렬이 규칙표에서 파생되므로 계약에 코드를 나열하지 않는다”로 교체.

CLAUDE.md: 같은 문장 동기화. loader가 계약 부분문자열을 강제한다는 함정 항목이 있으면 고친다.

- [ ] **Step 3: Serving gate**

Run: `scripts/gate_serving.sh`

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add tests/fixtures/prompt_hashes/served-wire.json tests/test_assessor_v3_prompt.py docs/content/prompt-authoring-guide.md CLAUDE.md
git commit -m "docs(prompt): freeze assessor wire after reasonSemantics frame move"
```

---

## Spec coverage

- §5 설명 → `prompt_frame`: Task 1–2, 4
- §5 compact 줄 폐기: Task 4
- §5 포함 검사 이동: Task 3
- §5 장면 로컬은 번들: Task 4 strip prefixes only
- §5 규칙표 kind 안 만듦: 이 계획에 파일 없음
- §9 bump 재발급: Task 4
- §9 제품 동작 같음: 같은 10불릿 + 행렬, 위치만 변경. 스냅샷으로 확인
- §11 admin 안 함: 이 계획에 HTTP/어드민 파일 없음
- D1 불변 revision: v1 프레임 바이트 불변, v2 추가

## Out of scope

- 저작 admin, 발행 감사 UI
- 새 reason 코드 추가
- 페르소나/챕터 CMS
- 기분 슬롯
