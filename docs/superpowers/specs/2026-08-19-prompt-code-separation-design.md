# 프롬프트·코드 분리 — `prompt_frame` kind, 이중 원천 제거, 재발급 CLI

- 작성일: 2026-08-19
- 상태: 설계 승인(2026-08-19), 구현 대기
- 전제 코드: `main` @ `ea8177e`
- 선행: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`(콘텐츠 kind·publish·pin 규율 — 이 문서는 그 kind 목록에 `prompt_frame` 하나를 더한다),
  `docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md`
- 후속: 프롬프트 **문구** 개선(구어체·작가 프레임 다듬기 등)은 이 분리가 끝난 뒤 새 frame/번들 revision으로 진행한다. 이 사이클은 wire를 한 바이트도 바꾸지 않는다.

## 1. 목표

2026-08-19 감사 결과, 서빙 프롬프트는 세 층에 흩어져 있다.

| 층 | 어디 | 편집 방식 |
|---|---|---|
| ① 콘텐츠 | `data/split_prompt_bundles/*.json`(역할별 `contract`·`responseContexts`·`beatInstructions`), persona·profile·chapter asset·chapter definition | 새 revision + `publish` |
| ② 파이썬 고정 블록 | `domain/prompting/split.py`·`frames.py`·`modular_frames.py`, `application/chapter_generation.py` | 코드 수정 |
| ③ 가드·라우터 어휘 | `chapter_output_contracts.py`, `turn_proposal_validation.py`, `chapter/*_router.py` | 코드 수정 + Golden |

문제는 두 가지다.

1. **①이 완전한 정본이 아니다.** 실제 wire의 절반(작가 프레임 "played by you", `[SPOKEN_REGISTER_NORM]`, `[PARTNER_NAME]`, `[BEHAVIOR_LOOP_APPLICATION]`, `[PAST_TO_CURRENT_CONTEXT_RULES]`, `[PRIOR_TRANSCRIPT_ASSESSMENT_BOUNDARY]`, `[FINAL_ACT_PRIORITY]`, 세 output contract, `[NORMAL_DIALOGUE_TURN]`, `[WRITE_FINAL_TURN]`, `[ONE_SHOT_OUTPUT_REPAIR]`, 최종 행동 대필(ghostwriter) 역할 전체)이 ②에 있고, 번들의 `promptVersion`은 이 절반을 명명하지 않는다.
2. **①마저 ②와 이중 원천이다.** `tests/test_published_assessor_vocabulary.py:84`가 발행 번들의 `assessment.contract`와 파이썬 `_r5_assessor_contract(..., "v3")` 렌더의 byte-일치를 강제한다. 번들 JSON을 고치면 `split.py`도 똑같이 고쳐야 게이트가 통과한다.

그 결과 한 줄 프롬프트 변경 = 번들 새 revision + chapter_definition 새 revision + quest 새 revision + pointer + 테스트 revision 이름 갱신 + (assessor면) `split.py` 동시 수정. 외부 프롬프트 작가가 코드 손대지 않고 PR을 올릴 수 없고, `split.py`(1792줄, 최근 한 달 27커밋)가 프롬프트·코드 양쪽의 충돌 지점이다.

한 줄: **문장은 콘텐츠, 라벨·순서·파생표는 코드.** ②의 문장을 새 공유 kind `prompt_frame`으로 옮기고, ①↔② byte-일치 테스트 방향을 없애고, 재발급 체인을 CLI 한 번으로 줄인다. wire는 byte-동일.

## 2. 확정 결정 (2026-08-19, 재논의 금지)

1. **협업자는 git JSON 편집 + PR.** 도구는 CLI 수준, 어드민 UI는 범위 밖.
2. **이관 위치 = 새 공유 kind `prompt_frame`.** 번들마다 내장하지 않는다(공통 문구 1줄 = 6번들 재발급이 되므로).
3. **바인딩 = 번들 스키마 v2의 `frameRevision`.** 프롬프트 wire의 정체성이 번들 하나에 모인다.
4. **wire byte-동일 순수 리팩터.** pointer-현행 6챕터의 컴파일 해시가 전후 동일해야 통과. live 호출 0, Golden 재실행 불필요.
5. **v1 번들(기존 run·eval)의 frame = 고정 revision `split-frame-r5-v1`을 소스에서 로드.** 코드에 프롬프트 상수를 남기지 않는다(shim 없음).
6. **재발급은 `relationship-quest-content bump` CLI로.** 문서만으로 끝내지 않는다.
7. **서빙 wire 스냅샷 fixture는 상시 유지 + 재생성 스크립트.**
8. **legacy(r3/r4) 컴파일 경로와 Langfuse mirror는 이동하지 않는다.** eval 14파일이 `split.py` 렌더를 import하고, 서빙 경로에서 상수가 빠지면 hot-spot은 그 자체로 해소된다. (2026-08-19 후속 사이클에서 이관 완료: `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`)
9. **가드·라우터 어휘는 코드에 남긴다**(ch3 `ConfessRouter` 파라미터화 포함 범위 밖). 대신 프롬프트 작가용 문서에 표로 노출한다.

## 3. `prompt_frame` kind

### 3.1 파일과 스키마

`data/prompt_frames/split-frame-r5-v1.json`, `schemaVersion: "prompt-frame-v1"`, revision 필드 `promptFrameRevision`(파일명과 일치). pointer 없는 kind(persona와 같음). 첫 revision의 본문은 현행 파이썬 상수와 **byte 동일**하다(아래 3.2 원천 표).

```json
{
  "schemaVersion": "prompt-frame-v1",
  "promptFrameRevision": "split-frame-r5-v1",
  "writer": {
    "authorFrame": "...{character_name}...",
    "acceptance": {"author": "I'm Iris. I'd like that.", "service": "...", "output": "..."},
    "spokenRegisterNorm": "[SPOKEN_REGISTER_NORM]\n...",
    "partnerNameBlock": "[PARTNER_NAME]\n상대 이름: {user_display_name}. ...",
    "loopApplicationRules": "[BEHAVIOR_LOOP_APPLICATION]\n- ...",
    "dialogueOutputContract": "[STRUCTURED_OUTPUT_CONTRACT: {schema_version}]\n...",
    "normalTurnBlock": "[NORMAL_DIALOGUE_TURN]\n사용자의 방금 말에 직접 반응해 {character_name}이 ..."
  },
  "context": {
    "pastToCurrentRules": "[PAST_TO_CURRENT_CONTEXT_RULES]\n..."
  },
  "assessment": {
    "archiveBoundary": "[PRIOR_TRANSCRIPT_ASSESSMENT_BOUNDARY]\n...",
    "reasonAxisMatrixIntro": "[REASON_AXIS_MATRIX]\nimpact를 반환하기 전에 ...",
    "currentTurnTail": "위의 현재 턴에서 사용자 발화가 ... 구조화해 반환한다."
  },
  "finalDialogue": {
    "loopPriority": "[FINAL_ACT_PRIORITY]\n...",
    "outputContract": "[STRUCTURED_OUTPUT_CONTRACT: {schema_version}]\nschemaVersion, requiredCharacterAct, dialogue만 반환한다. requiredCharacterAct는 반드시 {required_act}다. ... {character_name}의 말로 ...",
    "responseFocusTemplate": "이 대사는 {response_focus}이다.",
    "writeFinalTurn": "[WRITE_FINAL_TURN]\n확정된 requiredCharacterAct를 ..."
  },
  "repair": {
    "oneShotOutputRepair": "[ONE_SHOT_OUTPUT_REPAIR]\n직전 출력의 위반 코드는 {codes}다. 위반 위치와 원인: {violation_details}. ..."
  },
  "userFinalMessage": {
    "system": "당신은 연애 게임에서 플레이어가 누른 최종 행동 버튼을 ...",
    "userTemplate": "[FINAL_ACTION]\n상대 이름: {character_display_name}\n반드시 표현할 행동: {action_instruction}\n대화 기록(JSON): {transcript_json}",
    "repair": "직전 출력은 최종 행동 대필 계약을 위반했다. ...",
    "actionInstructions": {
      "USER_PROPOSE_ACTIVITY": "{character_display_name}에게 다음에 {activity_display_name}에 함께 가자고 명시적으로 제안한다",
      "USER_CONFIRM_MUTUAL_INTEREST": "{character_display_name}에게 호감이 있음을 밝히고 앞으로도 계속 만나고 싶다고 말한다",
      "USER_CONFESS": "{character_display_name}을 좋아한다고 고백하고 연인이 되자고 명시적으로 말한다"
    },
    "defaultActivityDisplayName": "뮤지컬"
  }
}
```

### 3.2 원천 표 (현행 코드 → frame 필드)

| frame 필드 | 현행 원천 | 쓰는 역할 |
|---|---|---|
| `writer.authorFrame` | `frames.py:74-98` `render_author_frame(V5)` (영문+한글, `Iris` 리터럴 포함) | dialogue·final |
| `writer.acceptance.*` | `frames.py:53-55` `*_ACCEPTANCE_V2` | dialogue·final |
| `writer.spokenRegisterNorm` | `split.py:1128` `_R5_SPOKEN_REGISTER_NORM` | dialogue·final (`writerRegister=v2`일 때만) |
| `writer.partnerNameBlock` | `split.py:1136` `_r5_partner_name_block` | dialogue·final (v2 + 이름 있을 때) |
| `writer.loopApplicationRules` | `modular_frames.py:234` | dialogue |
| `writer.dialogueOutputContract` | `split.py:1043` `_dialogue_output_contract` | dialogue (r5 + legacy 양쪽) |
| `writer.normalTurnBlock` | `split.py:1178` `_dialogue_turn_block` beat 없음 분기 | dialogue |
| `context.pastToCurrentRules` | `modular_frames.py:197-208` | 3역할 |
| `assessment.archiveBoundary` | `modular_frames.py:247` | assessor |
| `assessment.reasonAxisMatrixIntro` | `split.py:1265-1267` 라벨+도입 2문장 (행은 코드 파생) | assessor |
| `assessment.currentTurnTail` | `split.py:1245-1247` | assessor (r5 + legacy) |
| `finalDialogue.loopPriority` | `modular_frames.py:257` | final |
| `finalDialogue.outputContract` | `split.py:828-834` 인라인 | final |
| `finalDialogue.responseFocusTemplate` | `split.py:1227` `f"이 대사는 {focus}이다."` | final (`responseFocus` 있을 때) |
| `finalDialogue.writeFinalTurn` | `split.py:862-866` 인라인 | final |
| `repair.oneShotOutputRepair` | `chapter_generation.py:140-145` `split_repair_messages` | 3역할 repair |
| `userFinalMessage.*` | `chapter_generation.py:480-490`, `:514-515`, `:776-792` | ghostwriter |

### 3.3 코드에 남는 것 (구조)

- 섹션 라벨이 **가변·파생 내용을 감싸는** 경우: `[PAST_CHAPTER_START/END: id]`, `[CURRENT_BEAT / WRITE_CURRENT_TURN]`, `[SHOW_BEGINS_TURN: variant]`, `[CURRENT_COMMITTED_TURN]`, `[FINAL_SETTLEMENT_CONTRACT]` 헤더와 `outcome=`/`requiredCharacterAct=`/`responseContext=` 행.
  - 2026-09-02 갱신: `[FIXED_PERSONA_R5: …]`와 persona 섹션 라벨 18개, `[CURRENT_CHAPTER_RELATIONSHIP_PROFILE]`류 컨텍스트 라벨(현재 장면·만남 맥락·장면 경계·activity 후보 포함)은 frame의 옵셔널 `context.characterContext` 블록으로 옮겼다(`split-frame-r5-v10`부터 저작). 블록이 없는 구 frame(v1–v9)은 `DEFAULT_CHARACTER_CONTEXT_FRAME`(코드 기본값, 이전 하드코딩 문구와 byte 동일)으로 렌더한다. 플레이스홀더 허용 집합은 다른 frame 필드와 같은 파서 규약(§3.4)을 따른다.
- `[REASON_AXIS_MATRIX]`의 **행**(`RelationshipRuleSet`에서 파생 — validator와 같은 표를 보여주는 것이 목적이므로 코드가 맞다).
- 메시지 순서·역할(system/user/assistant) 배치, 응답 JSON 스키마(`chapter_output_contracts.py`), 플레이스홀더 치환.
- 라벨이 고정 산문과 한 덩어리인 경우(`[SPOKEN_REGISTER_NORM]\n…` 등)는 산문과 함께 frame에 둔다 — 원문 그대로 옮겨 byte-동일을 지키기 위해서다.

### 3.4 플레이스홀더 규약

`{name}` 형식, 필드별 허용 집합을 파서가 강제한다(허용 밖 이름·짝 안 맞는 중괄호 → `PromptFrameError`, 필수 이름 누락도 오류). 치환은 `str.format`이 아니라 선언된 이름만 바꾸는 안전 치환이며 값 안의 중괄호는 손대지 않는다.

| 필드 | 허용 플레이스홀더 |
|---|---|
| `writer.authorFrame`, `writer.normalTurnBlock` | `character_name` (필수) |
| `writer.partnerNameBlock` | `user_display_name` (필수) |
| `writer.dialogueOutputContract` | `schema_version` (필수) |
| `finalDialogue.outputContract` | `schema_version`, `required_act`, `character_name` (필수) |
| `finalDialogue.responseFocusTemplate` | `response_focus` (필수) |
| `repair.oneShotOutputRepair` | `codes`, `violation_details` (필수) |
| `userFinalMessage.userTemplate` | `character_display_name`, `action_instruction`, `transcript_json` (필수) |
| `userFinalMessage.actionInstructions.*` | `character_display_name` (필수), `activity_display_name` (`USER_PROPOSE_ACTIVITY`만) |
| 그 외 필드 | 없음 (`{`·`}` 등장 시 오류) |

### 3.5 파서·모델

`domain/prompting/frame.py`: `PromptFrame`(frozen dataclass, `source_digest` 포함), `parse_prompt_frame(key, payload, digest)`, `PromptFrameError`. `bundles.py`와 같은 `_exact` 필드 집합 검사. 파일 IO 없음(hex 규칙).

## 4. 번들 스키마 v2와 바인딩

- `split-prompt-bundle-v2` = v1 필드 전부 + `frameRevision`(필수, 비어 있지 않은 텍스트). `parse_split_prompt_bundle`은 v1·v2 둘 다 받고, `SplitPromptBundle.frame_revision: str | None`(v1이면 `None`).
- v1 번들의 frame: `LEGACY_IMPLICIT_FRAME_REVISION = "split-frame-r5-v1"`(`bundles.py` 상수, 불변 revision id — pointer가 아니므로 pin 규율 위반이 아니다). `resolve_quest_chapter`가 `bundle.frame_revision or LEGACY_IMPLICIT_FRAME_REVISION`을 소스에서 로드한다.
- `ResolvedChapterContent.prompt_frame: PromptFrame` 추가. `content_revisions`에는 **v2 번들일 때만** `"prompt_frame": frame.revision` slot을 넣는다(v1 번들 run은 slot 없음 → 기존 run의 closure 비교(`chapter_assets.py:87-96`)가 그대로 성립).
- `domain/content/run_pins.py`: `PIN_SLOT_KINDS["prompt_frame"] = "prompt_frame"` 추가. `REQUIRED_V2_SLOTS`에는 넣지 않는다(기존 v2 run 호환).
- 콘텐츠 저장소: `ports/content_registry.py` `CONTENT_KINDS += ("prompt_frame",)`, `adapters/content/file_source.py` `KIND_DIRECTORIES["prompt_frame"]="prompt_frames"`, `KIND_REVISION_FIELDS["prompt_frame"]="promptFrameRevision"`; pg는 generic 테이블이라 코드 변경 없음. **migration `0012_prompt_frame_kind`**: `content.content_kinds`에 `prompt_frame` 행 삽입(FK RESTRICT라 없으면 publish가 거절한다). `content_cli/loader.py` 교차참조: v2 번들의 `frameRevision`이 트리에 존재, frame 파싱 성공.
- 컴파일러: `SplitPromptCompiler(bundle=..., frame=..., ...)` — `frame` 필수(번들과 같은 규율, 없으면 `ValueError`). `compiler_for_bundle(bundle, frame, ...)`. `SplitCompiledPrompt`에 선택 필드 `prompt_frame_revision`·`prompt_frame_digest`(기본 `None`)를 더해 trace metadata로 내보낸다(관측 전용 — `prompt_hash`는 `hash_messages(messages)`라 영향 없고, run의 `generation_pins` 필드 집합(`run_pins.py`)은 바꾸지 않는다).
- 생성 경로: `application/pipeline.py`(`PipelineFactory`)·`application/run_support.py`가 `resolved.prompt_frame`을 넘긴다. eval의 `cli.py::_split_compiler_for`, `split_chapter_live.py`, `local_prompt_blueprint.py`, `causal_challenge_execution.py`, `tests/content_contracts.py::split_compiler`도 같은 방식.
- **repair·ghostwriter 조립을 컴파일러로 이동**: `SplitPromptCompiler.repair_messages(base_messages, invalid_payload, validation_details)`, `SplitPromptCompiler.compile_user_final_message(...)`. `chapter_generation.py`의 `split_repair_messages`·`_terminal_action_instruction`·인라인 문자열은 삭제하고 컴파일러를 호출한다. 이로써 `application/`에는 LLM에 가는 한국어 문장이 0개다.
- `writerRegister` 의미 불변: `v1` = norm·이름 블록 미포함(legacy·eval A/B), `v2` = 포함. 텍스트는 frame이 주고 포함 여부만 knob이 정한다.
- `frames.py`는 손대지 않는다(legacy r3/r4 `compile_dialogue` 분기와 eval mirror가 `render_author_frame(V3)`·`render_persona`를 계속 쓴다). `_r5_author_frame_text`만 `frame.writer.authorFrame`을 읽도록 바꾼다. `acceptance_prefills(V5)` 호출은 `frame.writer.acceptance`로 대체.

## 5. (a) 이중 원천 제거

1. `tests/test_published_assessor_vocabulary.py::test_han_bundle_contract_is_the_compiler_v3_render` 삭제. 번들 `assessment.contract`가 서빙 SSOT다.
2. 같은 파일의 나머지 검사(vocab `v3`, 규칙표 `relationship-rules-v2`, promptVersion 접미 `-turn-assessor-r5-v2`, 13코드 전부 포함)는 **pointer-현행 챕터를 순회**하도록 다시 쓴다 — `EXPECTED_BUNDLES`·quest revision 이름 하드코딩 제거. 파일명은 `tests/test_served_bundle_invariants.py`로 바꾼다(검사 대상이 "어휘 승격 상태"가 아니라 "발행 번들 불변식"이 됐으므로).
3. "pin된 규칙표(`relationshipRuleSetVersion`)의 모든 reason code가 `assessment.contract` 본문에 등장"을 `content_cli/loader.py::validate_tree`로 옮긴다 → publish와 `verify`가 강제한다. 파일 로드(`FileContentSource`)는 강제하지 않는다(파서는 스키마만, 교차 불변식은 loader — 기존 분담 유지).
4. `split.py`의 `_assessor_contract`, `_assessor_contract_v3`, `_first_date_assessor_contract`, `_some_date_assessor_contract`, `_r5_assessor_contract`, `_reason_vocabulary_lines`, `_V3_NEW_REASON_RULES`, `_V3_AXIS_PRIORITY_RULES`, `_LEGACY_SERVICE_CONTRACTS`, `_LEGACY_FINAL_RESPONSE_FOCUS`, `_final_settlement_contract`, `_scene_contract`, `SHOW_BEGINS_TURN_BLOCKS`는 **유지**하되, 그 구역 위에 한 블록 주석으로 "legacy(r3/r4) 컴파일 분기와 Langfuse mirror 전용. 서빙 r5 wire의 정본은 발행 번들·frame이다. 이 텍스트를 고쳐도 서빙은 바뀌지 않는다"를 박는다. `SHOW_BEGINS_TURN_BLOCKS` 폴백은 v2 번들에서는 쓰지 않는다 — beat 챕터인데 `beatInstructions`에 `<beatId>.<variant>` 키가 없으면 컴파일 **오류**이고, `validate_tree`가 "chapter_definition의 beat마다 번들 `beatInstructions`에 `WITH_SELECTION`/`DEFAULT_PICK` 키 존재"를 교차 검증한다(현행 6번들 중 beat 챕터는 `first-date-musical-r5-v3` 하나이고 키가 있다). v1 번들은 그대로(폴백 유지).
5. `tests/test_assessor_v3_prompt.py`·`tests/test_split_prompting.py`의 legacy 렌더 고정 테스트는 유지한다(legacy 경로가 안 움직였다는 증거).

## 6. (c) 재발급 CLI `bump`

`relationship-quest-content bump --data-dir data [--bundle CHAPTER_ID=REVISION]... [--frame REVISION] [--write]`

- 입력 leaf 두 종류: `--bundle`은 저작자가 이미 만든 새 번들 revision 파일을 챕터에 연결한다. `--frame`은 pointer-현행 챕터 중 그 frame을 아직 참조하지 않는 번들마다 새 번들 revision(현행 복사 + `schemaVersion: v2` + `frameRevision`)을 만든다.
- 체인 재발급: pointer(quest) → quest binding → chapter_definition. 각 leaf 위의 chapter_definition 새 revision(복사 + `chapterRevision`·`splitPromptBundleRevision` 갱신), quest 새 revision(복사 + `questRevision` + 해당 binding `chapterRevision` 갱신 — **같은 quest는 여러 챕터가 바뀌어도 1회**), pointer 갱신.
- 다음 revision 이름 = 현행 이름의 마지막 `-([a-z]*)(\d+)$` 숫자 +1(`first-meeting-generic-r5-v4`→`-v5`, `wang-first-meeting-night-store-r2`→`-r3`, `first-meeting-cafe-han-musical-v2`→`-v3`, `han-seoyun-quest-v3`→`-v4`). 그 이름이 이미 존재하면 **중단**(다른 사람이 같은 번호를 잡은 동시 작업을 조기 감지). 다른 명명이 필요하면 `--name KIND:CURRENT=NEW`로 override.
- 기본 dry-run(생성·수정할 파일과 내용 요약 출력), `--write`로 기록. 기록 전 `load_data_tree` + `validate_tree` 통과를 요구한다.
- 이 사이클의 6챕터 v2 번들 재발급이 첫 사용처(`bump --frame split-frame-r5-v1 --write`).
- 인코딩·정렬은 저장소 JSON 규약(UTF-8, LF, 2칸 들여쓰기, 키 순서 = 원본 순서 유지)을 따른다.

## 7. (c) 테스트·문서

### 7.1 서빙 wire 스냅샷

- `tests/fixtures/prompt_hashes/served-wire.json`: pointer-현행 챕터마다 `{dialogue, assessment, final, repair, userFinalMessage}` 컴파일 `prompt_hash`. 입력은 고정(빈 history, `ARRANGED_INTRODUCTION`, `user_display_name` = `DEFAULT_USER_PROFILE_DISPLAY_NAME`, 사용자 발화 고정 문자열, final은 그 챕터 `passAct`/PASS + 고정 proposal, repair는 dialogue 역할에 고정 위반 튜플 1개, ghostwriter는 챕터 terminal action + 빈 transcript). 챕터당 JSON 한 줄(병렬 bump 머지 충돌 최소).
- `scripts/freeze_served_wire.py`가 fixture를 다시 쓴다. 테스트 `tests/test_served_wire_snapshot.py`는 현재 컴파일과 fixture를 비교하고, 불일치 시 재생성 명령을 안내한다.
- **이 사이클의 byte-동일 증명**: Phase A에서 리팩터 전 fixture를 만들고, 마지막 Phase까지 fixture를 건드리지 않는다. 6챕터 × 5해시가 그대로 통과해야 완료다.

### 7.2 문서

- 신규 `docs/content/prompt-authoring-guide.md`(프롬프트 작가용, 한 페이지):
  1. 3층 지도 — 무엇이 frame·번들·persona·profile·asset·definition에 있고, 무엇이 코드에 남는지(§3.3).
  2. 절차 — 새 revision 파일 저작 → `relationship-quest-content bump` → `scripts/gate_serving.sh` → 스냅샷 재생성 → PR → 머지 후 담당자 `alembic upgrade head` → `publish`.
  3. PR 규칙 — 발행된 revision 제자리 수정 금지(publish가 중단), 1 PR = 1 bump, quest·pointer·chapter_definition은 손으로 만들지 말고 bump로만, 스냅샷 fixture 재생성은 wire 변경 PR에 포함, Langfuse UI 편집은 서빙에 반영되지 않음(mirror는 repo→Langfuse 단방향·평가 전용).
  4. 가드·라우터 어휘 표 — 역할별로 어떤 토큰이 repair/reject/라우팅을 유발하는지(`chapter_output_contracts.py:171-197`, `turn_proposal_validation.py:168-184`, `proposal_router.py`, `mutual_interest_router.py`, `confess_router.py`) 파일:줄과 함께. "프롬프트로 대사 스타일을 바꾸면 이 표를 먼저 본다".
- `CLAUDE.md` §2·§5·§9 동기화: `prompt_frame` kind, 번들 v2, `bump`, 스냅샷, "번들 assessment.contract가 SSOT(파이썬 렌더 아님)" 명시. §9-20의 함정 문장에 frame 언급 추가.
- `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md` 머리말에 이 문서로의 개정 포인터 한 줄.

## 8. 검증 (게이트)

1. `scripts/gate_serving.sh`·`scripts/gate_evaluation.sh` 통과(합계 = 이전 + 이 사이클 추가분).
2. `tests/test_served_wire_snapshot.py`: Phase A fixture로 끝까지 통과(byte-동일 증명).
3. `-m pg`: migration 0012 적용 → `publish` → `verify driftCount 0` → run 생성 시 `content_revisions`에 `prompt_frame` slot → 재기동/워커 rehydration이 같은 frame으로 컴파일. **pg 스위트 뒤 재발행**(CLAUDE.md §9-18).
4. hex 경계 테스트: `domain/prompting/frame.py`는 파일을 열지 않고, `application/`은 프롬프트 문장을 갖지 않는다(기존 `test_hexagonal_boundaries.py`에 "application 패키지 `.py`에 한글 프롬프트 라벨 `[A-Z_]+]` 패턴 0건" 검사 1건 추가).
5. live 호출 0. Golden 재실행 없음.

## 9. 범위 밖 (기록)

- 프롬프트 문구 변경 일체(작가 프레임의 영문 `she/her`, `Iris` 이름 포함).
- legacy(r3/r4) 컴파일 분기·`frames.py`·Langfuse mirror 이동(§2-8). (2026-08-19 후속 사이클에서 이관 완료: `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`)
- 가드·라우터 어휘의 데이터화, `ConfessRouter` 파라미터화.
- `DEFAULT_USER_PROFILE_DISPLAY_NAME="차성우"`(사용자 프로필 stub — 프롬프트가 아니라 애플리케이션 상수), `CHAPTER_OPENING_LINE`(사용자 화면 문구).
- 어드민 UI·DB 직접 편집 경로.
- Langfuse mirror에 frame 필드 반영(mirror는 컴파일러를 통해 wire를 재생하므로 frame 주입만으로 동작하며, 별도 등록은 re-pin 사이클에서).

## 10. 마이그레이션 순서 (한 브랜치, Phase별 커밋)

- **A. 안전망** — `scripts/freeze_served_wire.py` + `tests/test_served_wire_snapshot.py` + fixture 생성(현행 코드로). 이 fixture는 이후 Phase에서 수정 금지.
- **B. kind** — `domain/prompting/frame.py`(모델·파서·플레이스홀더 검증), `data/prompt_frames/split-frame-r5-v1.json`(현행 상수 byte 그대로 — 각 필드가 원천 함수 출력과 일치함을 임시 테스트로 확인 후 삭제), `CONTENT_KINDS`·file/pg source·loader 교차참조·`run_pins`·migration 0012, 파일/pg 계약 테스트 확장.
- **C. 컴파일러 주입** — `SplitPromptCompiler(frame=)` 필수화, r5 컴파일 경로의 상수 참조를 frame으로 교체, repair·ghostwriter 이동, 번들 v2 파서·`LEGACY_IMPLICIT_FRAME_REVISION`, `ResolvedChapterContent.prompt_frame`·pin slot, 생성 경로·eval 호출부·`tests/content_contracts.py` 갱신, `chapter_generation.py`·`split.py`·`modular_frames.py`에서 옮긴 상수 삭제. **이 시점에 스냅샷 통과**(v1 번들 + 암묵 frame).
- **D. bump CLI** — `content_cli/bump.py` + 테스트(다음 번호·quest 1회·존재 시 중단·dry-run) → `bump --frame split-frame-r5-v1 --write`로 6챕터 v2 번들·정의·quest·pointer 재발급 → 스냅샷 재통과(v2 번들 + 명시 frame, 해시 동일).
- **E. (a)** — byte-일치 테스트 삭제, pointer-파생 불변식 테스트, `validate_tree` 코드 포함 검사, `SHOW_BEGINS_TURN_BLOCKS` v2 폴백 제거, legacy 구역 주석.
- **F. 문서·pg 리허설** — `prompt-authoring-guide.md`, CLAUDE.md, pg 게이트(`alembic upgrade head` → `publish` → `verify`) 후 재발행.

## 11. 완료 기준

- [ ] `application/`·`domain/prompting/split.py`·`modular_frames.py`의 r5 서빙 경로에 한국어 프롬프트 문장이 없다(라벨·파생표만).
- [ ] 6챕터 × {dialogue, assessment, final, repair, userFinalMessage} 해시가 Phase A fixture와 동일.
- [ ] pointer-현행 6번들이 모두 `split-prompt-bundle-v2` + `frameRevision: split-frame-r5-v1`; 새 run의 `content_revisions`에 `prompt_frame` slot.
- [ ] `test_han_bundle_contract_is_the_compiler_v3_render` 없음, revision 이름 하드코딩 테스트 없음, `validate_tree`가 코드 포함 불변식을 강제.
- [ ] `relationship-quest-content bump` dry-run/`--write`가 테스트로 고정되고, 이 사이클의 재발급을 실제로 수행했다.
- [ ] `docs/content/prompt-authoring-guide.md` 존재, CLAUDE.md 동기화, 두 게이트 통과, pg 리허설 후 재발행 완료.

## 12. 리스크와 대응

| 리스크 | 대응 |
|---|---|
| frame JSON 저작 중 공백·개행 한 글자 차이로 wire가 바뀜 | Phase B 임시 테스트가 필드별 원천 함수 출력과 byte 비교; Phase A 스냅샷이 최종 방어선 |
| 기존 v2 pin run이 `prompt_frame` slot 부재로 rehydration 실패 | slot을 REQUIRED에 넣지 않고, v1 번들 run은 closure에도 slot을 만들지 않는다(§4) — pg 게이트에 "구 pin run 재수화" 케이스 추가 |
| `content_kinds` FK로 publish 거절(migration 누락) | 릴리스 순서 `alembic upgrade head` → `publish` 그대로; loader가 kind 목록을 코드에서 읽으므로 로컬 검증은 migration 없이도 통과하지만, pg 게이트가 실제 순서를 밟는다 |
| eval 호출부(`_split_compiler_for` 등) frame 미주입 | `SplitPromptCompiler`가 frame 없으면 즉시 `ValueError` — 게이트 evaluation 레인에서 전부 드러난다 |
| bump가 잘못된 다음 번호를 잡음 | 존재 시 중단 + dry-run 기본 + `--name` override; 테스트로 명명 규칙 고정 |
| 프롬프트 작가가 가드에 막히는 문구를 넣음 | 가이드의 가드 표 + repair/reject는 게이트가 아니라 live에서만 드러나므로, 문구 변경 사이클은 이 문서 범위 밖의 Golden smoke를 동반한다(가이드에 명시) |
