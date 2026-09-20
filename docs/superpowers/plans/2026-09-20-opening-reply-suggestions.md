# Continuous Reply Suggestions Implementation Plan

> **For agentic workers:** 이 계획은 `superpowers:executing-plans`로 순서대로 구현하는 방식을 권장한다. 독립 작업을 위임할 때는 `superpowers:subagent-driven-development`를 적용한다. 체크박스는 실행·검증 완료 시에만 변경한다.

**Goal:** Gemini 3.5 Flash-Lite로 매 캐릭터 응답에 답할 사용자 발화 세 개를 빠르게 제공하고, 이후 DeepSeek 비교를 같은 API 계약으로 수행할 수 있게 한다.

**Architecture:** chat-svc에 독립적인 추천 use case와 PostgreSQL 결과 저장을 추가한다. 확정 캐릭터 응답 직후 제한된 prefetch를 시작하고, api-svc는 응답 turn 소유권을 확인하여 별도 JSON API를 중계한다. 기존 대사 SSE·턴·공략도 원장에는 추천 생성의 부작용을 넣지 않는다.

**Tech Stack:** Python/FastAPI, PostgreSQL/SQLAlchemy, 기존 Google Gen AI native async adapter, React/TypeScript WEB, Swift iOS, Backoffice eval-svc를 사용한다.

**Spec:** [매 캐릭터 응답 후 추천 답변 설계](../specs/2026-09-20-opening-reply-suggestions-design.md)를 함께 읽는다.

상태: 2026-09-20 chat-svc·api-svc·WEB·Backoffice 구현과 관련 게이트 검증을 완료했다. Gemini live 합성 호출에서 구조화 추천 3개를 확인했다. iOS는 마지막 사용자 요청으로 변경 전체를 되돌리고 이번 범위에서 제외했다. 아래 원계획의 iOS 항목은 미수행 대상으로 남긴다. 실제 품질 평가·운영 발행·배포는 미완료다. 현행 결과는 [구현 검증 보고서](2026-09-20-reply-suggestions-implementation-report.md)를 따른다.

## 사용자 범위 변경과 실행 적용

오프닝 한 번으로 제한했던 조건은 사용자 요청에 따라 폐기한다. 캐릭터의 매 확정 응답 뒤에 같은 추천 파이프라인을 실행한다. basedOnTurnNo는 0 이상 정수이며 DB UNIQUE는 run×turn이다. 입력이 닫힌 마지막 턴·종료 상태는 생성하지 않는다. FREE_CHAT은 점수 기준 없이 문맥상 자연스러운 발화를 추천한다. Task 3–7의 입력·캐시·hook·stale 검증을 모두 이 기준으로 일반화한다. 파일명과 Task 번호는 진행 중 작업의 연속성을 위해 유지한다.

## Global Constraints

- 모델은 `gemini-3.5-flash-lite`, 역할은 `reply_suggester`, thinking은 `minimal`, native `generate-content`를 사용한다.
- 첫 릴리스는 `locale=ko`의 모든 입력 가능한 캐릭터 응답에 적용한다. opening은 basedOnTurnNo=0, 일반 응답은 N이며 FREE_CHAT도 포함한다. gate가 없으면 scoring block을 생략한다. 영어 추천은 제외한다.
- 결과는 정확히 3개, 각 1~80자, schema는 `reply-suggestions-v1`이다. 정상 실행에서는 세트당 provider 한 번이며 crash 복구에만 최대 한 번 추가 호출을 허용한다. 입력 digest가 달라졌으면 복구하지 않는다. 자동 repair·model fallback·후보별 online assessment는 없다.
- provider 결과 대기 2.5초(SDK transport deadline과 별개), 실행 결과 채택 deadline 3초, lease 10초, POST 관찰 1.2초, api-svc 총 upstream deadline 2초, client 대기 3초를 초기값으로 쓴다.
- replica별 실행 슬롯 4개·실행 대기열 0개·POST 관찰자 8개로 시작한다. 본 대화 자원과 분리하며 슬롯 초과를 무제한 큐로 우회하지 않는다.
- 추천 생성·노출·선택은 turn·transcript·score를 바꾸지 않는다. 선택은 입력창을 채우고 기존 전송 버튼으로 제출한다.
- immutable asset 제자리 수정과 수동 chain 재발급을 금지한다. 새 revision, bump 도구, served-wire diff를 사용한다.
- PostgreSQL 테스트는 disposable `rqc_test_*` DB에서만 실행한다. migration 번호는 실행 시 head 뒤에 배정한다.
- commit·push·운영 release는 이 계획 작성에 포함하지 않는다. 기존 미커밋 변경과 locale 작업을 보존한다.

## Review Focus

1. 저작 opening의 READY fast path와 fallback이 모두 동일한 추천 hook에 도달하는지 Task 5에서 검증한다.
2. 사용자 입력이 접수됐지만 아직 commit되지 않은 순간에도 과거 추천을 숨기는지 Task 3·4·7에서 검증한다.
3. 두 replica와 crash 복구의 이전 claim이 새 결과를 덮어쓰지 않는지 Task 3에서 검증한다.
4. 구 profile을 읽거나 다시 컴파일할 때 hash를 바꾸지 않는지 Task 2에서 검증한다.
5. public 추천 요청이 room·call·run을 만들거나 opening 실패를 재시도하지 않는지 Task 6·7에서 검증한다.

## 작업 경계와 실행 순서

아래 경로는 저장소 루트 기준이다. `chat-svc`는 이 저장소, `api-svc`는 `/Users/johnhuh619/projects/api-svc`, `frontend`는 `/Users/johnhuh619/projects/frontend`, `backoffice`는 `/Users/johnhuh619/projects/backoffice`를 뜻한다.

```text
1. 모델 transport·출력 계약
   → 2. immutable 콘텐츠·prompt 조립
   → 3. DB claim·저장·복구
   → 4. coordinator·내부 HTTP
   → 5. 모든 확정 캐릭터 응답의 prefetch
   → 6. public API 중계
   → 7. WEB·iOS 연결
   → 8. 실제 품질·속도 평가
   → 9. 통합 게이트·발행·배포

후속: Gemini 결과 확보 → DeepSeek adapter·profile → 같은 평가 세트 비교
```

