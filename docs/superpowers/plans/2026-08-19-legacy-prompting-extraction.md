# legacy 프롬프트 컴파일 경로 이관 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `src/relationship_quest_chat/domain/prompting/`를 r5 전용으로 만들고, r3/r4 split 갈래와 결합형(PromptIR) 파이프라인 전부를 `relationship_quest_eval/legacy/`로 옮긴다 — r5 wire(served-wire 스냅샷)와 legacy wire(legacy-r4 해시·PromptIR golden·Langfuse mirror byte 테스트) 모두 byte-동일.

**Architecture:** eval `legacy/`에 `prompt_models.py`·`frames.py`·`prompt_builder.py`·`prompt_compiler.py`·`behavior_policy.py`·`local_prompt_registry.py`·`split_compiler.py`(`LegacySplitPromptCompiler`: V5는 서빙 `SplitPromptCompiler`에 위임, flat은 이관된 legacy 본문)를 신설하고 eval 호출부를 전환한 뒤, 서빙 `split.py`에서 legacy 갈래·텍스트·상수·knob을 삭제하고 `frames/builder/compiler.py`를 지운다. 서빙 `ChapterModelPipeline`은 `SplitPromptCompilerPort`(Protocol)로 컴파일러를 받아 persona 다형을 유지한다. 공유 헬퍼는 공개 이름으로 승격한다.

