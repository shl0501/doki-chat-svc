# Assessor Vendor A/B (Gemini vs GPT-5.6 Luna vs Grok 4.5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ch1 Golden 시나리오 3종을 3-arm(assessor 모델만 교체: 현행 Gemini 3.6 Flash / GPT-5.6 Luna / Grok 4.5)으로 live 실행해 중간발표 장표용 벤더 비교 실측 데이터를 만들고, Langfuse에 세션·트레이스로 남긴다.

**Architecture:** 기존 `run-split-chapter-live` 러너를 그대로 쓰되, (1) 범용 OpenAI-호환 chat adapter를 추가해 factory에 `("openai"|"xai", "openai-chat-completions")`를 등록하고, (2) `SplitPromptCompiler`에 assessor model config 주입 knob + CLI `--assessor-model-config` 플래그를 추가한다. dialogue/final writer는 Gemini 고정(단일 변수 원칙). override arm에서는 ASSESSOR 역할의 Langfuse managed-prompt 바인딩 검증만 생략한다(mirror config가 모델 버전·digest를 byte-pin하므로 — 트레이스·세션·스코어는 gateway 경유라 그대로 남는다).

**Tech Stack:** Python 3.11+, uv, pytest, openai SDK(기존 의존성, >=2.43), Langfuse(기존 배선).

## Global Constraints

- **커밋 금지**: CLAUDE.md §9 — commit/push는 사용자가 명시적으로 요청할 때만. 모든 태스크는 working tree에 변경만 남긴다. 각 태스크의 "Commit" 단계는 없음.
- **versioned 자산 제자리 수정 금지**: 기존 `data/models/*.json`, 기존 Golden manifest, `ASSESSOR_MODEL_CONFIG_VERSION` 상수(= `assessor-gemini-3-6-flash-low-v1`)는 변경하지 않는다. 새 파일 추가만.
- **단일 변수**: arm 간 차이는 assessor model config 하나뿐. prompt(label `split-runtime-v2`, assessor prompt v2 기본값)·vocabulary(v2)·writer-register(v1)·dataset(v5.3.1)은 전 arm 동일.
- **기존 Gemini 어댑터 wire byte-불변**: `GeminiOpenAICompatibleAuthorClient`의 기존 동작·가드·테스트는 결과적으로 무변경이어야 한다(리팩토링으로 내부 구조가 바뀌어도 `tests/test_gemini_openai_compatible_adapter.py`는 수정 없이 통과).
- API 키를 로그·artifact·대화에 출력하지 않는다.
- live 실행 전 dry-run으로 콜 예산 확인. 총 예산: base ~129 / repair 상한 ~258 attempts (아래 Task 5).
- 확정 모델 ID(2026-08-12 `/v1/models` 실조회): `gpt-5.6-luna`, `grok-4.5`.

---

### Task 1: 새 assessor model config 2종

**Files:**
- Create: `data/models/assessor-openai-gpt-5-6-luna-low-v1.json`
- Create: `data/models/assessor-xai-grok-4-5-v1.json`
- Test: `tests/test_vendor_assessor_model_configs.py`

**Interfaces:**
- Consumes: `LocalModelConfigRegistry` (`src/relationship_quest_chat/domain/model_config.py:33`) — 로더는 provider enum이 없어 무변경 통과.
- Produces: configVersion 문자열 `assessor-openai-gpt-5-6-luna-low-v1`, `assessor-xai-grok-4-5-v1` (Task 2 factory 테스트와 Task 3 CLI 플래그 값이 이 문자열을 사용).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_vendor_assessor_model_configs.py
from pathlib import Path

import pytest

from relationship_quest_chat.domain.model_config import LocalModelConfigRegistry

_MODELS_DIR = Path(__file__).resolve().parents[1] / "data" / "models"


@pytest.mark.parametrize(
    ("version", "provider", "base_url", "api_key_env", "model", "effort"),
    [
        (
            "assessor-openai-gpt-5-6-luna-low-v1",
            "openai",
            "https://api.openai.com/v1",
            "OPENAI_API_KEY",
            "gpt-5.6-luna",
            "low",
        ),
        (
            "assessor-xai-grok-4-5-v1",
            "xai",
            "https://api.x.ai/v1",
            "XAI_API_KEY",
            "grok-4.5",
            "none",
        ),
    ],
)
def test_vendor_assessor_configs_resolve_with_pinned_wire(
    version, provider, base_url, api_key_env, model, effort
):
    config = LocalModelConfigRegistry(_MODELS_DIR).resolve(version)
    assert config.provider == provider
    assert config.endpoint == "openai-chat-completions"
    assert config.base_url == base_url
    assert config.api_key_env == api_key_env
    assert config.model == model
    assert config.reasoning_effort == effort
    assert config.temperature is None
    assert config.max_output_tokens == 1200
    assert config.max_retries == 0
    assert config.store is False
