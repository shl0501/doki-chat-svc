# 공략도 진행도 Phase A 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 챕터 정산의 readiness 게이트를 "긍정 4턴·이유 2종" 개수에서 evidence 원장 위의 결정론 점수(공략도)로 바꾸고, 턴 응답에 공략도와 카테고리 칩을 실어 사용자가 매 턴의 효과를 바로 보게 한다. assessor 어휘를 22종으로 넓힌다. 병렬 assessor(Phase B)와 앱·api-svc(Phase C)는 이 계획 밖이다.

**Architecture:** `TurnEvidenceRecord.reason_codes`만 읽는 순수 누적기 `AffinityLedger`를 `domain/relationship/affinity.py`에 두고, `GateTable.affinity` 슬롯이 있을 때만 `ChapterSettlementJudge`의 5단계가 그 점수를 본다. 슬롯이 없는 계약(아카이브·골든 v5)은 바이트 동일하게 4/2를 탄다. 가중치와 목표는 챕터 정의 `runtime.gate.affinity`가 갖는다. 4축 `RelationshipEngine`은 손대지 않는다. DTO는 재계산 결과를 실을 뿐 새 테이블이 없다.

**Tech Stack:** Python 3.12, dataclasses(frozen), pytest, ruff, content_cli(`bump`, `freeze_served_wire.py`).

**Spec:** [SDD 09](../../specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md) §3·§4·§5·§6·§7·§9·§11, Phase A 범위(§12). 설계 근거는 [2026-09-14 설계](../specs/2026-09-14-affinity-score-evidence-vocab-v3-design.md) §5·§5.1·§8.

## Repository Baseline

| 항목 | 값 |
|---|---|
| 저장소 | `/Users/johnhuh619/projects/relationship-quest-chat`, 브랜치 `codex/retire-session-head-shadow`, HEAD `cfcd13f0` |
| 미커밋 선행 작업 | frame v29(`assessment.contextMode=scene`)와 20챕터 재발급, `adapters/llm/chat_messages.py` system 블록 병합, assessor 모델 `assessor-gemini-3-6-flash-minimal-v1` 통일과 15챕터 재발급, 설계 문서·SDD 09. **Task 0에서 먼저 커밋한다.** |
| 시험 실행기 | `uv run pytest -q -p no:cacheprovider`. 기준선 3,377 passed / 547 skipped / 3 failed(환경: `tests/capacity/test_reconciliation_fault.py` 2건 DB 가드, `tests/architecture/test_hexagonal_boundaries.py` 1건 eval 배포판 설치). 이 3건은 이 계획의 대상이 아니다. |
| 보정 원자료 | `outputs/assessor-context-mode-compare-20260914/results-flash-3-6-minimal.jsonl` + `results-flash-3-6-minimal-rest.jsonl`(scene 모드, 5세션 × 10턴) |

## Global Constraints

- `RelationshipEngine`·4축·`novelty_basis_points`(100/60/25/0)·`TurnEvidenceRecord`의 필드는 바꾸지 않는다. 공략도는 그 위에 얹는 별도 누적기다.
- `GateTable.affinity is None`인 계약의 정산 결과와 digest는 바이트 동일해야 한다(아카이브 한서윤·왕다경, 골든 v5).
- 기존 rule set v1·v2와 assessor 어휘 `"v2"`·`"v3"`(bundle 필드명)는 정의 불변. 새 어휘는 bundle `assessorVocabulary="v4"` → `RelationshipRuleSet.v3()`(`relationship-rules-v3`)로 짝짓는다. 이름 어긋남(vocab v4 = rules v3)은 기존 관례(vocab v3 = rules v2)를 잇는 것이며 이 계획에서 바로잡지 않는다.
- 콘텐츠 재발급은 `uv run python -m scripts.db_ops.content_release bump`로만 한다(CLAUDE.md 25). 번들·프레임 새 리비전 파일 저작까지가 이 계획의 몫이다.
- wire가 바뀌는 태스크는 `uv run python scripts/freeze_served_wire.py`를 돌리고 diff를 커밋에 포함한다. assessor 역할 외의 wire 해시가 바뀌면 안 된다.
- 커밋은 태스크가 만진 파일만 stage한다. `outputs/`·무관한 untracked는 건드리지 않는다. push·배포는 포함하지 않는다.
- 각 태스크는 실패하는 테스트를 먼저 쓰고 통과시킨다(superpowers:test-driven-development).