**Tech Stack:** Python 3.12, uv workspace(서빙 루트 + `packages/relationship-quest-eval`), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`

## Global Constraints

- **wire byte-동일**: `tests/test_served_wire_snapshot.py`(fixture 불변) 항상 통과; legacy 해시 fixture `legacy-r4.json`과 PromptIR golden `core-dating-v1.json`은 **내용 불변으로 이동**(`git mv`)하고 이동 후에도 통과; eval `test_langfuse_*_prompt_gateway.py` mirror byte 테스트 통과.
- 서빙 `src/`·`tests/`는 `relationship_quest_eval*`를 import하지 않는다(hex 테스트). eval은 서빙을 import해도 된다. legacy 테스트는 **eval tests로 이동**한다(서빙에 남겨 재배선하지 않는다).
- domain은 파일을 열지 않는다. `hash_messages`는 서빙에 남는다.
- 각 Task 끝에 `uv run ruff check .`와 관련 테스트, Phase 끝에 두 게이트(`scripts/gate_serving.sh`, `scripts/gate_evaluation.sh`). live 호출 0, pg 불필요.
- 커밋 메시지 템플릿 `<type>(<scope>): 요약` + `[왜]/[무엇을]/[영향]`(한국어), `Refs:` 생략. 파일 이동은 `git mv`(히스토리 보존).
- 이동한 코드는 **본문 byte 그대로**(import 경로만 바꾼다). 문구·로직 개선 금지.

---

## 파일 구조

| 경로 | 책임 |
|---|---|
| `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/prompt_models.py` (신규) | `PromptBundle`, `PromptBuildInput`, `PromptIR`, `CompiledPrompt`, `JsonObject` |
| `…/legacy/frames.py` (신규, `git mv` from `src/…/domain/prompting/frames.py`) | 결합형 렌더 전부 |
| `…/legacy/prompt_builder.py` (신규, from `builder.py`) | `PromptBuilder` |
| `…/legacy/prompt_compiler.py` (신규, from `compiler.py` minus `hash_messages`) | `OpenAICompatiblePromptCompiler`, `PromptCompiler`, `PromptCompilerBuilder`, `build_prompt_compiler`, `COMPILER_VERSION` |
| `…/legacy/behavior_policy.py` (신규) | `BehaviorPolicyCompiler`, `RELATIONSHIP_POLICY_VERSION` |
| `…/legacy/local_prompt_registry.py` (신규) | `LocalPromptRegistry` |
| `…/legacy/split_compiler.py` (신규) | `LegacySplitPromptCompiler`, `compiler_for_bundle_legacy`, legacy 상수·버전표·텍스트 빌더, `SHOW_BEGINS_TURN_BLOCKS`, `legacy_assessment_current_turn_text`, `legacy_dialogue_turn_block` |
| `src/relationship_quest_chat/domain/prompting/hashing.py` (신규) | `hash_messages` |
| `src/relationship_quest_chat/ports/prompt_compiler.py` (신규) | `SplitPromptCompilerPort` Protocol |
| `src/relationship_quest_chat/domain/prompting/{split,policy,models,__init__}.py`, `adapters/content/local_registries.py`, `application/chapter_generation.py`, `application/run_support.py` (수정) | r5 전용화·축소·승격 |
| 삭제 | `domain/prompting/frames.py`, `builder.py`, `compiler.py` |
| eval 호출부(수정) | `cli.py`, `live.py`, `chapter_live.py`, `split_chapter_live.py`, `first_date_chapter_live.py`, `some_date_chapter_live.py`, `split_golden_loader.py`, `r5_candidate.py`, `local_prompt_blueprint.py`, `causal_challenge_execution.py`, `legacy/author_turn.py`, `legacy/managed_prompt.py`, `observability/langfuse_{prompt,split_prompt,first_date_prompt,some_date_prompt,modular_prompt}.py`, `testing/journey_runtime.py`, eval tests 12파일 |
| 테스트 이동 | `tests/test_prompt_compiler.py`, `test_prompt_frames.py`, `test_prompt_golden_wire.py`, `test_some_date_stub_pipeline.py` → `packages/relationship-quest-eval/tests/legacy_prompting/`; `test_split_prompting.py`·`test_assessor_v3_prompt.py`·`test_split_generation.py`·`test_modular_split_prompting.py`의 legacy 함수 → eval `tests/legacy_prompting/test_legacy_{split_prompting,assessor_prompt,split_generation,modular_split_prompting}.py`; fixtures `tests/fixtures/prompt_hashes/legacy-r4.json`, `tests/fixtures/prompt_golden/core-dating-v1.json` → `packages/relationship-quest-eval/tests/fixtures/…` |

---

## Phase A — 안전망 확인 (Task 1)

### Task 1: 안전망 확인 + 이동 대상 목록 고정

**Files:** 없음(읽기·실행만). 산출: `.superpowers/sdd/<plan>/inventory.md`(작업 메모).

- [ ] **Step 1**: `uv run pytest -q tests/test_served_wire_snapshot.py tests/test_split_prompting.py tests/test_prompt_frames.py tests/test_prompt_golden_wire.py tests/test_prompt_compiler.py tests/test_assessor_v3_prompt.py packages/relationship-quest-eval/tests/test_langfuse_split_prompt_gateway.py packages/relationship-quest-eval/tests/test_langfuse_first_date_prompt_gateway.py packages/relationship-quest-eval/tests/test_langfuse_some_date_prompt_gateway.py packages/relationship-quest-eval/tests/test_langfuse_prompt_gateway.py packages/relationship-quest-eval/tests/test_langfuse_modular_prompt_gateway.py` → 전부 PASS(이 집합이 이 사이클의 byte-동일 안전망).
- [ ] **Step 2**: `grep -rn "prompting.frames import\|prompting.builder import\|prompting.compiler import\|prompting.policy import\|LocalPromptRegistry\|PromptBuildInput\|CompiledPrompt\|PromptBundle\b\|PromptIR\|BehaviorPolicyCompiler" src packages/relationship-quest-eval tests | grep '\.py:'`로 사용처 목록을 inventory.md에 적는다(Task 2~4의 체크리스트).
- [ ] **Step 3**: 커밋 없음. 다음 Task로.

## Phase B — 결합형 파이프라인 이관 (Tasks 2–4)

### Task 2: `hashing.py` 분리 + eval `legacy/`에 ② 모듈 신설(byte 그대로 이동)

**Files:**
- Create: `src/relationship_quest_chat/domain/prompting/hashing.py`
- Create(`git mv`+편집): `legacy/prompt_builder.py` (← `builder.py`), `legacy/prompt_compiler.py` (← `compiler.py`), `legacy/prompt_models.py` (신규: `models.py`에서 `PromptBundle/PromptBuildInput/PromptIR/CompiledPrompt/JsonObject` 잘라 옮김), `legacy/behavior_policy.py` (신규: `policy.py`의 `BehaviorPolicyCompiler`+`RELATIONSHIP_POLICY_VERSION`), `legacy/local_prompt_registry.py` (신규: `local_registries.py`의 `LocalPromptRegistry`+필요 헬퍼)
- **`frames.py`는 이 Task에서 옮기지 않는다** — `split.py`의 legacy 갈래(Task 7까지 남음)가 `render_author_frame(V3)`/`render_persona`/`acceptance_prefills`를 쓴다. `legacy/prompt_builder.py`·`legacy/prompt_compiler.py`는 당분간 서빙 `relationship_quest_chat.domain.prompting.frames`를 import하고, Task 7에서 `frames.py`가 `legacy/frames.py`로 옮겨질 때 import를 바꾼다.
- Modify: `src/relationship_quest_chat/domain/prompting/models.py`(legacy 4타입 제거), `policy.py`(`meeting_context_fact`만), `adapters/content/local_registries.py`(`LocalPromptRegistry` 제거, `PromptBundle` import 제거, docstring 갱신), `domain/prompting/__init__.py`(docstring만), `split.py`(`from …compiler import hash_messages` → `from …hashing import hash_messages`; **frames import는 Task 7까지 유지**), `application/chapter_generation.py`(hashing import), `tests/support/served_wire.py`(hashing import)
- Modify(eval): 위 심볼을 import하는 모든 eval src/tests 파일 → 새 경로(`relationship_quest_eval.legacy.prompt_models` 등; frames는 아직 서빙 경로). `legacy/prompt_compiler.py`는 `acceptance_prefills`를 (Task 7까지) 서빙 `frames`에서, `hash_messages`를 `relationship_quest_chat.domain.prompting.hashing`에서 import(`_digest`는 `hashing.py`에 남기고 `prompt_compiler.py`에서 필요하면 `hashlib`로 자체 정의 — 컴포넌트 해시 계산 로직은 byte 동일하게).
- Move tests: `git mv tests/test_prompt_compiler.py packages/relationship-quest-eval/tests/legacy_prompting/test_prompt_compiler.py`, 같은 방식으로 `test_prompt_golden_wire.py`; `git mv tests/fixtures/prompt_golden packages/relationship-quest-eval/tests/fixtures/prompt_golden`. 이동한 테스트의 fixture 경로는 `eval_package_root() / "tests" / "fixtures" / ...`(`relationship_quest_eval.paths.eval_package_root`). `test_prompt_frames.py`와 `legacy-r4.json`은 **Task 7**에서 `frames.py`와 함께 옮긴다.
- Test: `packages/relationship-quest-eval/tests/test_package_layout.py`에 새 모듈 5개(`prompt_models`, `prompt_builder`, `prompt_compiler`, `behavior_policy`, `local_prompt_registry`) 존재 단언 추가; `tests/test_hexagonal_boundaries.py`에 `builder.py/compiler.py` 부재 + 서빙 `src/`에 `PromptIR|PromptBuilder|OpenAICompatiblePromptCompiler|BehaviorPolicyCompiler|LocalPromptRegistry` 이름 부재 검사 추가(`frames.py`·`render_service_contract` 검사는 Task 7에서 추가).

**Interfaces:**
- Produces: `relationship_quest_chat.domain.prompting.hashing.hash_messages(messages) -> str`; eval `legacy.prompt_models.{PromptBundle,PromptBuildInput,PromptIR,CompiledPrompt}`, `legacy.prompt_builder.PromptBuilder`, `legacy.prompt_compiler.{OpenAICompatiblePromptCompiler,PromptCompiler,build_prompt_compiler,COMPILER_VERSION}`, `legacy.behavior_policy.{BehaviorPolicyCompiler,RELATIONSHIP_POLICY_VERSION}`, `legacy.local_prompt_registry.LocalPromptRegistry`.

- [ ] **Step 1**: `hashing.py` 작성:
```python
"""Prompt message hashing shared by the r5 compiler, the pipeline and the eval mirrors."""