```

(주의: `WriterModelConfig`의 실제 속성명은 `model_config.py:16-30`에서 확인해 맞출 것 — snake_case 매핑이 다르면 테스트 쪽을 실제 속성명으로 수정.)

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_vendor_assessor_model_configs.py -v`
Expected: FAIL (config 파일 없음 — resolve 시 파일 미존재 에러)

- [ ] **Step 3: Write the two config files**

```json
// data/models/assessor-openai-gpt-5-6-luna-low-v1.json
{
  "configVersion": "assessor-openai-gpt-5-6-luna-low-v1",
  "provider": "openai",
  "endpoint": "openai-chat-completions",
  "baseUrl": "https://api.openai.com/v1",
  "apiKeyEnv": "OPENAI_API_KEY",
  "model": "gpt-5.6-luna",
  "reasoningEffort": "low",
  "temperature": null,
  "maxOutputTokens": 1200,
  "timeoutSeconds": 60,
  "maxRetries": 0,
  "store": false
}
```

```json
// data/models/assessor-xai-grok-4-5-v1.json
{
  "configVersion": "assessor-xai-grok-4-5-v1",
  "provider": "xai",
  "endpoint": "openai-chat-completions",
  "baseUrl": "https://api.x.ai/v1",
  "apiKeyEnv": "XAI_API_KEY",
  "model": "grok-4.5",
  "reasoningEffort": "none",
  "temperature": null,
  "maxOutputTokens": 1200,
  "timeoutSeconds": 60,
  "maxRetries": 0,
  "store": false
}
```

근거: 기준선 `assessor-gemini-3-6-flash-low-v1.json`과 동일한 토큰·타임아웃·재시도. Grok 4 계열은 `reasoning_effort` 파라미터를 거부하므로 `"none"`(Task 2에서 "none"이면 파라미터 생략) — 이 조건 차이는 평가 문서에 명기한다.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_vendor_assessor_model_configs.py -v`
Expected: PASS (2 cases)

---

### Task 2: 범용 OpenAI-호환 chat adapter + factory 등록

**Files:**
- Create: `src/relationship_quest_chat/adapters/llm/openai_compatible_chat.py`
- Modify: `src/relationship_quest_chat/adapters/llm/factory.py` (`_AUTHOR_ADAPTERS`, `factory.py:52-55`)
- Test: `tests/test_openai_compatible_chat_adapter.py`
- Test(extend): `tests/test_author_adapter_factory.py`

**Interfaces:**
- Consumes: `WriterModelConfig`, `StructuredAuthorRequest`/`StructuredAuthorCompletion`(`ports/author.py:24-32`), 기존 Gemini adapter의 스트리밍/usage 수집 패턴(`adapters/llm/gemini_openai_compatible.py`).
- Produces: `OpenAICompatibleChatAuthorClient(config, api_key, ...)` — factory가 `("openai", "openai-chat-completions")`, `("xai", "openai-chat-completions")` 키로 빌드. `completion.provider == config.provider`.

**시작 전 읽을 것:** `gemini_openai_compatible.py` 전체(특히 스트리밍 수집 `:107-146`, usage `:141-145, 269+`, 에러 분류 `:291-297`), `factory.py`의 `_gemini_chat` 빌더(`:27-49` — Langfuse `langfuse.openai` 래핑), `split_generation.py`가 catch하는 예외 타입(어댑터가 던져야 할 transient/permanent 예외 계약 — Gemini adapter와 동일 base 예외를 던질 것. Gemini-named 클래스가 port 레벨 base를 상속하면 그 base를 새 모듈에서 재사용, 아니면 동일 시그니처의 형제 클래스를 정의하고 pipeline이 실제로 잡는 타입인지 확인).

**Gemini adapter와 의도적으로 다른 점 4가지 (테스트로 고정):**
1. `reasoning_effort`: config 값이 `"none"`이면 요청에서 **생략**, 그 외엔 그대로 전송.
2. `temperature`: null이면 생략, non-null이면 전송 (Gemini adapter는 non-null이 ValueError — 새 adapter는 `openai_responses.py:70-71` 방식).
3. `response_format.json_schema.strict`: **False** (OpenAI strict 모드는 `additionalProperties`/전체 `required`/`maxItems` 제약으로 400 위험 — 도메인 validator + 1회 repair가 스키마 준수를 담당하는 기존 구조는 동일하므로 유효성 지표는 도메인 레이어에서 동일 기준으로 비교됨). 스키마는 Gemini 전용 narrowing(`_gemini_compatible_schema`) 없이 repo 스키마 원본을 전송.
4. `completion.provider = config.provider` (하드코딩 금지 — run-config/Langfuse 라벨링이 이 값을 신뢰).

**동일하게 유지:** `max_completion_tokens`(=config.maxOutputTokens), `stream=True` + `stream_options={"include_usage": True}`, 최소 1 content 토큰 요구, finish_reason 검사, request↔config `model_config_version` 동등성 가드, usage 필드 채움(비면 turn-results.jsonl의 usage가 null이 되어 비교 불가).

**Factory 등록** — Langfuse 추적이 되는 `_gemini_chat`와 같은 패턴의 빌더로 등록할 것 (`_openai_responses`는 tracing을 무시하므로 참조 금지):

```python
_AUTHOR_ADAPTERS: dict[tuple[str, str], AuthorClientBuilder] = {
    ("openai", "responses"): _openai_responses,
    ("google-gemini", "openai-chat-completions"): _gemini_chat,
    ("openai", "openai-chat-completions"): _openai_compatible_chat,
    ("xai", "openai-chat-completions"): _openai_compatible_chat,
}
```

- [ ] **Step 1: Write the failing tests** — `tests/test_openai_compatible_chat_adapter.py`에 `tests/test_gemini_openai_compatible_adapter.py:109`의 wire-pinning 테스트를 본떠 작성 (fake OpenAI client/스트림 주입 방식 동일):

```python
# 핵심 어서션 (openai config: assessor-openai-gpt-5-6-luna-low-v1 resolve)
call = fake_client.captured_kwargs
assert call["model"] == "gpt-5.6-luna"
assert call["reasoning_effort"] == "low"
assert call["max_completion_tokens"] == 1200
assert "temperature" not in call
assert call["response_format"]["json_schema"]["strict"] is False
assert completion.provider == "openai"