## Task 0: 선행 작업을 커밋으로 나눈다

**Files:** 작업 트리의 미커밋 변경 전부(코드·데이터·테스트·문서).

- [ ] 커밋 1 `fix(llm): OpenAI 호환 어댑터가 system 블록을 하나로 병합하라` — `src/relationship_quest_chat/adapters/llm/chat_messages.py`, `gemini_openai_compatible.py`, `openai_compatible_chat.py`, `tests/adapters/llm/test_gemini_openai_compatible.py`. 본문에 "Google OpenAI 호환 엔드포인트는 마지막 system 메시지만 쓴다(prompt_tokens 27 vs 4018 재현)"와 영향 역할(assessor·final)을 적는다.
- [ ] 커밋 2 `feat(prompting): assessor 프레임에 contextMode=scene을 추가하라` — `frame.py`, `split_assessment.py`, `data/prompt_frames/split-frame-r5-v29.json`, frame bump로 생긴 번들·정의·퀘스트·포인터, `tests/domain/prompting/*`, `tests/application/test_modular_split_prompting.py`, `tests/application/test_services.py`, `tests/content_cli/*`, `tests/domain/content/test_chapter_scene_memory.py`, served-wire fixture, `docs/content/prompt-authoring-guide.md`.
- [ ] 커밋 3 `chore(content): assessor 모델을 gemini-3.6-flash-minimal로 통일하라` — `data/models/assessor-gemini-3-5-flash-lite-low-v1.json`(후보 기록용), `domain/prompting/models.py` 기본값, 두 번째 bump로 생긴 번들·정의·퀘스트·포인터, served-wire fixture, 관련 테스트 핀, `CLAUDE.md`.
- [ ] 커밋 4 `docs: 공략도 진행도 설계·SDD 09·assessor 비교 스크립트` — 설계 문서, README 인덱스, 08-22 머리말, SDD 09, SDD 인덱스, `scripts/assessor_context_mode_compare.py`. (`outputs/`는 커밋하지 않는다 — 원자료는 §Repository Baseline 경로에 그대로 둔다.)
- [ ] 각 커밋 뒤 `uv run pytest -q -p no:cacheprovider tests/domain/prompting tests/adapters tests/content_cli`가 통과하는지 확인한다.

## Task 1: `AffinityRules`·`AffinityLedger` 순수 누적기

**Files:**
- `src/relationship_quest_chat/domain/relationship/affinity.py` (신규)
- `tests/domain/relationship/test_affinity.py` (신규)

**Interfaces (SDD 09 §3.1):**
- `AffinityCategory(StrEnum)`: INTEREST, CARE, CHARM, SINCERITY, CERTAINTY. `display_name` 속성 → 관심/배려/매력/진심/확신.
- `CATEGORY_OF: Mapping[str, AffinityCategory]` — 기존 13종 긍정 코드 매핑(§4). 신규 9종은 Task 4에서 추가.
- `AffinityRules`(frozen): `version`, `base_by_code`, `penalty_by_code`, `novelty_basis_points`, `category_cap`, `turn_cap`. `classmethod v1()` — §3.2 값. `for_version("affinity-rules-v1")`.
- `AffinityGate`(frozen): `target: int`, `category_weights: Mapping[AffinityCategory, int]`(basis points), `rules_version: str`. `__post_init__`가 1 ≤ target ≤ 100, 5_000 ≤ weight ≤ 15_000, 다섯 카테고리 전부를 검증.
- `TurnAffinity`, `AffinityLedger`(§3.1). `AffinityLedger.from_evidence(ledger: EvidenceLedger, *, gate, rules) -> AffinityLedger`.
- 순회 순서: 턴 오름차순, 턴 안에서 `sorted(reason_codes)`.