from __future__ import annotations

import hashlib
import json

from relationship_quest_chat.domain.prompting.models import ChatMessage


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_messages(messages: tuple[ChatMessage, ...]) -> str:
    payload = [message.as_dict() for message in messages]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _digest(canonical)


__all__ = ["hash_messages"]
```
(현행 `compiler.py:20-27`의 본문과 동일해야 한다 — `_digest` 구현을 그대로 복사.)
- [ ] **Step 2**: `git mv` 3개 + 신규 3모듈 작성(본문은 원본에서 잘라 붙임, import 경로만 수정). 서빙 잔여 모듈 축소.
- [ ] **Step 3**: eval 호출부 import 전환(inventory 목록 순회). `rg -n "prompting.frames|prompting.builder|prompting.compiler import|BehaviorPolicyCompiler|LocalPromptRegistry|PromptBuildInput|CompiledPrompt|PromptBundle\b|PromptIR" packages/relationship-quest-eval src tests`로 잔여 0(서빙 `hashing` import와 `split.py`의 frames import 제외).
- [ ] **Step 4**: 테스트·fixture 이동, layout/hex 테스트 추가.
- [ ] **Step 5**: `uv run ruff check .`, `scripts/gate_serving.sh`, `scripts/gate_evaluation.sh` → PASS(이동한 legacy 해시·golden·mirror 테스트가 eval에서 통과).
- [ ] **Step 6**: Commit `refactor(prompting): 결합형 프롬프트 파이프라인을 eval legacy/로 이관`.

### Task 3: (Task 2에 병합됨 — 번호 유지용) 없음.

### Task 4: eval Langfuse mirror·author_turn·live 러너 잔여 전환 검증

Task 2에서 전환이 끝났는지 게이트로 확인하는 검증 Task다. 남은 import가 있으면 Task 2 커밋에 fixup으로 포함한다. (SDD 실행 시 Task 2와 한 디스패치로 처리해도 된다.)

## Phase C — 서빙 헬퍼 승격 + Port (Task 5)

### Task 5: 공개 헬퍼 승격, `SplitPromptCompilerPort`, `r5_prompt_version_for`

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` — 이름 변경: `_dialogue_output_contract`→`dialogue_output_contract`, `_dialogue_turn_block`→`dialogue_turn_block`, `_reason_axis_matrix`→`reason_axis_matrix`, `_compiled`→`compiled_prompt`, `_r5_prompt_version_for`→`r5_prompt_version_for`(모듈 내부 호출부 전부, `__all__` 갱신); `_validate_common_input`/`_validate_prior_chapter_transcripts`는 legacy 컴파일러가 `*PromptInput` 생성자를 통해 간접적으로 쓰므로 승격 불필요.
- Create: `src/relationship_quest_chat/ports/prompt_compiler.py`:
```python
"""Prompt-compiler port consumed by ChapterModelPipeline (serving r5 compiler and the eval
legacy compiler both satisfy it structurally)."""

from __future__ import annotations

from typing import Protocol

from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.split import (
    SplitCompiledPrompt,
    UserFinalMessagePrompt,
)


class SplitPromptCompilerPort(Protocol):
    @property
    def frame(self) -> PromptFrame: ...
    @property
    def dialogue_model_config_version(self) -> str: ...
    @property
    def assessor_vocabulary(self) -> str: ...
    def compile_dialogue(self, **kwargs) -> SplitCompiledPrompt: ...
    def compile_assessment(self, **kwargs) -> SplitCompiledPrompt: ...
    def compile_final_dialogue(self, **kwargs) -> SplitCompiledPrompt: ...
    def repair_messages(self, **kwargs): ...
    def compile_user_final_message(self, **kwargs) -> UserFinalMessagePrompt: ...
```
(`ports/`가 `domain`을 import하는 것은 기존 `ports/managed_prompt.py`와 같은 방향이다. 키워드 시그니처는 `SplitPromptCompiler`의 실제 시그니처를 그대로 옮겨 적는다 — `**kwargs`로 뭉개지 말고 각 파라미터를 명시한다.)
- Modify: `src/relationship_quest_chat/application/chapter_generation.py` — `prompt_compiler: SplitPromptCompiler | None` → `SplitPromptCompilerPort | None`; `application/run_support.py` — `r5_prompt_version_for` import; eval `causal_challenge_execution.py`·mirror가 `_dialogue_output_contract`/`assessment_current_turn_text`를 쓰면 새 이름으로.
- Test: `tests/test_split_prompting.py`·`tests/test_assessor_v3_prompt.py`·`tests/test_prompt_frame.py`의 `_reason_axis_matrix`/`_dialogue_output_contract` 참조를 새 이름으로; `tests/test_hexagonal_boundaries.py`에 "application은 `SplitPromptCompiler` 구체 타입을 import하지 않고 `SplitPromptCompilerPort`만 본다" 검사(단, `application/pipeline.py`는 컴파일러를 **생성**하므로 예외 목록에 둔다).