각 작업은 먼저 실패하는 동작 테스트를 작성하고 최소 구현 후 해당 테스트를 통과시킨다. 전체 gate는 통합 지점에서 수행한다. 의미 없는 schema 필드 나열 테스트나 소스 문자열 검사는 추가하지 않는다.

## Task 1: 모델 transport와 출력 계약을 고정한다

**Files — chat-svc**

- 생성: `src/relationship_quest_chat/domain/reply_suggestions.py`에서 결과 타입·schema·validator를 정의한다.
- 생성: `data/models/reply-suggester-gemini-3-5-flash-lite-native-minimal-v1.json`에 설계 §4의 설정을 둔다.
- 기존 연결: `src/relationship_quest_chat/ports/author.py`, `adapters/llm/gemini_native.py`, `adapters/llm/factory.py`를 사용한다. 모델을 이유로 기존 dialogue 분기를 변경하지 않는다.
- 생성: `tests/domain/test_reply_suggestions.py`, `tests/adapters/llm/test_reply_suggestions_gemini.py`를 작성한다.
- 생성: `scripts/reply_suggestions_smoke.py`는 합성 입력 한 세트의 transport·usage·latency만 확인한다. 품질 judge를 넣지 않는다.

**Interfaces**

```python
REPLY_SUGGESTIONS_SCHEMA_VERSION = "reply-suggestions-v1"

class InvalidReplySuggestions(ValueError):
    pass

def validate_reply_texts(payload: object) -> tuple[str, str, str]:
    # JSON 구조, trim, 1..80자, 제어문자, 정규화 중복을 검증한다.
    ...
```

`...`는 Python Protocol과 설계 signature의 본문 표기다. 실제 구현에 미구현 본문을 남기라는 의미가 아니다. 안전 정책 검사는 Task 4 application에서 수행한다.

- [ ] JSON schema에 정확히 세 문자열·80자·extra field 거부를 정의하고 다음 동작 테스트를 작성한다.

```python
def test_trimmed_duplicate_is_rejected():
    import pytest
    from relationship_quest_chat.domain.reply_suggestions import (
        InvalidReplySuggestions, validate_reply_texts,
    )
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["안녕하세요", " 안녕하세요 ", "반가워요"]})

def test_valid_three_replies_keep_order():
    from relationship_quest_chat.domain.reply_suggestions import validate_reply_texts
    assert validate_reply_texts({"replies": ["반가워요.", "여기 자주 오세요?", "편하게 이야기해요."]}) == (
        "반가워요.", "여기 자주 오세요?", "편하게 이야기해요.",
    )
```

- [ ] 두 개·네 개·빈 값·81자·JSON 문자열 root·unknown field·제어 문자·Unicode 정규화 중복도 같은 테스트 파일에서 검증한다.
- [ ] fake async Gemini client로 `application/json`, response schema, minimal thinking, 768 output limit, retry 1 attempt와 request config revision을 확인한다. timeout·cancel·MAX_TOKENS·invalid JSON을 성공으로 취급하지 않는 테스트를 추가한다.
- [ ] 위 테스트가 실패하는 것을 확인한 뒤 validator와 새 model asset을 구현한다. 기존 native adapter를 재사용하며 필요한 변경은 해당 failure에 한정한다.
- [ ] 합성 캐릭터·opening만 쓰는 smoke script를 만든다. `--execute` 없이는 호출 계획만 출력하고, 실행 시 문자열 원문 대신 model ID·usage·완료 시간·schema 통과 여부를 출력한다.
- [ ] 실제 계정에서 model ID·minimal·native structured output을 확인한다. 비지원 오류라면 다른 모델로 조용히 바꾸지 않고 transport/config 문제를 고친다. 허용 모델은 계속 3.5 Flash-Lite다.

```bash
uv run pytest tests/domain/test_reply_suggestions.py tests/adapters/llm/test_reply_suggestions_gemini.py -q
uv run python scripts/reply_suggestions_smoke.py --execute
```

**완료 조건:** 새 모델 호출과 JSON 계약을 확인하고 응답 원문 없이 transport 결과를 기록한다. live 미실행이면 mock 통과와 live 미검증을 구분한다.

Gemini live probe에서 HTTP deadline 2.5초가 최소 10초 제약으로 거부되었다. Task 1에 SDK transport deadline과 application timeout 분리, 2.5초 결과 대기 제한과 SDK cleanup 분리 검증, 수정 후 실제 structured-output smoke를 추가한다. 기존 모델의 transport 동작은 회귀 테스트한다.

- [ ] 검증 전에 원문에서 Cc/Cf/Cs/Zl/Zp를 거부하고 일반 공백을 trim한다. `2**31`, 앞뒤 개행, U+2028/U+2029, 저장 port와 domain 검증의 불일치를 회귀 테스트한다. 내부 reason-code 노출은 Task 4에서 pinned rule code 집합으로 별도 검사한다.
- [ ] smoke는 환경 변수의 키를 우선하고 dotenv는 명시 경로의 fallback으로 사용한다. `--child` 단독 실행도 `--execute` 없이 외부 호출하지 않아야 한다. 예상하지 못한 예외의 stderr는 원문 재출력하지 않고 안정된 오류 코드로 기록한다.

## Task 2: 선택 역할과 짧은 prompt를 immutable profile에 연결한다

**Files — chat-svc**