**Steps:**
- [ ] 실패 테스트 작성: `test_rules_v1_matches_sdd_table`, `test_from_evidence_is_deterministic`, `test_category_cap_forces_diversity`(한 코드 10턴 → score 40), `test_turn_cap_rolls_back_category_totals`(한 턴 코드 3개 → turn_total 20, totals 합 20), `test_novelty_floor_never_zero`(같은 코드 5회 → 마지막 gain 3), `test_penalty_ignores_novelty`(PRESSURE 3회 → 매번 −10), `test_unknown_positive_code_raises`, `test_gate_rejects_missing_category`.
- [ ] 테스트용 `TurnEvidenceRecord` 빌더를 `tests/support/affinity.py`에 둔다(`reason_codes`만 채우고 나머지는 최소값; `applied_impacts=()`).
- [ ] `affinity.py` 구현. 정수 산술만 쓴다(basis points, `//`). `turn_total`은 정수.
- [ ] `uv run pytest -q tests/domain/relationship/test_affinity.py` 통과, `uv run ruff check`·`format`.
- [ ] 커밋 `feat(relationship): 공략도 누적기 AffinityLedger를 추가하라`.

## Task 2: 실제 세션 궤적 픽스처

**Files:**
- `tests/fixtures/affinity/sessions-2026-09-15.json` (신규; 5세션 × 10턴의 `reason_codes` 목록)
- `scripts/affinity/build_session_fixture.py` (신규; `results-flash-3-6-minimal*.jsonl` → 픽스처)
- `tests/domain/relationship/test_affinity_trajectories.py` (신규)

**Steps:**
- [ ] 빌더 스크립트로 픽스처 생성. 세션 키는 `lee-seoyeon-ch1` 등, 값은 `{"turns": [{"turnNo": 1, "reasonCodes": [...]}, ...]}`. 부정 코드(AWKWARD_OVERSTEP)도 포함.
- [ ] 실패 테스트: 챕터 1 기본 가중치(1.2/1.2/1.0/0.8/0.6, 캐릭터 계수 1.0)·목표 50에서 10턴 궤적이 설계 §5.1 표(`0 10 10 17 32 39 42 47 57 60` 등)와 같고, 목표 도달 턴이 이하은 7·박세라 7·서지안 8·이서연 9, 한소민은 미도달(45).
- [ ] 통과 확인. 값이 어긋나면 계산식이 아니라 §3.2 순회·상한 규칙의 해석 차이를 먼저 의심한다(설계 표는 카테고리 가중치 없이 만든 값이므로 가중치 1.0 행렬로 비교한다 — 표의 숫자와 다르면 스펙 정정으로 기록).
- [ ] 커밋 `test(relationship): 실제 세션 5개의 공략도 궤적을 고정하라`.

## Task 3: `GateTable.affinity`와 정산 판사

**Files:**
- `src/relationship_quest_chat/domain/chapter/contract.py` (`GateTable` 31–47)
- `src/relationship_quest_chat/domain/chapter/definitions.py` (gate 파서 360–390, `to_contract` 215–230)
- `src/relationship_quest_chat/domain/chapter/settlement.py` (`FinalSettlementMetrics` 34, `decide` 5단계 160–175, `_digest` 228)
- `tests/domain/chapter/test_settlement_affinity.py` (신규), `tests/domain/chapter/test_contract.py`, `tests/domain/chapter/test_definitions.py`