- [ ] Step 1: 이름 변경 + Port 작성 + 호출부 갱신 → 두 게이트 PASS(wire 불변) → Commit `refactor(prompting): 공유 컴파일 헬퍼 공개 승격과 SplitPromptCompilerPort`.

## Phase D — `LegacySplitPromptCompiler` (Task 6)

### Task 6: eval `legacy/split_compiler.py` 신설 + eval 호출부 전환

**Files:**
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/split_compiler.py`
- Modify(eval): `cli.py`(`_split_compiler_for` → `compiler_for_bundle_legacy`, 상수 import 경로), `split_chapter_live.py`, `first_date_chapter_live.py`, `some_date_chapter_live.py`, `split_golden_loader.py`, `r5_candidate.py`, `local_prompt_blueprint.py`, `observability/langfuse_{split,first_date,some_date}_prompt.py`(`_assessor_contract*`, `_first_date_assessor_contract`, `_service_contract_for`, `_dialogue_service_contract`, `assessment_current_turn_text`(v1 특례가 필요한 legacy mirror는 `legacy_assessment_current_turn_text`) → legacy 모듈에서), eval tests(`test_assessor_vocabulary_cli.py`, `test_r5_evaluation_cli.py`, `test_first_date_chapter_live.py`, `test_langfuse_*` 등 legacy 상수 import).
- Test: eval `tests/legacy_prompting/test_legacy_split_compiler.py` — (a) flat r4 persona로 세 역할 컴파일 해시가 `legacy-r4.json`과 동일(Task 2에서 옮긴 테스트를 이 클래스 사용으로 전환), (b) V5 persona면 서빙 `SplitPromptCompiler`와 `prompt_hash` 동일(위임 증명), (c) knob 검증 오류 3종, (d) `SplitPromptCompilerPort` 구조적 만족(`isinstance` 대신 속성/메서드 존재 확인).

**Interfaces:**
- Produces: `LegacySplitPromptCompiler(*, bundle, frame, chapter_definition=None, assessor_prompt_version=DEFAULT_ASSESSOR_PROMPT_VERSION, first_date_assessor_prompt_version=DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION, some_date_assessor_prompt_version=SOME_DATE_ASSESSOR_PROMPT_VERSION, assessor_vocabulary=None, writer_register=None, assessor_model_config_version=None)`; `compiler_for_bundle_legacy(bundle, frame, *, chapter_definition=None, **kwargs)`; 이관 상수(`DIALOGUE_PROMPT_VERSION`, `ASSESSOR_PROMPT_VERSION(_V2/_V3)`, `FINAL_DIALOGUE_PROMPT_VERSION`, `FIRST_DATE_*`, `SOME_DATE_*`, `DEFAULT_*`, `DIALOGUE/ASSESSOR/FINAL_DIALOGUE_MODEL_CONFIG_VERSION`), `_LEGACY_SERVICE_CONTRACTS`, `_LEGACY_FINAL_RESPONSE_FOCUS`, `SHOW_BEGINS_TURN_BLOCKS`, `_assessor_contract`, `_assessor_contract_v3`, `_first_date_assessor_contract`, `_some_date_assessor_contract`, `_r5_assessor_contract`, `_reason_vocabulary_lines`, `_V3_NEW_REASON_RULES`, `_V3_AXIS_PRIORITY_RULES`, `_service_contract_for`, `_dialogue_service_contract`, `_final_settlement_contract`, `_scene_contract`, `_validate_legacy_context`, `_format_activity_candidates`, `_dialogue_prompt_version_for`, `_final_dialogue_prompt_version_for`, `legacy_assessment_current_turn_text(current_pair, *, frame, prompt_version, rules=None)`(v1 특례 포함), `legacy_dialogue_turn_block(...)`(SHOW_BEGINS 폴백 포함).
- Consumes(서빙, 공개): `SplitPromptCompiler`, `SplitCompiledPrompt`, `*PromptInput`, `UserFinalMessagePrompt`, `dialogue_output_contract`, `reason_axis_matrix`, `compiled_prompt`, `assessment_current_turn_text`, `render_field`, `RelationshipRuleSet`, `PromptFrame`, `SplitPromptBundle`, `ChapterDefinition`, `PersonaSpec`, `PersonaSpecV5`, `ChapterRelationshipProfileSpec`, `ChatMessage/ChatRole`, `PROMPT_FRAME_VERSION_V3`·`acceptance_prefills`·`render_author_frame`·`render_persona`(eval `legacy/frames`), `meeting_context_fact`(서빙 policy).

- [ ] Step 1: 이 Task 시점의 `split.py` 원문에서 legacy 갈래 3개 본문(`compile_dialogue` 432-487, `compile_assessment` 525-608, `compile_final_dialogue` 641-698 — 줄 번호는 이동 후 확인)과 위 심볼들을 **복사**해 `split_compiler.py`를 만든다(삭제는 Task 7). `LegacySplitPromptCompiler.compile_*`는 `isinstance(persona, PersonaSpecV5)`면 `self._r5.compile_*(...)`, 아니면 legacy 본문. legacy 본문이 부르던 `self._frame`/`self._bundle`/`self._assessor_model_config_version` 등은 같은 이름의 인스턴스 속성으로 보유(값은 `self._r5`와 동일 소스에서).
- [ ] Step 2: eval 호출부 전환. `grep -rn "SplitPromptCompiler(" packages/relationship-quest-eval` → live 러너·cli·blueprint 생성부는 전부 `LegacySplitPromptCompiler`/`compiler_for_bundle_legacy`로(서빙 컴파일러를 직접 쓰는 곳은 r5-only 데이터임이 확실할 때만 남긴다 — 예: `local_prompt_blueprint.py`가 r5 persona만 다루면 유지 가능하나, `some_date_assessor_prompt_version` knob을 넘기면 legacy로).
- [ ] Step 3: 새 테스트 작성·통과, 두 게이트 PASS → Commit `feat(eval): LegacySplitPromptCompiler — r3/r4 split 컴파일을 eval legacy/로`.

## Phase E — `split.py` r5 전용화 (Task 7)

### Task 7: `split.py`에서 legacy 삭제, 시그니처 축소, 남은 legacy 테스트 이동

**Files:**
- Move: `git mv src/relationship_quest_chat/domain/prompting/frames.py packages/relationship-quest-eval/src/relationship_quest_eval/legacy/frames.py`(`PersonaSpec`은 서빙 models에서 import 유지); eval `legacy/prompt_builder.py`·`legacy/prompt_compiler.py`·`legacy/split_compiler.py`·mirror의 frames import를 `relationship_quest_eval.legacy.frames`로; `git mv tests/test_prompt_frames.py packages/relationship-quest-eval/tests/legacy_prompting/test_prompt_frames.py`; `git mv tests/fixtures/prompt_hashes/legacy-r4.json packages/relationship-quest-eval/tests/fixtures/prompt_hashes/legacy-r4.json`(읽는 테스트 두 개 모두 eval로 감); layout 테스트에 `frames` 추가, hex 테스트에 `frames.py` 부재·`render_service_contract` 이름 부재 추가.
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` — Task 6에서 복사해 간 심볼 전부 삭제; `frames` import 삭제; ctor knob 3개와 검증 삭제; `compile_dialogue/compile_assessment/compile_final_dialogue`는 `persona: PersonaSpecV5`, `relationship_profile: ChapterRelationshipProfileSpec`(필수)로 시그니처 축소하고 본문은 `_compile_modular_*` 호출만; `assessment_current_turn_text`에서 `prompt_version` 파라미터의 v1 특례 삭제(파라미터 자체는 호환을 위해 남겨도 되나 사용하지 않으면 삭제하고 호출부 갱신); `dialogue_turn_block`에서 `allow_show_begins_fallback` 파라미터와 폴백 삭제(키 없으면 `ValueError("prompt bundle lacks beat instructions for SHOW_BEGINS.<variant>")`); `PersonaSpec` import 삭제; `__all__` 정리; 모듈 docstring에 "r5 전용" 명시. `application/chapter_generation.py`의 `PersonaSpec | PersonaSpecV5` 유니온은 유지(결정 4).
- Move tests: `tests/test_split_prompting.py`의 r4 `_persona()` 사용 테스트 전부 + `tests/test_assessor_v3_prompt.py`의 legacy 렌더 테스트 + `tests/test_split_generation.py`의 r4 테스트 7개 + `tests/test_modular_split_prompting.py`의 `_r4()` 테스트 2개 + `tests/test_some_date_stub_pipeline.py` 전체 → `packages/relationship-quest-eval/tests/legacy_prompting/`(compile 호출은 `LegacySplitPromptCompiler`로, 서빙 파이프라인 테스트는 `ChapterModelPipeline(prompt_compiler=LegacySplitPromptCompiler(...))`로). 서빙에 남는 테스트가 삭제된 심볼을 import하지 않게 정리; `tests/test_legacy_path_retired.py`의 `FORBIDDEN`에서 `"_LEGACY_SERVICE_CONTRACTS"` 제거(대신 hex 테스트가 이름 부재를 검사).
- Test: `tests/test_hexagonal_boundaries.py`에 "`domain/prompting/split.py`는 `PersonaSpec`(flat)을 import하지 않고 `SHOW_BEGINS_TURN_BLOCKS|_LEGACY_SERVICE_CONTRACTS|_assessor_contract|assessor_prompt_version` 문자열이 없다" 검사; `tests/test_split_prompting.py`에 "`SplitPromptCompiler.compile_dialogue`에 flat `PersonaSpec`을 넘기면 `TypeError`/`ValueError`" 검사(어떤 예외를 낼지는 구현에서 정하고 테스트로 고정 — 권장: `ValueError("SplitPromptCompiler is r5-only; use relationship_quest_eval.legacy.split_compiler for flat personas")`).