- 수정: `domain/prompting/bundles.py`, `domain/prompting/frame.py`, `domain/content/aggregates.py`에 선택 추천 role·frame·model selection을 추가한다.
- 수정: `content_cli/compiler.py`, `adapters/content/compiled_repository.py`에서 profile 직렬화·재수화를 연결한다. PostgreSQL content load 경로도 동일 compiled decoder를 사용하는지 확인한다.
- 생성: `domain/prompting/reply_suggestions.py`에서 추천 전용 입력을 조립한다.
- 생성: `adapters/llm/reply_suggestion_clients.py`에서 pinned profile로 `AsyncStructuredAuthorClient`를 생성한다. 기존 `RoleClients`의 필수 dialogue tuple을 억지로 늘리지 않는다.
- 수정: `content_cli/bump.py`와 `scripts/db_ops/content_release.py`는 optional role 발행을 지원하는 데 필요한 부분만 확장한다.
- 생성: `tests/domain/prompting/test_reply_suggestion_prompt.py`, `tests/content_cli/test_reply_suggestions.py`와 `tests/adapters/content/test_reply_suggestion_profile.py`를 작성한다.
- 생성: frame·bundle의 새 revision을 작성하며 이름은 bump 결과를 사용한다. 기존 revision에 필드를 덧붙이지 않는다.

**Interfaces**

```python
from dataclasses import dataclass
from relationship_quest_chat.ports.author import StructuredAuthorRequest

@dataclass(frozen=True)
class ReplySuggestionPromptInput:
    character_reply: str
    user_message: str | None
    public_character_context: str
    scene_context: str
    scoring_context: str
    carryover_pairs: tuple[tuple[str, str], ...]
    recent_pairs: tuple[tuple[str, str], ...]
    based_on_turn_no: int
    assessed_through_turn: int

def build_reply_suggestion_request(
    *, context: ReplySuggestionPromptInput, instruction: str,
    model_config_revision: str, prompt_version: str,
) -> StructuredAuthorRequest:
    ...
```

FREE_CHAT에는 scoring_context를 빈 문자열로 전달한다. 일반 턴은 직전 user+확정 character 응답과 제한된 recent_pairs, 평가 watermark를 사용하며 assessment를 기다리지 않는다. scoring_context의 원천은 run이 pin한 rule set과 frame의 reason semantics다. 요약을 새 LLM에 맡기지 않는다. source field 선택과 문자 제한은 deterministic renderer가 수행한다. native client는 `clients_for(profile)` 형태의 전용 factory로 반환한다.

- [ ] 구 fixture의 profile payload·hash·revision 불변, 신규 role pin·재수화, 잘못된 model/frame 참조 발행 거부 테스트를 작성하고 실패를 확인한다.
- [ ] 추천 role이 없는 payload에는 새 optional key를 출력하지 않는 serializer를 구현한다. by_role은 선택값이 있을 때만 `reply_suggester`를 포함한다.
- [ ] 신 profile에 `promptRoles.replySuggestions`를 넣고 locale 대상이 아니면 선택 role을 제외한다. gate 없는 FREE_CHAT은 role을 포함하되 scoring block을 생략한다. old run을 current release로 재해석하지 않는다.
- [ ] 공개 성향과 비공개 배경을 구분하여 renderer의 필드를 명시적으로 선택한다. opening은 확정 segments만 읽고, carryover는 최근 확정 쌍 두 개와 발화당 300자로 제한한다.
- [ ] 전체 12,000자 budget은 carryover와 부가 성향부터 줄이고 필수 데이터 초과는 `CONTEXT_TOO_LARGE`로 실패시킨다. 프롬프트에 예시용 유저 취미를 사실처럼 넣지 않는다.
- [ ] frame의 지시문은 설계 §4에서 시작하고 bundle은 장면 로컬 규칙만 가진다. 평가 reason·가중치 숫자를 새 상수로 복제하지 않는다.
- [ ] 범위를 줄인 prompt에서도 현재 장면·말높임·스테이지 경계를 보존하는 테스트와, 서로 다른 두 profile의 모델 선택이 섞이지 않는 테스트를 통과시킨다.

```bash
uv run pytest tests/domain/prompting/test_reply_suggestion_prompt.py tests/content_cli/test_reply_suggestions.py tests/adapters/content/test_reply_suggestion_profile.py -q
uv run python -m scripts.db_ops.content_release bump --help
uv run python scripts/freeze_served_wire.py
```

**완료 조건:** profile별 추천 설정이 재기동 후 동일하고, old profile의 기존 wire는 동일하며, 새 추천 wire만 의도한 diff를 만든다.

- [ ] bundle/frame은 새 schema version으로 추천 필드를 지원한다. 기존 exact-set parser와 old profile hash를 유지하며 FREE_CHAT의 assessment-null 규칙과 분리한다.
- [ ] 점수 문맥은 `AffinityRules.for_version(gate.affinity.rules_version)`, gate의 category weights, 확정 EvidenceLedger로 만든다. 구 4축 novelty curve를 사용하지 않는다. 반복 횟수와 남은 category cap을 이미 평가된 prefix 기준으로 반영한다. 후보별 LLM assessor는 호출하지 않는다.
- [ ] `RunHandle.require()`는 전체 run과 lineage 및 dialogue pipeline을 재수화하므로 추천의 GET·폴링·새 실행에 사용하지 않는다. Task 3의 bounded reader로 기준 발화, 이전 두 쌍, carryover 두 쌍과 필요한 evidence만 읽고 최신 profile이 아닌 pinned content ref를 사용한다.

## Task 3: PostgreSQL claim·결과 저장·복구를 구현한다

**Files — chat-svc**

- 생성: `ports/reply_suggestion_repository.py`, `adapters/storage/postgres/reply_suggestions.py`, `adapters/storage/reply_suggestions_memory.py`를 작성한다.
- 수정: `adapters/storage/postgres/schema.py`와 `repository.py`에 table·repository 조립을 추가한다.
- 생성: `migrations/versions/` 아래 실행 시 head를 잇는 `reply_suggestions` migration을 작성한다.
- 수정: `tests/fixtures/postgres-schema.sql`을 disposable DB에서 재생성한다.
- 생성: `tests/integration/reply_suggestions/test_repository_postgres.py`, `tests/adapters/storage/test_reply_suggestions_memory.py`, `tests/support/reply_suggestions.py`를 작성한다.
- 수정: `tests/architecture/test_test_layers.py`에 새 integration 디렉터리를 등록한다.

**Interfaces**