**Interfaces:**
- `GateTable.affinity: AffinityGate | None = None`(기본값 있음 — 기존 직접 생성 코드 불변).
- 챕터 정의 `runtime.gate.affinity = {"target": int, "categoryWeights": {"INTEREST": int, ...}, "rulesVersion": str}`. 없으면 `None`.
- `ChapterSettlementJudge.decide(...)` 5단계: `gate.affinity`가 있으면 `AffinityLedger.from_evidence(evidence_ledger, gate=gate.affinity, rules=AffinityRules.for_version(gate.affinity.rules_version)).score < target`이면 FAIL/DEFER(`readiness_failure_code`).
- `FinalSettlementMetrics`에 `affinity_score: int | None = None`, `affinity_target: int | None = None`, `affinity_category_totals: tuple[tuple[str, int], ...] = ()`, `affinity_rules_version: str | None = None`. `_digest`는 이 필드들이 기본값이 아닐 때만 digest 재료에 넣는다 — 그래야 아카이브 계약의 digest가 불변이다.

**Steps:**
- [ ] 실패 테스트: `test_gate_with_affinity_uses_score_not_counts`(긍정 4턴·코드 2종·score 34 → DEFER; 같은 원장에 코드를 더해 score ≥ 50 → PASS), `test_blocker_beats_full_score`, `test_gate_without_affinity_is_byte_identical`(`tests/domain/chapter/test_contract.py`의 기존 digest 스냅샷을 그대로 재사용), 정의 파서 검증 3건(누락 카테고리·범위 밖 가중치·rulesVersion 미상).
- [ ] 구현. `settlement.py`의 `SettlementNotReady`·cutoff 검증은 그대로.
- [ ] `uv run pytest -q tests/domain/chapter tests/domain/relationship` 통과.
- [ ] 커밋 `feat(chapter): 정산 readiness를 공략도 점수로 판정하라`.

## Task 4: 어휘 v3(22종)·assessor 스키마 v2·검증기

**Files:**
- `src/relationship_quest_chat/domain/relationship/rules.py` (`v2` 126, `for_version` 175)
- `src/relationship_quest_chat/domain/relationship/affinity.py` (`CATEGORY_OF` 확장)
- `src/relationship_quest_chat/domain/chapter_output_contracts.py` (`turn_assessment_json_schema_for` 108; `*_VOCAB_V3` 상수와 `turn-assessment-v2`)
- `src/relationship_quest_chat/domain/prompting/split.py` (`assessor_vocabulary` 허용값 173에 `"v4"`), `split_assessment.py`(`assessment_response_schema`·`matrix_rules` 분기), `domain/prompting/bundles.py`(`relationshipRuleSetVersion` 짝 검사 145–150)
- `src/relationship_quest_chat/domain/turn_proposal_validation.py` (v3 코드 극성·축 규칙)
- `tests/domain/relationship/test_rules_v3.py`(신규), `tests/domain/prompting/test_assessor_v3.py`, `tests/domain/test_chapter_output_contracts.py`

**Steps:**
- [ ] 실패 테스트: `test_v3_keeps_v2_rules_byte_identical`(앞 13개 `ReasonRule`이 `v2().reason_rules`와 동일), `test_v3_adds_nine_codes_with_sdd_axes`(§4 표), `test_category_of_covers_every_positive_code`, `test_schema_vocab_v3_enum_equals_rule_set_v3_codes`, `test_bundle_pairs_vocab_v4_with_rules_v3`, 검증기 2건(신규 부정 코드로 UP 제안 거부, 신규 긍정 코드 금지 축 거부).
- [ ] `RelationshipRuleSet.v3()` 구현(`version="core-relationship-rules-v3"`), `for_version("relationship-rules-v3")`.
- [ ] `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3`·`FIRST_DATE_*_VOCAB_V3`(`schemaVersion` enum `turn-assessment-v2`). `topicEventCandidates`는 유지하되 빈 배열 허용.
- [ ] `split.py` 허용값 `{"v2","v3","v4"}`, `split_assessment`에서 `"v4"` → `RelationshipRuleSet.v3()`·`*_VOCAB_V3`.
- [ ] `uv run pytest -q tests/domain` 통과.
- [ ] 커밋 `feat(relationship): 관계 근거 어휘 v3(22종)와 assessor 스키마 v2를 추가하라`.

## Task 5: frame v30·번들·챕터 정의 발행

