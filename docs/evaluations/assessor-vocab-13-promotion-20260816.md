# Assessor 사유 어휘 13종 승격 — 작업일지 (2026-08-16)

- 스펙: `docs/superpowers/specs/2026-08-16-assessor-vocab-13-promotion-design.md`
- 계획: `docs/superpowers/plans/2026-08-16-assessor-vocab-13-promotion.md`
- 시작 HEAD: `5a85320`(main; hex 정렬 완료 `525d6dc` + 이 승격의 스펙·계획 문서 커밋 포함,
  1748 passed / 158 skipped) / 종료 HEAD: `b9f7597`(이 작업일지 커밋 직전)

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
| `uv run pytest -q` | 1778 passed / 158 skipped (baseline 1748/158, skip은 `pg` 마커만) |
| `ruff check .` | clean |
| `relationship-quest-content publish` / `verify` | created 14 / pointersUpdated 2 (재실행 시 unchanged 69), driftCount 0 |
| `uv run pytest -q -m pg` → 재발행 | 160 passed, 재발행 후 drift 0 |
| `/ready`, 카탈로그 2 | 200 (`GET /v1/characters/han-seoyun`·`wang-dagyeong` 각 3장. `/ready`는 로컬 포트 충돌로 8011 사용, model config `apiKeyEnv` 존재만 확인하므로 더미 `GEMINI_API_KEY`로 통과, provider 호출 없음) |
| dry-run(`validate-split-chapter-dataset`, `run-split-chapter-live` no `--execute`) | 정상 — 단 dry-run이 보여 주는 assessor는 Golden v5.3.1 자체 pin(`first-meeting-turn-assessor-v2`)이라 참고만 |

## 4. 진행 중 run

pin이 rules-v1인 run은 8코드 validator·엔진으로 끝까지 간다. 새 run만 13코드.

## 5. 후속

1. live smoke(ch1 hold_07·pass_01, ch2·ch3 각 1건)로 유효성 중단률·repair율 계측.
2. Golden loader pin(v5.3.1/v0.2.0)과 Langfuse `split-runtime-*` label의 13코드 재발급 여부 결정.
3. 평가 CLI `--assessor-vocabulary` 기본값을 서빙과 맞출지 결정.
4. `distinctPositiveReasons` 공급 7→10 증가에 따른 문턱 재검토(로드맵 4단계 입력).
5. causal-challenge CLI의 live `pipeline_factory`(`src/relationship_quest_chat/evaluation/cli.py`
   ~2118-2149)가 `assessor_vocabulary`를 pin하지 않아 pointer-현행 v3로 컴파일되고, 동결
   데이터셋 `character-chat-causal-challenge-v1.0.0`(manifest `assessorVocabulary: v2`)의
   preflight 가드에 걸린다 — `--execute` 경로만 영향, 데이터셋 re-pin 또는 CLI 명시 override 필요.
6. `evaluation/observability/langfuse_modular_prompt.py`의
   `build_repository_modular_prompt_definitions` 기본 `vocabulary="v2"`와 "Defaults match the
   authored split prompt bundles" docstring이 낡음(mirror 갱신은 이번 범위 밖).
7. pg 스위트의 워커 job-claim 순서 플레이크(`test_poc_identity_idempotency`·`test_chat_worker`
   pg 테스트, main에서도 재현)는 이 승격과 무관한 pre-existing 결함으로 기록.