`ReplySuggestionClaim`은 `set_id`, `attempt`, `claim_token`, `response_digest`, `input_digest`, `lease_expires_at`을 가진 불변 dataclass다. `ReplySuggestionRecord`는 설계 §7의 저장 필드를 가진다. `ReplySuggestionContext`는 run identity·status·current_turn_no·admission_closed·기준 응답 digest·pinned content ref와 다음 사용자 generation 접수 여부만 담는 가벼운 읽기 결과다. prompt와 input_digest는 GET과 READY replay에 필요하지 않으므로 context 입력에서 분리한다. 다음 반환 타입도 repository module에 함께 정의한다.

```python
from typing import Protocol

class ReplySuggestionRepository(Protocol):
    def context(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> ReplySuggestionContext: ...
    def read(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> ReplySuggestionRecord | None: ...
    def claim(self, *, context: ReplySuggestionContext, pins: ReplySuggestionPins, input_digest: str, lease_seconds: float) -> ReplySuggestionClaim | ReplySuggestionRecord: ...
    def finish(self, *, claim: ReplySuggestionClaim, replies: tuple[str, str, str]) -> bool: ...
    def fail(self, *, claim: ReplySuggestionClaim, failure_code: str) -> bool: ...
```

context는 prompt를 구성하지 않고 소유권·입력 가능 여부·기준 응답·immutable content ref를 반환한다. 새 POST 실행만 bounded context reader로 prompt와 pins/input_digest를 구성한다. claim은 받은 context를 맹신하지 않고 transaction 안에서 current run·admission_closed·기준 응답 digest를 재확인한다. finish는 현재 run·generation 상태가 무효면 STALE로 바꾸고 False를 반환한다.

- [ ] 두 DB connection이 같은 run을 동시에 claim할 때 실행 소유자는 하나이고, 나머지는 같은 세트를 읽는 PG 테스트를 작성한다.
- [ ] claim A 만료→claim B(attempt 2)→A.finish 실패→B.finish 성공을 DB 시각으로 검증한다. sleep 10초 대신 테스트가 lease 시간을 과거로 이동시키도록 한다.
- [ ] 현재 turn은 아직 N이지만 일반 message job이 접수된 상태에서 claim·finish·ready read를 각각 거부하는 테스트를 작성한다.
- [ ] user mismatch와 존재하지 않는 run이 같은 not-found 결과를 내는지, run 종료·다른 response digest가 stale인지 검증한다.
- [ ] migration에 UNIQUE/FK/check를 넣고 schema·repository를 구현한다. 명시적인 짧은 transaction만 사용하고 network 호출을 넣지 않는다.
- [ ] 정상 실패는 같은 결과를 replay하고 crash lease 만료만 한 차례 재claim하는 동작을 구현한다. READY row를 regeneration으로 덮어쓰지 않는다.
- [ ] 동일 행동의 in-memory double을 구현하되 PG correctness를 해당 double 테스트로 대체하지 않는다. 테스트 지원 fixture는 두 repository connection과 DB clock 조작 helper를 제공한다.
- [ ] 기존 DB 역할에 새 runtime table 접근 권한이 적용되는지 확인하고, 허용 app role·거부 content role 등의 실제 권한 테스트를 추가한다.

```bash
uv run pytest tests/adapters/storage/test_reply_suggestions_memory.py -q
scripts/gate_postgres.sh
```

**완료 조건:** 동시 접수·lease fencing·무효화·권한·migration 검증을 실제 격리 PostgreSQL에서 통과한다.

- [ ] ACTIVE이지만 lifecycle command가 존재하거나 turn budget이 닫힌 run에서 claim/read/finish가 모두 stale인지 검증한다. `run_execution.load_execution`과 같은 admission_closed 의미를 따른다.
- [ ] `context`와 prompt 준비를 분리한다. GET·READY replay는 renderer/client factory를 호출하지 않는다. 새 실행의 bounded context 조회는 최대 세 개 current/recent 쌍과 carryover 두 쌍만 반환한다. 읽은 response digest와 claim 시점 digest가 다르면 stale이다.
- [ ] 같은 턴에서 assessment가 뒤늦게 반영되어도 기존 세트를 재생성하지 않는다. crash 재claim은 기존 input_digest·pins와 새 입력이 일치할 때만 허용하고, 다르면 EXECUTION_LOST로 마감한다. attempt는 호출 시도 단위이며 exactly-once 과금은 보장하지 않는다.
- [ ] 저장 enum과 public view enum을 분리하고, 행 없는 과거 턴은 stale, 미래/미확정 턴은 TURN_NOT_READY로 분류한다. 동기 DB 메서드는 bounded thread 실행과 SQL lock/statement timeout을 사용하며 async event loop에서 직접 호출하지 않는다.

## Task 4: 제한된 실행 coordinator와 내부 API를 구현한다

**Files — chat-svc**

- 생성: `application/reply_suggestions.py`에 use case와 DTO를 둔다.
- 생성: `application/reply_suggestion_execution.py`에 task 소유·capacity·shutdown을 둔다.
- 생성: `adapters/http/reply_suggestions.py`에 thin router·body·response schema를 둔다.
- 수정: `adapters/http/app.py`, `adapters/http/http_errors.py`, `config.py`에 lifespan·auth·설정을 연결한다.
- 수정: `adapters/llm/provider_budget.py`와 native adapter의 budget 연결에 추천용 원자적 nonblocking admission을 추가한다. 기존 `application/safety.py`는 후보 검사에 사용한다.
- 생성: `tests/application/test_reply_suggestions.py`, `tests/adapters/http/test_reply_suggestions_api.py`, `tests/integration/reply_suggestions/test_execution.py`를 작성한다.

**Interfaces**

`ReplySuggestionResponse`는 설계 §6의 필드를 가지는 dataclass이고 `status`는 `ready`, `generating`, `not_requested`, `disabled`, `unavailable`, `stale` 중 하나다. coordinator와 service는 다음 API를 제공한다.

```python
class ReplySuggestionService:
    async def request(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> ReplySuggestionResponse: ...
    async def get(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> ReplySuggestionResponse: ...
    def prefetch(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> bool: ...
    async def aclose(self) -> None: ...
```

