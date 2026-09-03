# Strip Content Revision From Assembled Prompts

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 활성 서빙 프롬프트에서 persona·relationship profile revision 문자열을 제거하고, 구역 라벨만 남긴다.

**Architecture:** 로더와 포인터는 계속 revision으로 파일을 고른다. 모델에 넘기는 문장만 프레임 템플릿에서 revision 자리를 뺀다. v11은 불변이므로 `split-frame-r5-v12`를 새로 만들고 `bump --frame`으로 활성 체인을 옮긴다. `DEFAULT_CHARACTER_CONTEXT_FRAME`과 v10 이하는 그대로 둔다. 렌더러는 예전 프레임을 위해 `revision=` kwargs를 계속 넘긴다. 템플릿이 쓰지 않으면 출력에 안 나온다.

**Tech Stack:** Python 3.12, pytest, `relationship-quest-content bump`, JSON prompt frames and content revisions.

**Spec:** `docs/superpowers/specs/2026-09-03-assembled-prompt-omits-content-revision.md`

## Global Constraints

- 작업 저장소는 `/Users/johnhuh619/projects/relationship-quest-chat` 하나다.
- 기존 미커밋 변경은 사용자 소유다. `git reset`, `git checkout --`, `git stash`를 쓰지 않는다.
- 이 작업은 커밋하지 않는다. 사용자가 따로 요청하기 전에는 commit step을 건너뛴다.
- v11 프레임 파일과 DEFAULT 캐릭터 컨텍스트 문구를 제자리에서 고치지 않는다.
- 활성 퀘스트는 현재 이서연 `lee-seoyeon-quest-v9`, 이하은 `lee-haeun-quest-v10`, 한소민 `han-somin-quest-v10`, 박세라 `park-sera-quest-v13`, 서지안 `seo-jian-quest-v10`이다. bump가 새 quest revision을 만들면 테스트 고정 참조를 그 결과에 맞춘다.
- 줄표(—)를 사용자 보고에 쓰지 않는다. 한국어로 보고한다.

## File Map

- Create: `data/prompt_frames/split-frame-r5-v12.json` — v11 복사본. persona 헤더와 relationship 헤더에서 `{revision}`만 제거.
- Modify by bump: `data/split_prompt_bundles/*`, `data/chapter_definitions/*`, `data/quests/*`, `data/pointers/content-pointers-v1.json` — 활성 체인을 v12로 재발급.
- Create by copy: generic template bundles의 다음 revision 3개. 저작 템플릿이 v11 프레임을 가리키지 않게 한다.
- Modify: `docs/character-authoring/r5-templates/chapter-definitions/*.json`, `docs/character-authoring/r5-templates/README.md` — generic bundle pin과 프레임 표기.
- Modify: `tests/test_prompt_frame.py`, `tests/test_character_context_frame.py` 또는 `tests/test_modular_split_prompting.py`, `tests/test_content_cli_main.py`, `tests/test_character_pack_templates.py`, `tests/support/content_artifacts.py`, `tests/test_content_bump.py`, `tests/test_pdf_five_character_pack.py`, README 활성 quest 표 — 현재 프레임/quest 고정 참조.
- Modify: `tests/fixtures/prompt_hashes/served-wire.json` — `scripts/freeze_served_wire.py`로 재동결.
- Do not modify: `src/relationship_quest_chat/domain/prompting/frame.py`의 `DEFAULT_CHARACTER_CONTEXT_FRAME`. `modular_frames.py`의 `revision=` 전달.

---

### Task 1: 활성 와이어에서 revision이 빠지는 실패 테스트

**Files:**
- Modify: `tests/test_modular_split_prompting.py`

**Interfaces:**
- Consumes: 활성 이서연 1챕터 컴파일 경로 `_compile_ch2_dialogue` / `_CH1_CONTENT`와 같은 `SplitPromptCompiler.compile_dialogue`
- Produces: 활성 프레임이 revision을 헤더에 넣으면 실패하는 테스트

- [ ] **Step 1: Write the failing test**

`tests/test_modular_split_prompting.py` 하단의 speech-level 테스트 근처에 추가한다.

