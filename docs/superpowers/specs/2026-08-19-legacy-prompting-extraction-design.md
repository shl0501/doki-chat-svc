# legacy 프롬프트 컴파일 경로 이관 — `split.py`를 r5 전용으로, 결합형 파이프라인은 eval `legacy/`로

- 작성일: 2026-08-19
- 상태: 구현 완료 (2026-08-19)
- 전제 코드: `main` @ `e27d86c` (프롬프트·코드 분리 사이클 머지 직후)
- 선행: `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`(§2-8이 "legacy 컴파일 경로·mirror는 이동하지 않는다"고 미뤄 둔 항목을 이 문서가 처리한다),
  `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md`(`legacy/`가 eval 패키지에 있는 이유와 규칙: 서빙 `tests/`는 eval을 import하지 않는다, eval tests는 서빙을 import해도 된다)
- 후속: 없음(이 문서로 `domain/prompting`은 r5 전용이 된다).

## 1. 목표

프롬프트·코드 분리 사이클 뒤에도 서빙 domain `domain/prompting/`에는 서빙이 도달하지 않는 코드가 두 층 남아 있다.

| 층 | 어디 | 크기 | 누가 쓰나 |
|---|---|---|---|
| ① split legacy 갈래 | `split.py`의 `compile_dialogue/compile_assessment/compile_final_dialogue` 중 `isinstance(persona, PersonaSpecV5)`가 거짓인 본문 + `_LEGACY_SERVICE_CONTRACTS`·`_assessor_contract*`·`_first_date/_some_date_assessor_contract`·`_r5_assessor_contract`·`_scene_contract`·`_final_settlement_contract`·legacy 상수/버전표/ctor knob 3개·`SHOW_BEGINS_TURN_BLOCKS` | ~700줄 | eval Golden r3/r4 러너, Langfuse mirror, 서빙 tests의 legacy 절반 |
| ② 결합형(PromptIR) 파이프라인 | `frames.py` 전체, `builder.py`, `compiler.py`(단 `hash_messages`는 서빙 필수), `policy.py`의 `BehaviorPolicyCompiler`, `models.py`의 `PromptBundle/PromptBuildInput/PromptIR/CompiledPrompt`, `adapters/content/local_registries.py`의 `LocalPromptRegistry` | ~900줄 | eval `legacy/author_turn.py`, `live.py`, `chapter_live.py`, Langfuse mirror, 서빙 tests 3파일 |

서빙(`application`, workers, `adapters/http`)은 어느 층에도 도달하지 않는다(`resolve_persona_v5`가 r5만 통과시킨다). 한 줄: **`domain/prompting`은 r5 wire만 알고, r3/r4·PromptIR 시대의 코드와 테스트는 전부 `relationship_quest_eval/legacy/`로 간다. wire는 r5·legacy 둘 다 byte-동일.**

## 2. 확정 결정 (2026-08-19)