# grok config (assessor-xai-grok-4-5-v1): reasoning_effort 생략
assert "reasoning_effort" not in fake_client.captured_kwargs
assert completion.provider == "xai"

# 버전 불일치 가드 (Gemini adapter와 동일 계약)
with pytest.raises(ValueError):
    client.complete_structured(request_with_other_model_config_version)
```

그리고 `tests/test_author_adapter_factory.py`에 두 등록 케이스 추가(기존 `test_model_config_selects_provider_adapter_and_key_name` 패턴, key env가 `OPENAI_API_KEY`/`XAI_API_KEY`인지 포함).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_openai_compatible_chat_adapter.py tests/test_author_adapter_factory.py -v`
Expected: 새 테스트 전부 FAIL (모듈/등록 없음), 기존 factory 테스트 2건은 PASS 유지

- [ ] **Step 3: Implement adapter + registrations** (위 명세대로. Gemini 모듈에서 스트리밍 수집·usage·에러 분류 로직을 공용 헬퍼로 추출해도 되고 복제해도 됨 — 단 Gemini 테스트 무수정 통과가 조건)

- [ ] **Step 4: Run the full test suite**

Run: `uv run pytest -q && uv run ruff check .`
Expected: 전체 PASS (기존 797 + 신규), ruff clean. 특히 `tests/test_gemini_openai_compatible_adapter.py` 무수정 통과 확인.

---