```python
def test_assembled_prompt_omits_persona_and_profile_revisions() -> None:
    compiled = _compiler(_CH1_CONTENT).compile_dialogue(
        persona=_r5(),
        relationship_profile=_profile(_CH1_CONTENT),
        prompt_input=_dialogue_input(
            chapter_key=_CH1_CONTENT.contract.chapter_key,
            scene_key=_CH1_CONTENT.contract.scene_key,
            meeting_context=None,
        ),
        contract=_CH1_CONTENT.contract,
        assets=_CH1_CONTENT.assets,
        required_predecessors=(),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    persona = _r5()
    profile = _profile(_CH1_CONTENT)
    wire = "\n".join(message.content for message in compiled.messages)
    persona_block = next(
        message.content
        for message in compiled.messages
        if message.content.startswith("[FIXED_PERSONA_R5:")
    )
    profile_block = next(
        message.content
        for message in compiled.messages
        if message.content.startswith("[CURRENT_CHAPTER_RELATIONSHIP_PROFILE")
    )
    assert persona.display_name in persona_block
    assert persona.revision not in persona_block
    assert profile.revision not in profile_block.split("[ENTRY_POSTURE]", 1)[0]
    assert persona.revision not in wire.split("[ENTRY_POSTURE]", 1)[0]
    assert "[CURRENT_CHAPTER_RELATIONSHIP_PROFILE]" in profile_block
    assert f"[CURRENT_CHAPTER_RELATIONSHIP_PROFILE: {profile.revision}]" not in profile_block
```