1. **이관 범위 = ①+② 전부.** `PersonaSpec`(flat 데이터 타입)·`ReactionRule`·`registry.parse_persona`는 서빙에 남는다 — 발행 로더와 resolver가 quest가 pin한 옛 persona를 "legacy persona"로 거절하려면 flat 스키마를 파싱할 수 있어야 한다(`content_cli/loader.py::_persona_v5`, `domain/content/resolvers.py::resolve_persona_v5`).
2. **서빙 `SplitPromptCompiler`는 r5 전용.** `compile_*`는 `PersonaSpecV5`만 받고 `relationship_profile`이 필수다. legacy ctor knob 3개(`assessor_prompt_version`, `first_date_assessor_prompt_version`, `some_date_assessor_prompt_version`) 삭제. `assessment_current_turn_text`의 v1 특례(`prompt_version == ASSESSOR_PROMPT_VERSION` → 매트릭스 생략) 삭제. `dialogue_turn_block`의 `SHOW_BEGINS_TURN_BLOCKS` 폴백 삭제(v1 번들이 beat 키를 안 가지면 오류 — 현행 v1 ch2 번들은 키를 가진다).
3. **eval의 `LegacySplitPromptCompiler`는 옛 다형 컴파일러의 재배치다.** `PersonaSpecV5`면 내부에 든 서빙 `SplitPromptCompiler`에 위임하고, flat `PersonaSpec`이면 이관된 r3/r4 본문으로 컴파일한다. eval의 기존 호출부(`cli._split_compiler_for`, live 러너, mirror, blueprint)는 이 클래스로 갈아끼우기만 하면 되고, `ChapterModelPipeline`에는 서빙 컴파일러와 같은 인터페이스로 들어간다.
4. **`ChapterModelPipeline`(application)은 persona 다형을 유지**하고, `prompt_compiler` 타입만 Protocol(`SplitPromptCompilerPort`)로 받는다. eval Golden r3/r4 러너가 서빙 파이프라인(repair·guard·verifier)을 그대로 쓰는 것이 Golden의 의미다. 파이프라인 안에 프롬프트 문장은 없다.
5. **공유 헬퍼는 공개 이름으로 승격**해 legacy 컴파일러가 `_private`를 건너 import하지 않게 한다: `dialogue_output_contract(frame)`, `dialogue_turn_block(...)`, `reason_axis_matrix(rules, *, intro)`, `compiled_prompt(...)`(← `_compiled`), `r5_prompt_version_for(...)`(← `_r5_prompt_version_for`; `application/run_support.py`가 이미 import). `assessment_current_turn_text`·`split_repair_messages`·`compiler_for_bundle`은 이미 공개.
6. **`hash_messages`는 새 `domain/prompting/hashing.py`로.** `compiler.py`·`builder.py`·`frames.py`는 서빙에서 삭제된다. `policy.py`에는 `meeting_context_fact`만 남는다. `models.py`에는 `ChatRole/SpeechLevel/ChatMessage/ReactionRule/PersonaSpec`만 남는다. `domain/prompting/__init__.py`는 docstring만(현재 export하는 8개 이름은 어디서도 패키지 루트로 import되지 않는다).
7. **wire byte-동일 두 겹.** r5 = `tests/fixtures/prompt_hashes/served-wire.json`(불변). legacy = `tests/fixtures/prompt_hashes/legacy-r4.json`(eval fixtures로 이동, 해시 불변) + `tests/fixtures/prompt_golden/core-dating-v1.json`(PromptIR wire, eval로 이동) + eval Langfuse mirror byte 테스트(`test_langfuse_*_prompt_gateway.py`). live 호출 0.
8. **legacy 테스트는 eval tests로 이동**(재배선 아님 — 서빙 `tests/`는 eval을 import할 수 없다). 데이터(`data/prompts/*.json` 결합형 prompt bundle 18개, `data/personas/*-r1..r4.json`)는 제자리.

## 3. 목표 레이아웃

```text
src/relationship_quest_chat/domain/prompting/
├─ __init__.py            # docstring만
├─ models.py              # ChatRole, SpeechLevel, ChatMessage, ReactionRule, PersonaSpec
├─ hashing.py             # hash_messages (신규; compiler.py에서 분리)
├─ policy.py              # meeting_context_fact만
├─ registry.py            # parse_persona (불변)
├─ modular_models.py, modular_frames.py, relationship_profiles.py, bundles.py, frame.py  (불변)
└─ split.py               # r5 전용 (~1,100줄): *PromptInput, SplitCompiledPrompt, UserFinalMessagePrompt,
                          #   SplitPromptCompiler(_compile_modular_*, compile_user_final_message, repair_messages),
                          #   split_repair_messages, compiler_for_bundle, r5_prompt_version_for,
                          #   dialogue_output_contract, dialogue_turn_block, assessment_current_turn_text,
                          #   reason_axis_matrix, compiled_prompt, R5_* 상수·_R5_* 표, _assessment_response_schema
                          # 삭제: frames import, legacy 상수 블록, legacy 갈래 3개, _LEGACY_*, _assessor_contract*,
                          #   _first_date/_some_date_assessor_contract, _r5_assessor_contract, _reason_vocabulary_lines,
                          #   _V3_*, _service_contract_for, _dialogue_service_contract, _final_settlement_contract,
                          #   _scene_contract, _validate_legacy_context, _format_activity_candidates,
                          #   _dialogue_prompt_version_for, _final_dialogue_prompt_version_for, SHOW_BEGINS_TURN_BLOCKS,
                          #   ctor knob 3개

src/relationship_quest_chat/adapters/content/local_registries.py
                          # LocalPersonaRegistry, LocalRelationshipProfileRegistry, LocalModelConfigRegistry만
                          # (LocalPromptRegistry 이동)

packages/relationship-quest-eval/src/relationship_quest_eval/legacy/
├─ prompt_models.py       # PromptBundle, PromptBuildInput, PromptIR, CompiledPrompt (← models.py)
├─ frames.py              # 서빙 frames.py 전체 (render_persona, render_service_contract v1~v11, render_author_frame,
│                         #   acceptance_prefills, PROMPT_FRAME_VERSION_*, render_output_contract, render_turn_instruction*,
│                         #   render_repair_instruction, render_canonical_facts, …)
├─ prompt_builder.py      # PromptBuilder (← builder.py)
├─ prompt_compiler.py     # OpenAICompatiblePromptCompiler, PromptCompiler, build_prompt_compiler, COMPILER_VERSION (← compiler.py)
├─ behavior_policy.py     # BehaviorPolicyCompiler, RELATIONSHIP_POLICY_VERSION (← policy.py)
├─ local_prompt_registry.py  # LocalPromptRegistry (← adapters/content/local_registries.py)
└─ split_compiler.py      # LegacySplitPromptCompiler + legacy 상수/버전표/텍스트 빌더 + SHOW_BEGINS_TURN_BLOCKS
                          #   + legacy_assessment_current_turn_text (v1 특례 포함) + legacy_dialogue_turn_block(폴백 포함)
```

