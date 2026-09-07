# Assessor 사유 어휘 13종 승격 — 서빙 기본값 전환 설계 (2026-08-16)

- 후속 참고(2026-09-07 인덱스 감사): `2026-08-22-research-grounded-relationship-evidence-redesign-design.md`가 13코드 교체를 선언했으나 미착수 — 이 문서가 여전히 서빙 현행이다(`README.md` open 참조).
- 상태: 사용자 결정으로 확정 (2026-08-16). 이 문서는 구현 계획의 입력이다.
- 선행: `docs/superpowers/specs/2026-08-10-assessor-v3-reason-axis-rebalance-design.md`
  (어휘 5종 정의·검증 계획), `docs/evaluations/assessor-v3-ab-20260811.md`,
  `docs/evaluations/assessor-v3-ab-round2-writer-v2-20260812.md` (A/B 결과).
- 범위 밖: 정산 문턱·metrics·writer/final 프롬프트·모델 설정·Golden 데이터셋 re-pin·
  Langfuse mirror label. 전부 불변.

## 1. 결정과 근거

서빙 assessor의 사유 어휘를 8종(`core-relationship-rules-v1`)에서 13종
(`core-relationship-rules-v2`: 긍정 +`SINCERE_COMPLIMENT`·`FLIRTATIOUS_TENSION`·
`BOUNDARY_RESPECT`, 부정 +`AWKWARD_OVERSTEP`·`DISENGAGED_RESPONSE`)으로 바꾼다.

- 사용자 결정(2026-08-16). 08-10 설계 §5의 승격 기준 중 ①회귀 게이트(라운드 2: 후보
  35/38, 이탈 3건 전부 개시 변동 클래스, 어휘 귀속 이탈 0)는 충족. ②사람 리뷰
  캘리브레이션과 ③유효성 v2 동급(라운드 2 repair 61건 = 2.7배, 유효성 중단 3판)은
  **미충족 상태로 승격**한다. 작업일지에 이 사실을 그대로 남기고, 유효성 중단률은
  이후 live 반복에서 계측한다.
- 어휘는 캐릭터·챕터 공통(범용)이다. 발행 번들 6개의 `[RELATIONSHIP_EVIDENCE]` 사유
  목록은 슬롯별로 한서윤·왕다경 byte-동일하다(ch2는 장면 운영 예시 한 줄만 다름).
  따라서 부분 교체는 없고 **6개 전부**를 함께 옮긴다.

## 2. 현재 상태 (왜 한 줄 수정이 아닌가)

어휘는 세 곳에 짝으로 박혀 있다.

| 위치 | 현재 | 비고 |
|---|---|---|
| 규칙표 `RelationshipRuleSet` | v1(bootstrap 8종) / v2(13종) 둘 다 코드에 있음 | 서빙은 기본값(v1)만 씀 |
| 응답 JSON Schema | 8종 enum / 13종 enum(`*_VOCAB_V2`) 둘 다 있음 | 컴파일러가 번들 어휘로 고름 |
| assessor 프롬프트 본문 | 발행 번들 6개에 8종 본문 복사 (`assessorVocabulary: v2`, `relationshipRuleSetVersion: relationship-rules-v1`, `promptVersion: *-turn-assessor-r5-v1`) | 제자리 수정 금지 → 새 revision |

서빙 배선의 빈 곳:

- `application/pipeline.py`의 `PipelineFactory`는 `ChapterModelPipeline`에 validator를
  주지 않아 기본 `TurnAssessmentValidator()`(v1)가 쓰인다.
- `ChapterRuntime()`(API `assembly.py`, `assessment_worker/loop.py`,
  `chat_generation_worker`)은 기본 `RelationshipEngine`(v1)을 쓴다.
- v3 어휘 end-to-end 배선은 평가 CLI(`_resolve_assessor_vocabulary`)에만 있다.
- `EvidenceLedger.append`는 규칙 버전 혼합을 거절한다. 프로세스 전역으로 v2를 켜면
  v1 장부를 가진 진행 중 run의 평가가 전부 FAILED로 멈춘다.

이름 주의: 번들 `assessorVocabulary: "v2"` = 규칙표 v1(8종), `"v3"` = 규칙표 v2(13종).
`_r5_assessor_contract` docstring이 정본이다.

## 3. 설계

### 3.1 콘텐츠 revision (새 파일만, 6+6+2+pointer)