prefetch는 메모리 슬롯을 원자적으로 예약한 후 managed task를 시작하고 즉시 bool을 반환한다. DB claim은 그 managed task 안에서 수행한다. request도 같은 실행 경로를 사용하며, DB에 기존 claim이 있으면 새 provider를 시작하지 않는다. lifespan이 소유한 task registry에 등록하지 않은 fire-and-forget은 금지한다.

- [ ] fake provider를 barrier로 멈춰 놓고 두 request·prefetch가 겹쳐도 provider 호출 1회, request cancellation 후에도 결과 저장, 1.2초 초과 시 202, GET 호출 0회 생성인 테스트를 먼저 작성한다.
- [ ] coordinator 단독 테스트는 provider capacity를 충분히 설정한 뒤 실행 4개를 채워 다섯 번째 prefetch=False와 POST 503, 관찰자 8개 초과 거부, slot 반환 후 재접수 가능을 검증한다. 테스트는 provider sleep 대신 제어 가능한 clock·event를 쓴다.
- [ ] 실행 슬롯이 모두 차도 기존 READY는 즉시 반환하고 다른 replica의 GENERATING은 관찰자 한도 안에서 조회할 수 있는지 검증한다. 새 실행 capacity를 조회·replay의 admission 조건으로 사용하지 않는다.
- [ ] 모든 정상 경로에서 owner 확인→가벼운 eligibility→기존 상태→local capacity→bounded prompt→claim→nonblocking provider permit→provider→검증→fenced finish 순서를 구현한다.
- [ ] 각 후보의 입력·출력 safety 결과 중 BLOCK이면 INVALID_OUTPUT로 마감한다. 실패 때 문자 일부나 모델 raw error를 public 결과로 반환하지 않는다.
- [ ] 결과 채택 3초 제한과 HTTP 응답 제한을 SDK cleanup 대기와 분리한다. cancel 시에도 close_async_stream이 끝날 때까지 기다릴 수 있으므로 wait_for만으로 hard deadline이라고 주장하지 않는다. registry가 cleanup task를 계속 소유하고, 정리 확인 전 permit을 재사용하지 않는다. shutdown의 3초 drain 이후 미정리 task가 있으면 unhealthy와 종료 유예 초과 시 프로세스 재시작 정책을 적용한다. 멈춘 aclose fake로 결과 응답·늦은 결과 폐기·permit 미반환을 검증한다.
- [ ] 두 header 인증, strict nonnegative basedOnTurnNo body, no-store, 404 소유권 숨김, disabled old profile, stale ready replay, unavailable 안정 어휘를 HTTP 테스트로 고정한다.
- [ ] `RQC_REPLY_SUGGESTIONS_ENABLED=false`를 기본으로 한다. flag off 시 READY 결과도 표시하지 않고 disabled를 반환하되 소유권 확인을 먼저 한다.
- [ ] metrics는 raw text 없는 상태·latency·usage만 기록한다. async provider trace가 본 대화 operation에 섞이지 않도록 `generate-reply-suggestions`를 사용한다.

```bash
uv run pytest tests/application/test_reply_suggestions.py tests/adapters/http/test_reply_suggestions_api.py tests/integration/reply_suggestions/test_execution.py -q
```

**완료 조건:** provider 장애·과부하·observer disconnect가 다른 대화 실행과 API event loop를 막지 않는다.

- [ ] 공유 ProviderBudget의 잠금 안에서 일반 요청 waiter 없음, 현재 in-flight가 max_concurrency - reserve 미만, RPM/TPM 여유를 원자적으로 확인한 뒤 추천 permit을 발급한다. snapshot 후 acquire 방식과 별도 permit을 중복 획득하는 방식은 금지한다. 기본 reserve는 1이다.
- [ ] 추천 provider admission 거절은 큐잉하지 않는다. claim 이후 거절되면 UNAVAILABLE/PROVIDER_UNAVAILABLE로 기록하고 POST는 SUGGESTIONS_CAPACITY_EXCEEDED 503을 반환한다. 대화 요청이 대기 중일 때 추천이 먼저 입장하지 않는 실제 budget 테스트를 추가한다. 동시성 reserve는 RPM/TPM 고갈까지 방지하지 않으므로 대화 지연 목표와 quota 소진도 부하 검증한다.
- [ ] 후보에서 pinned rule의 내부 reason code를 검사하고 safety BLOCK과 함께 INVALID_OUTPUT으로 처리한다. validator 하나의 성공을 전체 정책 통과로 간주하지 않는다.
- [ ] 기존 `tests/support/http_app.py`의 collaborator 교체와 LIFESPAN_CLOSABLES에 추천 서비스/실행기를 등록하여 테스트 간 task 누수를 방지한다.

## Task 5: 확정 캐릭터 응답 직후 prefetch를 연결한다

**Files — chat-svc**

- 수정: `application/inline_generation.py`의 `open_opening` READY 경로와 `_commit_opening` 및 일반 dialogue commit 성공 경로에 callback을 연결한다.
- 수정: `adapters/http/app.py`의 service 조립에서 callback을 주입한다.
- 생성: `tests/integration/reply_suggestions/test_opening_prefetch.py`를 작성한다.
- 기존 회귀: `tests/integration/inline_generation/test_session_opening_generation.py`, `tests/integration/inline_generation/test_opening_terminal_attempt_postgres.py`를 실행한다.

**Interfaces**

```python
from collections.abc import Callable

CharacterReplyCommittedHook = Callable[[str, int], None]
# run_id와 확정 turnNo를 받고 저장된 owner·응답을 읽어 service.prefetch에 연결한다.
# HTTP에서 전달받은 임의 owner나 draft 문자열을 callback 인자로 쓰지 않는다.
```