## 4. `LegacySplitPromptCompiler` 계약

```python
class LegacySplitPromptCompiler:
    """r3/r4(flat PersonaSpec) 컴파일 + PersonaSpecV5는 서빙 SplitPromptCompiler에 위임.
    ChapterModelPipeline이 요구하는 SplitPromptCompilerPort를 그대로 만족한다."""
    def __init__(self, *, bundle, frame, chapter_definition=None,
                 assessor_prompt_version=DEFAULT_ASSESSOR_PROMPT_VERSION,
                 first_date_assessor_prompt_version=DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
                 some_date_assessor_prompt_version=SOME_DATE_ASSESSOR_PROMPT_VERSION,
                 assessor_vocabulary=None, writer_register=None, assessor_model_config_version=None): ...
    frame / assessor_vocabulary / dialogue_model_config_version  # 위임
    compile_dialogue / compile_assessment / compile_final_dialogue  # V5 → self._r5.…, flat → legacy 본문 (byte 동일)
    repair_messages / compile_user_final_message                   # 위임
```

- 내부 `self._r5 = SplitPromptCompiler(bundle=, frame=, chapter_definition=, assessor_vocabulary=, writer_register=, assessor_model_config_version=)`.
- legacy 본문은 서빙의 공개 헬퍼(`dialogue_output_contract`, `dialogue_turn_block`은 폴백이 필요하므로 자체 `legacy_dialogue_turn_block`, `reason_axis_matrix`, `compiled_prompt`, `SplitCompiledPrompt`, `*PromptInput`, `render_field`)와 자기 모듈의 텍스트 빌더·`legacy/frames.py`(`render_author_frame(V3)`, `render_persona`, `acceptance_prefills(V3)`)를 쓴다.
- ctor 검증(허용 버전 집합), `_validate_legacy_context`, `assessor_model_config_version` 폴백은 현행 그대로 옮긴다.
- 팩토리 `compiler_for_bundle_legacy(bundle, frame, *, chapter_definition=None, **kwargs)`(eval)를 두어 `cli._split_compiler_for`가 knob을 그대로 넘긴다.

## 5. `SplitPromptCompilerPort` (서빙 `ports/prompt_compiler.py`, 신규)

`ChapterModelPipeline`이 요구하는 것만: `frame`, `dialogue_model_config_version`, `assessor_vocabulary`, `compile_dialogue(...)`, `compile_assessment(...)`, `compile_final_dialogue(...)`, `repair_messages(...)`, `compile_user_final_message(...)`. `SplitPromptCompiler`와 `LegacySplitPromptCompiler`가 구조적으로 만족한다(Protocol, 상속 없음). `ChapterModelPipeline(prompt_compiler: SplitPromptCompilerPort)`. persona 파라미터 타입은 `PersonaSpec | PersonaSpecV5` 유지(결정 4).

## 6. 이동 대상 테스트·fixture