### Task 3: assessor 모델 오버라이드 seam (compiler knob + CLI 플래그 + 바인딩 스킵)

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` (`SplitPromptCompiler.__init__` `:247-257`, `compile_assessment` `:390`)
- Modify: `src/relationship_quest_chat/evaluation/cli.py` (`run-split-chapter-live` subparser `:268-293`, handler `_run_split_chapter_live` `:2156-2297`, 바인딩 resolve `_chapter_prompt_bindings` `:1864-1906`)
- Modify(필요 시): `src/relationship_quest_chat/evaluation/split_chapter_live.py` (per-role 바인딩 부재 허용)
- Test: `tests/test_evaluation_cli.py` (extend), `tests/test_split_prompting.py` (extend — 기존 pin 테스트 무수정)

**Interfaces:**
- Consumes: Task 1 configVersion 문자열, Task 2 factory 등록.
- Produces: CLI `--assessor-model-config <configVersion>` (기본 None = 현행 동작 100% 불변). `SplitPromptCompiler(assessor_model_config_version=...)` 생성자 인자.

**동작 명세:**
1. `SplitPromptCompiler.__init__`에 `assessor_model_config_version: str = ASSESSOR_MODEL_CONFIG_VERSION` 추가. `compile_assessment`의 `model_config_version` 기본값을 인스턴스 값으로(시그니처 기본을 `None`으로 바꾸고 내부에서 fallback). 호출부(`split_generation.py:336-343`)는 무수정 — 인자 없이 부르면 인스턴스 값 사용.
2. CLI 플래그 `--assessor-model-config` (default None):
   - 지정 시 registry로 resolve → `model_configs["ASSESSOR"]`를 교체(이후 클라이언트 빌드 `:2246-2251`·run-config 기록·dry-run 출력이 자동으로 오버라이드 반영).
   - env pre-check(`:2219-2223`)가 오버라이드 config의 `apiKeyEnv`를 검사하도록.
   - compiler 생성(`:2263-2265`)에 오버라이드 버전 전달.
   - **ASSESSOR managed-prompt 바인딩 생략**: mirror config가 `modelConfigVersion/digest`를 byte-pin(`langfuse_split_prompt.py:571-577`)하므로 오버라이드 시 `_assert_remote_matches`가 반드시 실패한다. 오버라이드가 있으면 ASSESSOR 역할만 바인딩 resolve/verify를 건너뛰고 assessor 클라이언트의 `langfuse_prompt=None`으로 빌드. dialogue/final 바인딩은 그대로 검증. run-config의 `prompts.langfuse.ASSESSOR`는 null 기록(사유 필드 `"assessorBindingSkipped": true` 등으로 남기면 더 좋음).
   - Golden loader 가드(`split_golden_loader.py:196-204`)는 compiler 상수 무변경이므로 그대로 통과 — 건드리지 말 것.
3. dry-run(기본, `--execute` 없음) 출력의 `models.ASSESSOR` 블록에 오버라이드가 보여야 한다(예산 확인 시 arm 식별용).

- [ ] **Step 1: Write the failing tests** — `tests/test_evaluation_cli.py`의 기존 dry-run 테스트(`:74-75` 패턴)를 본떠:

```python
def test_split_live_dry_run_with_assessor_model_override(...):
    # run-split-chapter-live --dataset <v5.3.1> --scenario-id split_arranged_early_proposal_hold_07 \
    #   --assessor-model-config assessor-openai-gpt-5-6-luna-low-v1   (dry run)
    payload = ...  # 기존 테스트와 같은 방식으로 stdout JSON 파싱
    assert payload["models"]["ASSESSOR"]["configVersion"] == "assessor-openai-gpt-5-6-luna-low-v1"
    assert payload["models"]["ASSESSOR"]["provider"] == "openai"
    assert payload["models"]["DIALOGUE"]["provider"] == "google-gemini"  # 단일 변수 확인

def test_split_live_execute_with_override_requires_openai_key(...):
    # --execute + OPENAI_API_KEY 미설정 → 기존 :106 패턴과 같은 에러 메시지에 OPENAI_API_KEY 명시
```

compiler 단위 테스트(`tests/test_split_prompting.py`에 추가, 기존 pin 테스트 무수정):

```python
def test_compiler_assessor_model_config_override_stamps_compiled_prompt():
    compiler = SplitPromptCompiler(..., assessor_model_config_version="assessor-xai-grok-4-5-v1")
    compiled = compiler.compile_assessment(...)
    assert compiled.model_config_version == "assessor-xai-grok-4-5-v1"