**Files:**
- `data/prompt_frames/split-frame-r5-v30.json` (신규; v29 + `assessment.reasonSemantics` 확장)
- `data/split_prompt_bundles/<15챕터>-r{N+1}.json` (신규; `assessorVocabulary="v4"`, `assessment.relationshipRuleSetVersion="relationship-rules-v3"`, `responseSchemaVersion="turn-assessment-v2"`, contract `[REASON_CODE_SPLIT]`에 챕터별 RUSHED_INTIMACY 기준 한 줄, `[RELATIONSHIP_EVIDENCE]`의 FLIRTATIOUS_TENSION 되받음 조건을 직전 턴 방향으로)
- `data/chapter_definitions/<15챕터>-v{N+1}.json` (bump가 만들되 `runtime.gate.affinity` 블록은 저작: 챕터 기본 가중치 × 1.0, 목표 50/50/55)
- `tests/fixtures/prompt_hashes/served-wire.json`, `tests/domain/prompting/test_frame.py`, `tests/domain/prompting/test_served_bundle_invariants.py`, `tests/content_cli/*`, `tests/domain/content/test_chapter_scene_memory.py`의 리비전 핀

**Steps:**
- [ ] `reasonSemantics`에 신규 9종 정의와 경계 짝 4쌍을 나란히 적는다(설계 §4.1·§4.3 문장을 그대로). 실패 테스트 `test_frame_v30_semantics_name_each_boundary_pair`, `test_authored_v30_frame_is_v29_plus_reason_semantics`.
- [ ] 15개 번들 새 리비전 저작(스크립트로 복사 후 필드 수정, contract 문장은 손으로). 챕터 정의의 `affinity` 블록은 bump 전에 현재 활성 정의 파일을 복사한 새 리비전에 넣고 `--bundle`과 함께 연결한다 — bump는 정의를 복사 재발급하므로, 정의 변경이 필요한 경우 bump가 만든 파일을 다시 열어 블록을 넣고 `validate_tree`로 확인한다(loader가 `affinity` 스키마를 검증하도록 Task 3에서 파서를 넣었다).
- [ ] `bump --frame split-frame-r5-v30 --bundle ...` dry-run 확인 후 `--write`. `freeze_served_wire.py` 재생성. diff가 assessor 역할 해시만 바꾸는지 확인.
- [ ] 리비전 핀 테스트 갱신. `uv run pytest -q tests/domain/prompting tests/content_cli tests/domain/content tests/operations` 통과.
- [ ] 커밋 `chore(content): 어휘 v3·공략도 게이트를 활성 15챕터에 발행하라`.

## Task 6: DTO — `affinity`와 `reaction`

**Files:**
- `src/relationship_quest_chat/application/run_support.py` (`reaction` 399–417)
- `src/relationship_quest_chat/application/run_query.py` (run DTO 조립 190–205)
- `src/relationship_quest_chat/application/chapter_close.py` (settlement DTO)
- `src/relationship_quest_chat/adapters/http/*`(응답 모델이 있으면), `docs/deployment/chat-svc-internal-api.md` §Run DTO·§Turn result DTO·§settlement
- `tests/application/test_run_query_affinity.py`(신규), `tests/adapters/http/*` 관련 스냅샷

**Interfaces (SDD 09 §7):**
- run DTO·턴 결과 DTO에 `affinity: {score, target, rulesVersion, categoryTotals, lastTurn} | null`. 계약에 `gate.affinity`가 없거나 자유 통화면 `null`.
- `reaction`: `polarity`(기존), `category`(top_category 또는 부정이면 `null`), `turnTotal`, `label`(카테고리 표시명 / 가장 큰 차감 코드 표시명 / "변화 없음"), `reasonCodes`(기존).
- `settlement`에 `affinityScore`, `affinityTarget`, `affinityCategoryTotals`.