- [ ] 저작 opening, generated opening, fallback opening, READY_REPLAY, READY_SPEAK, targetAttempt replay별로 추천이 같은 확정 텍스트를 쓰는 테스트를 작성한다.
- [ ] draft를 여러 번 emit해도 prefetch하지 않고, commit 실패·opening FAILED에도 실행하지 않는 테스트를 추가한다.
- [ ] callback을 commit 이후·output_ready 반환 이전에 호출한다. callback은 managed prefetch 예약만 하며 provider/DB 완료를 기다리지 않는다.
- [ ] callback 예외는 별도 metric으로 기록하고 이미 확정된 캐릭터 응답의 성공을 보존한다. 동기 callback 안에서 새 DB 조회를 하지 않도록 task 내부로 옮긴다.
- [ ] provider barrier를 닫아 둔 채 opening output_ready가 먼저 도착하는지 검증한다. 사용자 첫 발화 접수도 추천 완료를 기다리지 않아야 한다.

```bash
uv run pytest tests/integration/reply_suggestions/test_opening_prefetch.py tests/integration/inline_generation/test_session_opening_generation.py -q
```

**완료 조건:** 모든 opening 갈래와 일반 응답·FREE_CHAT에서 같은 추천 정책이 작동하고 기존 SSE terminal·voice dispatch 순서를 바꾸지 않는다.

- [ ] 일반 응답 1→2 연속 생성, FREE_CHAT 응답, 마지막 RESOLVING 턴 미생성, commit 직후 사용자 접수 경합을 검증한다. callback은 확정 turnNo를 전달하며 실행 시 current turn으로 바꾸지 않는다.

## Task 6: api-svc의 public 추천 API를 추가한다

**Files — api-svc**

- 생성: `app/api/routes/conversation_suggestions.py`, `app/api/schemas/reply_suggestions.py`, `app/services/conversation/reply_suggestions.py`를 작성한다.
- 수정: `app/api/router.py`, `app/config.py`에 router와 `CHAT_REPLY_SUGGESTIONS_ENABLED=false`를 추가한다.
- 기존 사용: `app/services/character/chat_svc_http.py`, `app/services/chat_stream/ledger.py`, `app/models/chatting/chat_stream_turn.py`를 활용한다.
- 생성: `tests/test_conversation_suggestions_api.py`, `tests/test_conversation_suggestions_service.py`를 작성한다.
- 문서: `docs/api-spec.html`에 public 계약을 반영한다. LLMWiki raw·index·log는 저장소 정책에 맞게 새 결정 근거를 캡처한다.

**Interfaces**

```python
async def resolve_owned_response(
    *, member_id: int, character_ref: str, turn_id: str,
) -> tuple[str, int]:
    # 소유권과 확정 terminal을 읽기 전용으로 검증하고 (run_id, based_on_turn_no)를 반환한다.
    ...
```

public turn 원장에는 turnNo 컬럼이 없으므로 clientMessageId 기반 기존 유한 generation 조회의 READY terminal에서 실제 basedOnTurnNo를 읽는다. 현재 run의 턴 번호를 대신 쓰지 않는다. member 인증은 기존 실제 stream 인증 의존성을 사용하되 새로운 DEBUG 우회를 만들지 않는다. 이력·원장 처리를 기다릴 필요 없이 immutable turn operation과 run binding을 확인한다. 반환한 run을 내부 API에 보낼 때 trusted header를 재구성한다.

- [ ] 타인 turn·다른 character·unbound turn·없는 turn을 테스트한다. 각각 404 또는 설계의 409이고 LLM upstream 호출이 없어야 한다.
- [ ] 조회 앞뒤의 room·call·run binding·user message 행 수가 같음을 검증한다. `resolve_stream_context`, `ensure_run`, `_get_or_create_room`을 호출하는 방식은 사용하지 않는다.
- [ ] POST/GET을 내부 경로로 전달하고 public 응답에 turnId를 붙인다. body에서 runId·userId·prompt·model을 받지 않는다.
- [ ] 공유 HTTP client를 사용하고 `asyncio.timeout(2.0)`으로 전체 upstream 시간을 제한한다. httpx의 read timeout만으로 총 deadline을 대신하지 않는다.
- [ ] 200/202/409/422/503과 reasonCode를 보존하고, `ChatSvcRest`가 None을 반환한 transport 실패는 명시적인 503으로 변환한다. raw provider response는 전달하지 않는다.
- [ ] 기존 opening route·SSE frame·x-chat-turn-id 계약이 그대로인지 회귀 테스트를 실행한다.

```bash
uv run pytest tests/test_conversation_suggestions_api.py tests/test_conversation_suggestions_service.py tests/test_opening_stream.py -q
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```

**완료 조건:** public API는 기존 opening 또는 message turn을 통해서만 접근하고, 추천 실패가 chat send나 opening 재생성으로 연결되지 않는다. api-svc DB migration은 추가하지 않는다.

- [ ] flag off는 소유권 확인 후 disabled 200으로 통일한다. 구 배포에 route가 없는 경우의 404는 클라이언트 호환 처리만 둔다.
- [ ] generation_result의 전체 호출과 추천 요청을 하나의 2초 budget으로 제한한다. terminal 검증 예외를 409/503으로 명시 변환한다. user fingerprint·run/clientMessageId를 비교하고, local job/attempt가 설정돼 있으면 해당 binding도 확인한다.

## Task 7: WEB과 iOS에 추천 결과를 연결한다

**Files — frontend**

- WEB 생성: `WEB/src/api/replySuggestionsApi.ts`, `WEB/src/domain/replySuggestionState.ts`, `WEB/src/domain/replySuggestionState.test.js`를 작성한다.
- WEB 수정: `WEB/src/api/conversationTurnStream.ts`, `WEB/src/pages/chat/ChatRoomPage.tsx`, `WEB/src/pages/call/VideoCallPage.tsx`, `WEB/src/call/useCallTurn.ts`에서 opening과 일반 응답의 turnId를 전달하고 결과를 연결한다.
- iOS 생성: `IOS/dokilabs/Services/ReplySuggestionsAPI.swift`, `IOS/dokilabsTests/ReplySuggestionsTests.swift`를 작성한다.
- iOS 수정: `IOS/dokilabs/Services/ConversationTurnStream.swift`, `IOS/dokilabs/Views/ChatViews.swift`, `IOS/dokilabs/Views/VideoCallView.swift`에서 같은 contract를 연결한다.
- UI 구현 시작 시 저장소 AGENTS와 ui-craft, iOS 관련 지침을 읽는다. 이 단계는 별도 화면 재설계가 아니라 기존 입력 영역에 추천 기능을 통합하는 작업이다.