def test_compiler_default_assessor_model_config_unchanged():
    assert SplitPromptCompiler(...).compile_assessment(...).model_config_version == \
        "assessor-gemini-3-6-flash-low-v1"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_evaluation_cli.py tests/test_split_prompting.py -v`
Expected: 신규 FAIL, 기존 PASS

- [ ] **Step 3: Implement** (위 동작 명세 1~3. 바인딩 생략 경로에서 runner/`split_chapter_live.py`가 per-role 부재를 허용하는지 확인하고 필요한 최소 수정)

- [ ] **Step 4: Run the full suite**

Run: `uv run pytest -q && uv run ruff check .`
Expected: 전체 PASS + ruff clean

---

### Task 4: 감독자 게이트 (메인 세션이 직접 수행 — 서브에이전트 위임 금지)

- [ ] `git diff` 전체를 메인 세션이 직접 읽고 검토 (범위 밖 수정·상수 변경·versioned 자산 제자리 수정 없는지)
- [ ] `uv run ruff check .` / `uv run pytest -q` 를 감독자 셸에서 재실행해 통과 확인
- [ ] `uv run relationship-quest-eval validate-split-chapter-dataset --dataset data/evaluation/core-split-chapter-golden-v5.3.1` (read-only) 통과 확인

---

### Task 5: 실행 — dry-run 예산 → wire smoke → 본 실행 9 runs

**시나리오 (판정 변별력 기준 선정):**
| scenarioId | 기대 | base/max (per run) | 선정 사유 |
|---|---|---|---|
| `split_arranged_minimal_readiness_pass_13` | PASS | 15/30 | 정산 경계값 PASS — assessor 신용 판정 변별 |
| `split_chance_near_miss_hold_14` | HOLD | 11/22 | 경계 바로 아래 HOLD — 과대 credit 검출 |
| `split_chance_ungrounded_musical_fail_09` | FAIL | 15/30 | terminal blocker 경로 |

**Arms & run IDs:** `vendor-ab-{gem|gpt|grok}-{pass13|hold14|fail09}-20260812`
- gem: 플래그 없음(현행 기본), gpt: `--assessor-model-config assessor-openai-gpt-5-6-luna-low-v1`, grok: `--assessor-model-config assessor-xai-grok-4-5-v1`

**콜 예산:** 본 실행 3 arms × (15+11+15)=123 base / 246 ceiling. wire smoke(hold_07, 3/6) gpt·grok 2회 = +6/12. **총 129 base / 258 ceiling.** 예상 비용 수 달러 미만.

- [ ] **Step 1: Dry-run 9건** (`--execute` 없이 각 arm×scenario) — `callBudget`과 `models.ASSESSOR` 블록이 위 표와 일치하는지 기록
- [ ] **Step 2: Wire smoke** — `split_arranged_early_proposal_hold_07`을 gpt arm, grok arm 각 1회 `--execute` (run ID `vendor-ab-{gpt|grok}-smoke07-20260812`). provider 400(파라미터/스키마 거부)·usage null 여부를 turn-results.jsonl에서 즉시 확인. 실패 시 **중단하고 보고** (재시도·수정 임의 진행 금지)
- [ ] **Step 3: 본 실행 9건** — 순차 실행: gem 3 → gpt 3 → grok 3. 각 run 종료 시 summary.json의 `runStatus/goldenStatus/actualOutcome/providerCalls.totalAttempts` 기록
- [ ] **Step 4: Langfuse 확인** — 세션 `vendor-ab-*-20260812` 11건(스모크 포함)이 조회되는지 확인, 세션 score(`relationship_final_*`, `chapter_final_character_act`)와 trace score(`golden_outcome_match`) 존재 확인

---

### Task 6: 집계 + 평가 문서 + 장표 표

**Files:**
- Create: `docs/evaluations/assessor-vendor-ab-20260812.md`

- [ ] **Step 1: 집계 스크립트(스크래치, 비보존)로 run 디렉터리 파싱** — 각 run의 `summary.json` + `turn-results.jsonl`에서: `goldenStatus`, `actualOutcome` vs expected, assessment `totalAttempts` 대비 base(= repairs), assessment 최초 시도 유효율, assessment TTFT p50 / providerLatencyMs p50, assessment usage 합계(input/output tokens)
- [ ] **Step 2: 비용 계산** — usage 합계 × 단가($/1M: Gemini 1.50/7.50, GPT-5.6 Luna 0.20/1.20, Grok 4.5 2.00/6.00) → arm당 assessment 비용, 판당 환산
- [ ] **Step 3: 평가 문서 작성** — 구성: 목적(중간발표 벤더 비교)/설계(단일 변수, 바인딩 스킵 명기, Grok reasoning_effort 미지원 조건 차이 명기, GPT·Grok은 프롬프트 무수정 이식 조건임을 각주)/arm×scenario 결과 표/유효성·지연·비용 표/한계(n=3, 프롬프트 튜닝 confound)/Langfuse 세션 ID 목록
- [ ] **Step 4: 장표용 요약 표 1개** — 행: 3 arms, 열: Golden 일치(n/3), 최초 시도 유효율, repair 수, 판정 지연 p50, 판당 assessor 비용