`_dialogue_input` 시그니처가 meeting_context를 필수로 받으면 기존 헬퍼 호출 방식을 그대로 따른다. `carryover_policy` 인자 이름도 파일 안 기존 `compile_dialogue` 호출과 맞춘다.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_modular_split_prompting.py::test_assembled_prompt_omits_persona_and_profile_revisions -q --tb=short`

Expected: FAIL. 현재 v11 헤더가 `/ lee-seoyeon-r6`와 `: lee-seoyeon-first-meeting-cafe-r2`를 포함하기 때문이다.

- [ ] **Step 3: Commit**

건너뛴다.

---

### Task 2: 기본 프레임은 revision을 유지한다는 회귀 테스트

**Files:**
- Modify: `tests/test_character_context_frame.py`

**Interfaces:**
- Consumes: `DEFAULT_CHARACTER_CONTEXT_FRAME`, `render_fixed_persona_v5`, `render_current_relationship_context`
- Produces: 구 프레임 경로가 깨지지 않는다는 고정

- [ ] **Step 1: Confirm existing assertions still lock the old headers**

이미 있는 단언을 유지한다.

```python
assert default.startswith(f"[FIXED_PERSONA_R5: {persona.display_name} / {persona.revision}]")
assert default.startswith("[CURRENT_CHAPTER_RELATIONSHIP_PROFILE: ")
```

기본 렌더 경로를 고치지 말라는 가드이므로 새 테스트보다 이 단언이 실패하면 즉시 멈춘다.

- [ ] **Step 2: Run the existing tests**

Run: `uv run pytest tests/test_character_context_frame.py -q --tb=short`

Expected: PASS. Task 3 이후에도 PASS여야 한다.

- [ ] **Step 3: Commit**

건너뛴다.

---

### Task 3: 프레임 v12 저작

**Files:**
- Create: `data/prompt_frames/split-frame-r5-v12.json`
- Modify: `tests/test_prompt_frame.py`

**Interfaces:**
- Consumes: v11 파일 전체. 플레이스홀더 스키마는 그대로. `revision`은 personaHeader·relationshipProfile에서 허용이되 필수는 아니다.
- Produces: `split-frame-r5-v12` 파서가 성공하고, 두 헤더에 `{revision}`이 없다.

- [ ] **Step 1: Write a parser test against the new file name**

```python
def test_v12_headers_omit_content_revision_placeholders() -> None:
    revision = "split-frame-r5-v12"
    payload = json.loads((DATA / f"{revision}.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame(revision, payload, "digest")
    header = frame.context.character_context.persona_header
    profile = frame.context.character_context.relationship_profile
    assert "{revision}" not in header
    assert "{display_name}" in header
    assert header.startswith("[FIXED_PERSONA_R5: {display_name}]")
    assert profile.splitlines()[0] == "[CURRENT_CHAPTER_RELATIONSHIP_PROFILE]"
    assert "{revision}" not in profile.split("[ENTRY_POSTURE]", 1)[0]
```

- [ ] **Step 2: Run it to see missing-file or parse failure**

Run: `uv run pytest tests/test_prompt_frame.py::test_v12_headers_omit_content_revision_placeholders -q --tb=short`

Expected: FAIL (`FileNotFoundError` 또는 파싱 전 파일 없음).

- [ ] **Step 3: Author v12 from v10-compatible v11 copy**

`data/prompt_frames/split-frame-r5-v11.json`을 복사해 `split-frame-r5-v12.json`을 만든다. 바꿀 곳은 세 줄뿐이다.

`promptFrameRevision`: `split-frame-r5-v12`

`context.characterContext.personaHeader` 첫 줄:

`[FIXED_PERSONA_R5: {display_name}]`

`context.characterContext.relationshipProfile` 첫 줄:

`[CURRENT_CHAPTER_RELATIONSHIP_PROFILE]`

`persona_id=`, `profile_id=`, speechLevelBlocks, writer 문구는 그대로 둔다. assessment contract 첫 줄 헤더는 bump가 번들 재발급 때 올리므로 프레임 파일 안의 다른 필드는 손대지 않는다.

- [ ] **Step 4: Re-run the v12 parser test**

Run: `uv run pytest tests/test_prompt_frame.py::test_v12_headers_omit_content_revision_placeholders tests/test_prompt_frame.py::test_authored_v11_frame_owns_speech_level_blocks tests/test_character_context_frame.py -q --tb=short`

Expected: PASS. v11 테스트는 v11 파일을 그대로 읽으므로 계속 통과한다.

- [ ] **Step 5: Commit**

건너뛴다.

---

### Task 4: 활성 체인을 프레임 v12로 bump

**Files:**
- Modify by CLI: `data/split_prompt_bundles`, `data/chapter_definitions`, `data/quests`, `data/pointers/content-pointers-v1.json`

**Interfaces:**
- Consumes: `uv run relationship-quest-content bump --frame split-frame-r5-v12`
- Produces: 활성 다섯 quest의 새 revision. 모두 `frameRevision=split-frame-r5-v12`

- [ ] **Step 1: Dry-run**

Run:

```bash
uv run relationship-quest-content bump --data-dir data --frame split-frame-r5-v12
```

Expected: 활성 15 챕터 번들·chapter_definition·quest 5개가 다음 revision으로 계획된다. `--keep-prompt-versions`는 쓰지 않는다. 와이어가 바뀌기 때문이다.

- [ ] **Step 2: Apply**

Run:

```bash
uv run relationship-quest-content bump --data-dir data --frame split-frame-r5-v12 --write
```

Expected: pointer ACTIVE quest가 새 revision을 가리킨다. 기존 v9/v10/v13 파일은 디스크에 남긴다.

- [ ] **Step 3: Re-run Task 1 test**

Run: `uv run pytest tests/test_modular_split_prompting.py::test_assembled_prompt_omits_persona_and_profile_revisions -q --tb=short`

Expected: PASS. 활성 컴파일이 v12를 쓰기 때문이다.

- [ ] **Step 4: Commit**

건너뛴다.

---

### Task 5: 저작 템플릿 generic 번들도 v12

**Files:**
- Create: `data/split_prompt_bundles/first-meeting-generic-r5-v13.json`, `first-date-musical-r5-v12.json`, `some-date-yajang-r5-v12.json` (현재 pin의 `next_revision`. dry-run으로 이름을 확인한 뒤 충돌하면 그 다음 숫자를 쓴다.)
- Modify: `docs/character-authoring/r5-templates/chapter-definitions/authoring-template-chapter-1-r1.json`
- Modify: `docs/character-authoring/r5-templates/chapter-definitions/authoring-template-chapter-2-r1.json`
- Modify: `docs/character-authoring/r5-templates/chapter-definitions/authoring-template-chapter-3-r1.json`
- Modify: `docs/character-authoring/r5-templates/README.md`

**Interfaces:**
- Consumes: 현재 pin `first-meeting-generic-r5-v12`, `first-date-musical-r5-v11`, `some-date-yajang-r5-v11`
- Produces: 템플릿 신규 캐릭터 팩이 v12 프레임을 닫는다

- [ ] **Step 1: Copy each generic bundle, set frameRevision to v12, bump its own revision field and the three promptVersion fields the same way `bump --frame` does**

활성 체인에 없는 번들이라 `bump --frame`이 안 건드린다. v11→v12 때 만든 세라 r7 중간 번들처럼, 기존 파일을 복사해 `frameRevision`과 `splitPromptBundleRevision`, 역할별 `promptVersion`만 올린다. assessment contract 첫 줄 `[TURN_ASSESSOR: ...]`도 새 promptVersion과 맞춘다.

- [ ] **Step 2: Point the three authoring-template chapter definitions at those new bundle revisions**

- [ ] **Step 3: Update the r5-templates README frame/bundle 표기**

- [ ] **Step 4: Run template pack test**

Run: `uv run pytest tests/test_character_pack_templates.py -q --tb=short`

Expected: PASS, `closure.prompt_frame_revision == "split-frame-r5-v12"`. 테스트 단언이 v11로 남아 있으면 그 단언을 v12로 고친다.

- [ ] **Step 5: Commit**

건너뛴다.

---

### Task 6: 고정 참조와 served-wire 재동결

**Files:**
- Modify: `tests/test_content_cli_main.py` (`promptFrameRevision`와 활성 quest 이름)
- Modify: `tests/support/content_artifacts.py` (`_REPOSITORY_CONTRACT_FRAME_REVISION`)
- Modify: `tests/test_content_bump.py` (`LEGACY_ACTIVE_QUESTS` 두 번째 값과 `LEGACY_SUPERSEDED_QUESTS`)
- Modify: `tests/test_pdf_five_character_pack.py` (활성 quest revision 단언)
- Modify: `tests/test_content_loader.py`, `tests/test_aggregate_compiler.py` (ACTIVE quest 파일을 직접 고치는 테스트)
- Modify: `README.md` 활성 quest 표
- Modify: `tests/fixtures/prompt_hashes/served-wire.json`

**Interfaces:**
- Consumes: Task 4가 만든 새 ACTIVE quest revision 이름
- Produces: 고정 참조와 해시가 현재 서빙 와이어와 일치

- [ ] **Step 1: Read the new ACTIVE quest revisions from `data/pointers/content-pointers-v1.json` and update every test/README pin that still names the pre-bump quest or `split-frame-r5-v11` as current**

v11 전용 파서 테스트(`test_authored_v11_frame_owns_speech_level_blocks` 등)는 v11 파일을 직접 읽으므로 그대로 둔다.

- [ ] **Step 2: Freeze served-wire**

Run:

```bash
uv run python scripts/freeze_served_wire.py
```

- [ ] **Step 3: Run the focused suite**

Run:

```bash
uv run pytest tests/test_modular_split_prompting.py tests/test_prompt_frame.py tests/test_character_context_frame.py tests/test_character_pack_templates.py tests/test_content_cli_main.py tests/test_content_bump.py tests/test_pdf_five_character_pack.py tests/test_session_opening_prompt.py tests/test_served_bundle_invariants.py -q --tb=line
```

Expected: PASS.

- [ ] **Step 4: Run the full suite**

Run: `uv run pytest -q --tb=line`

Expected: 실패 0. PostgreSQL 게이트는 기존처럼 skip.

- [ ] **Step 5: Commit**

건너뛴다.

---

## Self-review

- Spec 1 활성 와이어에서 revision 제거: Task 1, 3, 4.
- Spec 2 구역 라벨 유지: Task 3 헤더 문안.
- Spec 3 persona_id 등은 손대지 않음: File Map과 Task 3.
- Spec 4 DEFAULT/v10 이하 유지: Task 2, File Map.
- Spec 5 v12 신규: Task 3, 4.
- Spec 완료 조건 served-wire: Task 6.
- 플레이스홀더 없음. bump가 만드는 quest 이름은 Task 4 출력에 따르라고 적었다.