**Interfaces**

```typescript
type ReplySuggestionState =
  | { status: 'hidden' }
  | { status: 'loading'; turnId: string; generation: number }
  | { status: 'ready'; turnId: string; generation: number;
      items: ReadonlyArray<{ id: string; text: string }> };
```

Swift도 같은 상태와 cancellation identity를 유지한다. stream의 run/turn 상태를 추천 때문에 재설계하지 않는다.

- [ ] 모든 확정 character output_ready에서 POST하고 draft에서는 호출하지 않는 transport/state 테스트를 작성한다.
- [ ] 202를 받으면 첫 250ms, 이후 500ms로 GET하고 전체 3초에 종료한다. network 실패에 POST를 새 identity로 반복하지 않는다.
- [ ] 사용자가 전송을 누르는 순간 generation을 무효화하고 추천을 숨긴다. 답변 수신·실제 message commit까지 기다렸다가 숨기지 않는다.
- [ ] 다른 turnId·화면 generation의 지연 응답, 화면 이탈, 챕터 전환, 종료, disabled/unavailable을 모두 hidden으로 처리한다.
- [ ] 추천 선택은 입력창 채우기만 수행하고, 기존 전송 함수를 쓰기 전까지 score·message API를 호출하지 않는다. 직접 작성한 입력을 늦은 추천 응답으로 덮어쓰지 않는다.
- [ ] 3개 답변을 표시하되 로딩 때문에 입력창을 disable하지 않는다. disabled 200, 구 배포의 route 404, 503 추천 실패는 추천 영역만 숨기고 401은 기존 인증 흐름으로 보낸다.
- [ ] 기존 SSE 종료 후 affinity chip 등 후속 처리와 추천 조회가 서로 취소시키지 않는지 검증한다.

```bash
cd /Users/johnhuh619/projects/frontend/WEB
npm test
npm run build
```

iOS는 기존 Xcode scheme을 discovery한 뒤 `ReplySuggestionsTests`와 `ConversationStreamAPITests`를 실행하고 Simulator에서 opening→표시→선택→전송→숨김을 확인한다. 사용하지 않는 scheme 이름을 계획에서 발명하지 않는다.

**완료 조건:** 두 클라이언트가 동일한 3초·stale·선택 계약을 지키며, 추천이 없어도 기존 대화를 진행할 수 있다.

- [ ] WEB 기존 turnId 반환을 화면까지 전달하고 iOS stream 결과에도 commit turnId를 반환한다. 통화 draft/no-draft commit 양쪽에 연결한다. 결과 표시와 음성 재생 완료를 결합하지 않는다.
- [ ] POST 202 또는 응답 유실/timeout/503이면 남은 최초 3초 안에서 GET으로만 확인한다. GET not_requested와 unavailable은 종료하고, GET generating일 때만 다음 poll을 한다. 요청 하나가 남은 시간을 초과하지 않도록 남은 budget을 AbortController/Swift task deadline에 적용한다. 401은 기존 인증 흐름으로 보낸다.

## Task 8: Gemini의 실제 품질과 지연을 평가한다

**Files — backoffice/eval-svc**

- 생성: `src/relationship_quest_eval/reply_suggestions.py`, `tests/test_reply_suggestions.py`에 serialized 추천 세트의 검증·보고서를 둔다.
- 수정: `src/relationship_quest_eval/cli.py`에 `reply-suggestions-validate`, `reply-suggestions-report`를 추가한다. 기존 TURN schema를 추천 때문에 변경하지 않는다.
- 기존 연결: `runtime_job.py`, `runtime_client.py`, `evaluation_contract.py`의 격리 runtime 실행 경계를 사용한다. 현재 계약이 지원하지 않는 임의 prompt 주입이 가능하다고 가정하지 않는다.
- 생성: `resources/evaluation/reply-suggestions-rubric-v1.json`에 자연스러움·다양성·근거·관계 단계 기준을 고정한다.
- 수정: `README.md`에 새 offline 명령·실측 경계·평가 한계를 기록한다.

**Interfaces**

평가 artifact는 schemaVersion, source commit, content/profile revision, model/config revision, locale, basedOnTurnNo, current user/character text, suggestionSetId, 세 replies, input digest, latency 구간, usage, failure code를 담는다. 사람 판정과 assessor 결과는 별도 provenance가 있는 records로 연결한다. 샘플 없는 실패 세트도 분모에서 빼지 않는다.

```json
{
  "schemaVersion": "reply-suggestion-evaluation-v1",
  "sampleId": "chapter-01-repeat-01",
  "model": "gemini-3.5-flash-lite",
  "mode": "cold",
  "latencyMs": {"provider": 900, "apiReady": 1100, "visibleAfterResponse": 400},
  "result": {"status": "unavailable", "replies": [], "failureCode": "INVALID_OUTPUT"}
}
```

이 예시의 수치는 schema 설명용이며 실측 결과가 아니다. 실제 serializer에는 위에서 명시한 provenance 필드를 필수로 정의한다.