**Steps:**
- [ ] 실패 테스트: 3턴 원장을 가진 run의 DTO에서 `affinity.score`가 `AffinityLedger` 값과 같고 `lastTurn.turnNo == 3`; 자유 통화 run은 `null`; `reaction.label`이 "관심"; 정산 응답에 세 필드.
- [ ] 구현. `reaction`의 4축 합 극성 계산은 유지하되 `polarity`는 `turn_total` 부호로 바꾼다(0이면 NEUTRAL).
- [ ] API 문서 개정. `platform-api-chat-contract.md` 요약에도 한 줄.
- [ ] `uv run pytest -q tests/application tests/adapters/http` 통과.
- [ ] 커밋 `feat(api): 턴 응답에 공략도와 카테고리 칩을 실어라`.

## Task 7: PRD·문서·골든 조정 (조정 태스크)

**Files:**
- `docs/product/relationship-quest-character-chat-prd.md` §7.5.2 어휘 표, §9.1.2 Metric Catalog v6(`affinity_score`·`affinity_target`·`affinity_category_totals` 추가, 4/2 항목을 진단 지표로 강등), §9.1.3 PASS/FAIL 계약
- `CLAUDE.md` assessor·정산 절, `docs/superpowers/specs/README.md` 상태 갱신(§10.1·10.2 → Phase A 구현)
- Backoffice eval-svc(별도 저장소): 골든 v6.0.0 재고정 요청 — 이 저장소에서는 `docs/evaluations/README.md`에 요청 항목만 남긴다.

**Steps:**
- [ ] PRD 개정(revision 표기). 수치·hard gate 변경 규칙(§9.1.2 첫 문단)대로 `metric_catalog_version`·`judge_rule_set_version`·골든 버전 동반 상향을 적는다.
- [ ] 전체 `uv run pytest -q -p no:cacheprovider`: 기준선의 환경 3건 외 실패 0.
- [ ] 커밋 `docs: PRD Metric Catalog v6와 공략도 PASS 계약을 반영하라`.

## Self-Review 체크리스트 (계획 작성자용)

- [x] 각 태스크가 SDD 09의 절 번호를 가리킨다.
- [x] 아카이브 계약 digest 불변이 Task 3 테스트로 고정된다.
- [x] wire가 바뀌는 태스크(5)만 served-wire를 재생성한다. Task 6은 DTO만 바꾸므로 wire 불변.
- [x] Phase B(병렬 assessor·`assessment_ready`·마이그레이션)와 Phase C(캐릭터 계수·api-svc·앱)를 포함하지 않는다.
- [x] Task 2의 궤적 표는 설계 §5.1 시뮬레이션(가중치 없음)과 같은 조건(가중치 1.0)으로 비교한다.

## 실행 순서

0 → 1 → 2 → 3 → 4 → 5 → 6 → 7. 1·2는 도메인 순수라 4와 병렬 가능(파일 겹침: `affinity.py`의 `CATEGORY_OF`만 — 4가 1 뒤에 온다). 5는 3·4 뒤. 6은 3 뒤(5 없이도 테스트 가능하나 활성 콘텐츠에서 `affinity`가 `null`이 아니려면 5가 필요).

## 완료 판정

- 활성 15챕터 run에서 run DTO `affinity.score`가 턴마다 오른다. 턴 칩은 Phase A의 판정 대상이 아니다 — `reaction()`은 이 계획 이전부터 제품 호출 지점이 없고(정산 응답만 같은 키 집합을 쓴다), 칩이 턴에 붙으려면 그 턴의 평가 결과가 턴 응답과 함께 가야 하는데 그 수송은 SDD 09 §8의 `assessment_ready`, 즉 Phase B다. Phase A는 `reaction.label`이 카테고리 표시명·차감 코드 표시명·"변화 없음" 셋 중 하나가 되는 규칙을 테스트로 고정하는 데까지다.
- `ChapterSettlementJudge`가 활성 계약에서 점수로, 아카이브 계약에서 4/2로 판정하며 후자의 digest가 변경 전과 같다.
- 실제 세션 픽스처 5개의 궤적이 고정되어 있고 목표 50에서 4 PASS / 1 FAIL.
- 전체 테스트가 기준선 환경 실패 3건 외 전부 통과.