| kind | 현행 → 신규 | 변경 |
|---|---|---|
| split_prompt_bundle | `first-meeting-generic-r5-v3`→`first-meeting-generic-r5-v4`, `first-date-musical-r5-v2`→`-r5-v3`, `some-date-yajang-r5-v2`→`-r5-v3`, `wang-first-meeting-night-store-r1`→`-r2`, `wang-first-date-photo-booth-r1`→`-r2`, `wang-some-date-pojang-r1`→`-r2` | `assessment` 절만: `promptVersion` = `{first-meeting,first-date,some-date}-turn-assessor-r5-v2`, `responseSchemaVersion` = `turn-assessment-v1`(불변), `relationshipRuleSetVersion` = `relationship-rules-v2`, `compilerOptions.assessorVocabulary` = `v3`, `contract` = 컴파일러 v3 렌더. dialogue/finalDialogue/modelConfigRevision/beatInstructions/writerRegister 불변 |
| chapter_definition | `first-meeting-cafe-han-musical-v1`→`-v2`, `first-date-musical-v1`→`-v2`, `some-date-yajang-v1`→`-v2`, `wang-first-meeting-night-store-v1`→`-v2`, `wang-first-date-photo-booth-v1`→`-v2`, `wang-some-date-pojang-v1`→`-v2` | `chapterRevision`, `splitPromptBundleRevision`만 |
| quest | `han-seoyun-quest-v2`→`han-seoyun-quest-v3`, `wang-dagyeong-quest-v3`→`wang-dagyeong-quest-v4` | `chapters[].chapterRevision` 3개씩. `personaRevision`/`profileRevision`/display 불변 |
| pointer | `data/pointers/content-pointers-v1.json` | quest 2줄만 신규 revision으로 |

번들 `contract` 본문 저작 규칙:

- 한서윤 3개: `_r5_assessor_contract(policy_id, assets, vocabulary="v3")[0]`과
  **byte-동일**해야 한다(현행 v2 번들이 v2 렌더와 byte-동일한 것과 같은 규약).
- 왕다경 3개: 한서윤 v3 렌더에서, 현행 r1 번들이 v2 렌더와 다른 부분(`[TOPIC_EVIDENCE]`
  절, ch2의 장면 운영 예시 한 줄)만 현행 문안 그대로 유지한다. 신규 사유 5종·축 우선순위
  지시는 한서윤과 동일.
- 저작은 일회성 렌더 스크립트로 하되 저장소에는 결과 JSON만 남긴다. 드리프트는 §3.4의
  테스트가 잡는다.

`first-meeting-cafe-wang-musical-v1`(왕다경 quest-v2 역사 바인딩)은 건드리지 않는다.

### 3.2 코드 배선 — pin이 단일 소스

1. `domain/relationship/rules.py`
   `RelationshipRuleSet.for_version(version: str) -> RelationshipRuleSet`.
   `"relationship-rules-v1"`→`bootstrap()`, `"relationship-rules-v2"`→`v2()`. 그 외는
   `RelationshipRuleViolation`. 내부 이름(`core-relationship-rules-v*`)은 받지 않는다 —
   번들·pin 문자열만이 입력이다.
2. `domain/prompting/bundles.py` 파서
   `assessorVocabulary` ↔ `relationshipRuleSetVersion` 짝 검증:
   `v2`⇔`relationship-rules-v1`, `v3`⇔`relationship-rules-v2`. 불일치는
   `SplitPromptBundleError` → 파일 로드·`publish` 모두에서 거절.
3. `application/pipeline.py`
   `ChapterModelPipeline(..., assessment_validator=TurnAssessmentValidator(
   RelationshipRuleSet.for_version(bundle.assessment.relationship_rule_set_version)))`.
   `ChapterModelPipeline.relationship_rules` 프로퍼티(validator의 규칙표) 추가.
4. `application/chapter_runtime.py`
   `submit_assessment(snapshot, *, turn_no, assessment, relationship_rules=None)`.
   `relationship_rules`가 주어지면 그 규칙표의 `RelationshipEngine`으로 project, 없으면
   생성자 기본 엔진(기존 동작·기존 테스트 유지). `_project_contiguous`가 엔진을 인자로
   받는다.
5. 호출부가 `pipeline.relationship_rules`를 넘긴다: `application/turn_intake.py`
   (인라인 평가·barrier 재시도 2곳), `assessment_worker/loop.py`(1곳). 파이프라인은 run pin
   번들로 만들어지므로 validator와 엔진이 항상 같은 규칙표다. 레거시 결합형
   `application/replay.py`(`replay_core_chapter`)는 평가 전용이라 건드리지 않는다.

바꾸지 않는 것: `ChapterRuntime()` 생성자·기본 엔진, `RelationshipEngine`,
`TurnAssessmentValidator` 시그니처, run pin 스키마(`validator_rule_set_version`은
이미 번들 문자열을 저장한다), 평가 CLI의 `--assessor-vocabulary`(후속에서 기본값을
서빙과 맞출지 별도 결정).

### 3.3 진행 중 run 안전성

옛 run은 pin이 `relationship-rules-v1` 번들 → 계속 8종 validator·엔진. 새 run만
v2. 같은 워커 프로세스에서 두 종류가 섞여도 run별 규칙표라 장부 버전 혼합이 없다.
publish는 카탈로그와 **이후 새 run**만 바꾼다(기존 원칙, `README` 콘텐츠 절).

### 3.4 테스트 (RED 먼저, 신규만 나열)

- 파서: v3+rules-v1, v2+rules-v2 → `SplitPromptBundleError`; v3+rules-v2 → 통과.
- 규칙표 resolver: 두 문자열 매핑, 미지 문자열 오류.
- 팩토리: rules-v2 번들로 만든 파이프라인의 validator가 `SINCERE_COMPLIMENT` impact를
  수락, rules-v1 번들은 거절. `pipeline.relationship_rules.version` 확인.