- [ ] 잘못된 세트 길이, 누락된 provenance, 실패 표본 누락, 다른 모델 결과 혼합을 거부하는 offline 테스트를 작성한다.
- [ ] 평가 rubric은 각 후보의 한국어 자연스러움·현재 발화 응답성·사용자 사실 날조·관계 단계 위반·세트 다양성을 독립 기록한다. 사람 리뷰 없이 judge 점수만으로 자연스러움 통과라고 쓰지 않는다.
- [ ] 활성 15챕터 × 20세트(오프닝과 일반 턴을 함께 포함)와 FREE_CHAT·예외 응답 표본을 격리 run에서 수집한다. prefetch-off cold와 prefetch-on visible 지연은 구분하고 실제 배포와 같은 리전·동시성에서 측정한다.
- [ ] 득점 검증은 후보마다 동일한 시작 상태의 독립 평가 실행으로 수행한다. 앞 후보를 같은 run에 차례로 보내 점수·신규성 감쇠가 달라지는 비교를 하지 않는다. 첫 후보만 평가하는 편향도 피한다.
- [ ] 현재 runtime adapter가 독립 상태 평가를 지원하지 않으면 eval-svc의 serialized runtime 계약에 지원을 추가한 후 득점 검증을 실행한다. 생산 chat-svc 원장에 직접 후보를 끼워 넣지 않는다.
- [ ] 구조 통과율≥99%, 사람의 usable-set 비율≥95%, 게이트 챕터 후보별 positive-gain 비율≥90%, cold API-ready p95≤1.5초를 보고한다. 표본 수·오류·token·prefetch-hit·동시성을 함께 기록한다.
- [ ] 실패 원인을 prompt 크기, provider 지연, thinking token, schema truncation, API·DB 구간으로 나눈다. 먼저 한 항목만 조정하고 새 config/frame revision으로 재측정한다.

```bash
cd /Users/johnhuh619/projects/backoffice/eval-svc
./scripts/gate_evaluation.sh
```

실제 평가 실행은 유지되는 eval runtime 계약으로 수행하며, remote write는 기존 `--execute` 정책을 따른다. 평가 코드를 chat-svc로 옮기지 않는다.

**완료 조건:** 품질과 속도를 함께 확인한 보고서가 있고, 미달 항목을 평균값이나 cache hit로 가리지 않는다.

## Task 9: 통합 검증과 콘텐츠 발행·배포 절차를 준비한다

**Files**

- chat-svc의 `docs/deployment/chat-svc-internal-api.md`, `docs/deployment/chat-svc-schema.md`, `docs/deployment/chat-svc-docker.md`, `docs/agents/current-state.md`, `docs/superpowers/specs/README.md`를 실제 구현 상태에 맞춰 갱신한다.
- api-svc의 API 문서·LLMWiki와 frontend의 API 사용 문서를 갱신한다.
- Backoffice의 authoring validator·compiler 경로가 새 optional role을 받아들이는지 확인한다. 독립 content compiler가 있다면 같은 optional-role 및 old-payload 호환 fixture를 해당 경계에도 적용한다.

- [ ] chat-svc 전체 serving·PG gate, api-svc 전체 테스트·문서 gate, WEB build/test, iOS 관련 테스트, eval gate를 통과시킨다.
- [ ] PG schema snapshot과 served-wire diff를 검토한다. 기존 versioned asset이 수정되지 않았고 새 run에만 role이 pin되는지 확인한다.
- [ ] 두 서비스의 실제 HTTP 연결로 authored opening→prefetch→POST/GET→선택 전송→stale→일반 응답→새 추천을 검증한다. 응답 loss 후 GET, api-svc 재기동, chat replica 전환·종료도 포함한다.
- [ ] 추천 실행 4개를 채운 상황에서 opening과 일반 message의 지연·오류율을 baseline과 비교한다. 추천으로 인해 본 대화가 느려지면 출시 전에 capacity를 줄인다.
- [ ] migration→chat-svc flag off→api-svc flag off→새 content promotion→새 run smoke→chat flag on→public flag on→client 순서로 배포한다.
- [ ] kill switch로 신규 생성과 노출이 사라지지만 기존 대화·정산은 계속되는지 검증한다. rollback으로 테이블이나 run snapshot을 삭제하지 않는다.

```bash
# chat-svc
scripts/gate_all.sh
scripts/gate_postgres.sh

# api-svc
uv run pytest
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```

**완료 조건:** API만 배포한 상태와 사용자에게 노출된 상태를 구분하여 보고한다. backend·client·content가 함께 연결되고 실측 기준을 확인한 시점에 기능 완료로 판단한다.

## 후속 작업: DeepSeek 비교

Gemini 운영 결과가 확보된 뒤에 수행한다. 이번 릴리스의 구현 완료 조건에는 포함하지 않는다.

1. 비교 시점의 공식 DeepSeek 모델 ID·가격·JSON·비추론 옵션을 확인한다. 현재 문서의 `deepseek-flash`는 alias이며 반환 version도 기록한다.
2. `adapters/llm/deepseek.py`에 `AsyncStructuredAuthorClient`를 구현하고 factory에 실제 provider를 등록한다. sync client를 event loop에서 직접 부르지 않는다.
3. 동일 prompt 정책과 response schema를 참조하는 새 DeepSeek model config와 profile revision을 발행한다. 기존 Gemini run의 pin은 바꾸지 않는다.
4. Task 8의 동일 기준 응답·독립 상태·300세트 기준으로 전체 결과 수신 지연과 usable-set 비율을 비교한다. JSON 기능 차이를 일반 dialogue 경로 변경으로 해결하지 않는다.
5. 품질 목표를 유지하면서 p95가 개선될 때 신규 run의 기본 profile 변경을 검토한다. 토큰 가격만으로 전환하지 않는다.

## 계획 검토 결과

설계 §1~5는 Task 1·2·7, §6은 Task 4·6·7, §7은 Task 3·4, §8은 Task 7, §9는 Task 1·8·9, §10은 Task 9와 후속 DeepSeek 작업에서 다룬다. task signature의 미구현 본문은 계획용이다. 일부 코드·테스트 초안은 존재하며 직접 검토 결과와 미해결 사항은 [직접 검토 보고서](2026-09-20-reply-suggestions-direct-review.md)에 기록했다.

실행 방식은 이 세션에서 Task 1→6을 순차 구현하고, 계약이 고정된 후 클라이언트 통합과 eval을 진행하는 방식을 권장한다. optional role·DB claim·매 응답 hook의 의존성이 강하므로 세 부분을 처음부터 독립 구현하면 인터페이스가 어긋나기 쉽다.

## 현재 산출물 상태

본 문서는 구현 기준과 검증 체크리스트다. 구현 진행 결과는 상단의 구현 검증 보고서에 기록한다. 로컬 구현·자동 테스트 통과를 운영 발행·배포 완료나 실제 품질/속도 기준 충족으로 해석하지 않는다.