- [ ] Step 1: 삭제·축소 → `uv run pytest -q tests/test_served_wire_snapshot.py` PASS(즉시) → 서빙 테스트 정리·이동 → 두 게이트 PASS(eval의 legacy-r4 해시·mirror 테스트가 여전히 통과 = legacy wire 불변) → Commit `refactor(prompting): split.py를 r5 전용으로 — legacy 갈래·텍스트·knob 삭제`.

## Phase F — 문서·마무리 (Task 8)

### Task 8: 문서 동기화

- `CLAUDE.md` §5: `domain/prompting/split.py` 설명을 "r5 전용"으로, legacy 이관 위치(`relationship_quest_eval/legacy/`) 표기, `frames.py` 언급 제거, `hashing.py` 추가; §7 Langfuse mirror 문단에 legacy 렌더 위치; §9-21 유지.
- `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md` §16(옛→새 경로 매핑)에 이번 이동 행 추가.
- `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md` §2-8·§9의 "legacy 이동하지 않는다"에 개정 포인터.
- 작업일지 `docs/evaluations/legacy-prompting-extraction-20260819.md`(게이트 카운트 전후, 이동 파일 표).
- 두 게이트 최종 → Commit `docs(prompting): legacy 이관 문서 동기화`.

## Self-Review

- 스펙 §2 결정 1~8 → Task 2(②·hashing·models/policy 축소·LocalPromptRegistry), Task 5(승격·Port), Task 6(LegacySplitPromptCompiler), Task 7(r5 전용화·테스트 이동·hex), Task 8(문서). §7 경계 → Task 2·5·7의 hex/layout 테스트. §8 검증 → 각 Task의 게이트.
- Task 3·4는 Task 2에 흡수(번호는 유지). 실행 시 Task 2가 크므로 구현자에게 inventory를 브리프로 넘기고, 이동은 `git mv`로.