- 런타임: `submit_assessment(..., relationship_rules=v2)`로 신규 코드가 축·장부에 반영되고
  evidence `rule_set_version == core-relationship-rules-v2`; v1 장부가 이미 있는 run에
  v2를 넘기면 기존 "cannot mix" 오류가 그대로 난다(회귀 고정).
- 워커: in-memory 저장소 위에서 rules-v2 pin run의 assessment job이 신규 코드를 project.
- 콘텐츠: 발행 번들 중 `assessorVocabulary == "v3"`인 것은 (a) 13코드 전부 `contract`에
  등장, (b) `promptVersion`이 `*-turn-assessor-r5-v2`, (c) `relationshipRuleSetVersion ==
  relationship-rules-v2`; 한서윤 3개는 컴파일러 v3 렌더와 byte-동일.
- 기존 테스트 pin 갱신: pointer가 quest-v3/v4로 이동하면서 현행 revision 이름을
  단언하는 테스트(`test_quest_assets`, `test_content_loader`, `test_content_publish`,
  `test_poc_quest_wiring`, `test_wang_pack_assets`, `test_run_content_pins_v2`,
  `test_chat_worker`, `test_chat_generation_worker`, `test_split_run_repository_contract`,
  `tests/content_fixtures.py` 등 — 구현 시 실패 목록으로 확정)만 이름을 바꾼다.
  옛 revision을 명시 로드하는 테스트(Langfuse mirror byte-일치 등)는 옛 파일이 남으므로
  그대로 통과해야 한다.

### 3.5 검증·반영 순서 (사용자 결정: 최소선, provider 호출 없음)

1. `uv run pytest -q` 전체 초록, `uv run ruff check .` 통과.
2. 로컬 Postgres: `alembic upgrade head` → `relationship-quest-content publish` →
   `verify` (드리프트 0).
3. `uv run pytest -q -m pg` (저장소·콘텐츠 계약) → **끝나면 반드시 재발행**
   (`pg_content_clean`이 콘텐츠를 비운다, CLAUDE.md §9-18).
4. `/ready` 200, `GET /v1/characters/{han-seoyun|wang-dagyeong}` 카탈로그 정상.
5. dry-run: `relationship-quest-eval validate-split-chapter-dataset` 등 기본 dry-run으로
   신규 번들 컴파일이 깨지지 않는지 확인. live 호출은 하지 않는다.
6. 후속(이번 범위 밖, 작업일지에 기록): live smoke·Golden re-pin·Langfuse
   `split-runtime-*` label 갱신·평가 CLI 기본 어휘 정렬.

### 3.6 문서

- `CLAUDE.md` §1(현행 assessor 어휘 13종), §4.2(prompt version r5-v2, rules-v2), §5 파일
  목록(신규 번들 이름), §9 함정에 "assessorVocabulary v2/v3 ↔ rules v1/v2 이름 어긋남" 추가.
- `README.md` 콘텐츠 표·클론 후 셋업의 revision 이름.
- 작업일지 `docs/evaluations/assessor-vocab-13-promotion-20260816.md`: 승격 근거(사용자
  결정 + 라운드 2 수치 + 미충족 게이트 ②③ 명시), 변경 파일, 검증 결과, 후속.
- `outputs/chat-svc-report-section-short-20260816.md`의 어휘 각주는 승격 후 "현행 13종"으로.

## 4. 병행 작업과의 순서

hex 정렬 프로그램(페이즈 A~E와 별칭 제거 사이클)은 이 스펙 작성 직후 완료됐다
(HEAD `525d6dc`). 이 승격은 그 위에서 실행하며 스펙·계획의 파일·클래스 이름은
정렬 후 이름이다: `application/chapter_runtime.py`(`ChapterRuntime`),
`application/chapter_generation.py`(`ChapterModelPipeline`),
`domain/chapter_output_contracts.py`(`TurnAssessmentValidator`), `assessment_worker/loop.py`,
`adapters/http/service.py`(`RunStore`), `adapters/storage/in_memory.py`
(`InMemoryChapterRunRepository`). 별칭 모듈은 없다.

## 5. 범위 밖 / 하지 않는 것

- 정산 규칙·문턱(4/2, 5/3, `THOUGHTFUL_SELF_DISCLOSURE` 필수)은 그대로. 신규 긍정 사유로
  `distinctPositiveReasons` 공급이 늘어 다양성 문턱이 상대적으로 쉬워지는 효과는 08-10
  설계 §4-4대로 **문턱 결정(로드맵 4단계)의 입력**으로 넘긴다.
- Golden ch1 v5.3.1 / ch2 v0.2.0 / ch3 v0.2.0 loader pin은 rules-v1 그대로(역사 재현용).
- Langfuse prompt mirror·dataset·score config 불변.
- 평가 CLI `--assessor-vocabulary` 기본값(`v2`) 불변.