| 서빙 → eval tests | 내용 |
|---|---|
| `tests/test_prompt_compiler.py`, `tests/test_prompt_frames.py`, `tests/test_prompt_golden_wire.py`, `tests/test_some_date_stub_pipeline.py` | 파일 전체 이동(`packages/relationship-quest-eval/tests/legacy/` 하위 또는 같은 이름) |
| `tests/test_split_prompting.py` | r4 `_persona()`를 쓰는 테스트 전부(38개 호출부) → eval `test_legacy_split_prompting.py`; 서빙에는 r5·상수·컴파일러 계약 테스트만 남김. `test_split_module_source_does_not_hardcode_the_character_name`(split.py 소스 검사)은 서빙에 남고, eval에 `legacy/split_compiler.py`용 사본 |
| `tests/test_assessor_v3_prompt.py` | legacy 렌더 테스트(`_assessor_contract*`, `_r5_assessor_contract` 5개) → eval; r5 2개는 서빙 잔류 |
| `tests/test_split_generation.py` | r4 `_persona()` 테스트 7개 → eval `test_legacy_split_generation.py`(서빙 `ChapterModelPipeline` + `LegacySplitPromptCompiler`) |
| `tests/test_modular_split_prompting.py` | `_r4()` 테스트 2개 → eval |
| `tests/fixtures/prompt_hashes/legacy-r4.json`, `tests/fixtures/prompt_golden/core-dating-v1.json` | eval fixtures로 이동(내용 불변) |
| 잔류 | `tests/test_content_parsers.py`·`test_modular_persona.py`(flat 파싱 계약), `test_legacy_path_retired.py`(quest-v1 콘텐츠 펜스; `_LEGACY_SERVICE_CONTRACTS` 문자열은 펜스 목록에서 제거) |

## 7. 경계 고정

- `tests/test_hexagonal_boundaries.py`: `domain/prompting/{frames,builder,compiler}.py` 부재; 서빙 `src/`에 `PromptIR|PromptBuilder|OpenAICompatiblePromptCompiler|BehaviorPolicyCompiler|render_service_contract|_LEGACY_SERVICE_CONTRACTS|LegacySplitPromptCompiler` 이름 없음; `domain/prompting/split.py`에 `PersonaSpec`(flat) import 없음; 기존 "서빙은 `relationship_quest_eval*` import 금지" 유지.
- eval `tests/test_package_layout.py::test_legacy_package_lives_in_eval`에 새 모듈 7개 추가.

## 8. 검증

- 두 게이트(`scripts/gate_serving.sh`, `scripts/gate_evaluation.sh`) — 합계 보존(이동한 테스트 수만큼 서빙↓ eval↑).
- `tests/test_served_wire_snapshot.py`(r5) 불변 통과; eval `legacy-r4.json` 해시·PromptIR golden·mirror byte 테스트 통과(legacy).
- pg 불필요(스키마·콘텐츠 무변경). live 호출 0.

## 9. 범위 밖

- `PersonaSpec`/`parse_persona` flat 파싱 제거, `data/prompts/`·옛 persona 파일 이동, 프롬프트 문구 변경, `ChapterModelPipeline` V5 전용화, Langfuse mirror의 재등록.

## 10. 마이그레이션 순서

A. 안전망 확인(서빙 스냅샷·legacy-r4·golden·mirror 테스트가 현재 green) → B. eval `legacy/`에 ②(prompt_models·frames·prompt_builder·prompt_compiler·behavior_policy·local_prompt_registry) 신설 + eval 호출부 전환 + 서빙 `hashing.py` 분리 → 서빙 `frames/builder/compiler` 삭제·`policy/models/local_registries` 축소 → C. 서빙 헬퍼 공개 승격 + `SplitPromptCompilerPort` → D. eval `legacy/split_compiler.py`(LegacySplitPromptCompiler) 신설, eval 호출부 전환 → E. `split.py`에서 legacy 갈래·텍스트·상수·knob 삭제, r5 전용 시그니처 → F. 테스트·fixture 이동, 경계 테스트, 문서(CLAUDE.md §5·§7, eval split 스펙 §16 매핑, 작업일지).

## 11. 완료 기준

- [x] `domain/prompting/split.py`에 flat `PersonaSpec` 분기·legacy 상수·텍스트 빌더가 없다(grep 0건); `frames.py`·`builder.py`·`compiler.py` 부재.
- [x] `application/`·`adapters/`·workers는 `relationship_quest_eval*`를 import하지 않고, `SplitPromptCompilerPort`로만 컴파일러를 받는다.
- [x] eval `legacy/`에 신규 7모듈; eval 호출부(src 21파일)가 서빙의 legacy 이름을 더 이상 import하지 않는다.
- [x] r5 스냅샷·legacy-r4 해시·PromptIR golden·mirror byte 테스트 전부 불변 통과.
- [x] 두 게이트 green, 테스트 합계 보존(±이 사이클 추가분) — 서빙 994 passed/163 skipped, 평가 902 passed(직전 baseline 1060/163 + 819 = 1879, 합계 1896).
