# Writer Plain-Text Output Design

날짜: 2026-08-26
상태: 설계 승인됨 (구현 전)
선행 논의: 클라이언트 청크 스트리밍(TTFT 단축) 로드맵의 PR1

## 목적

dialogue writer의 구조화 JSON 출력(`character-dialogue-v1`)을 플레인 텍스트로
전환한다. 목표는 세 가지다.

1. TTFT에서 JSON 프리앰블 세금(~15토큰, 150-300ms) 제거.
2. 후속 PR(청크 draft 스트리밍)에서 JSON 증분 파서 없이 프로바이더 델타를
   그대로 소비할 수 있는 기반 마련.
3. dialogue 경로의 repair 루프 제거 — 검증 실패는 워커 재시도에 위임.

## 범위

- 전환 대상: `generate-character-dialogue` 한 경로.
- 유지 대상: assessor / final-dialogue / user-final-message는 구조화 출력과
  repair를 그대로 유지한다.
- 제외(후속 PR): pg_notify draft 채널, SSE draft_delta/draft_discard,
  폴링 튜닝, final-dialogue 스트리밍, 구 JSON 경로 삭제.

## 승인된 결정

| 결정 | 선택 | 근거 |
|---|---|---|
| 전환 방식 | 콘텐츠 리비전 동반 전환 | run이 콘텐츠 리비전을 핀하므로 진행 중 run은 구경로로 자연 호환 |
| 검증 실패 처리 | repair 제거, 예외 → 워커 재시도(최대 3회) 위임 | 레이어당 책임 하나, 컨텍스트 오염 없는 클린 재생성 |
| 경로 선택 | 번들의 `dialogue.responseSchemaVersion` 값으로 분기 | 출력 계약 식별자는 스키마 버전 하나라는 기존 관례 유지 |

### 검증의 의미 (합의 사항)

플레인 전환으로 1층(형식: JSON 파싱, 필드, schemaVersion) 검증은 검사 대상이
소멸한다. 2층(내용: 말투 `SPEECH_LEVEL_MISMATCH`, 종결 제안
`CHARACTER_FINAL_PROPOSAL_FORBIDDEN`, 500자 한도)은 **커밋 게이트**로 유지한다.
스트리밍 세계에서 검증은 "표시 전 차단"이 아니라 "durable 기록·TTS·assessor
입력 전 차단"이다. 화면에 이미 나간 draft는 후속 PR의 draft_discard가 지운다.
이 UX 결함(텍스트 되감김)의 발생률 = 현재 repair 발동률이며, 배포 게이트에서
측정한다(아래).

## 설계

### 1. 계약 (domain/chapter_output_contracts.py)

- `CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION = "character-dialogue-text-v1"` 추가.
  JSON 스키마 없음 — 계약의 실체는 "모델 원문 전체 = 대사 텍스트".
- `CharacterDialogueValidator.validate_text(dialogue: str, *, required_speech_level,
  forbid_final_proposal, future_signal_required) -> str` 추가. 내부는 기존
  `_common_dialogue_validation` + `_contains_character_final_proposal` 재사용.
- dict 기반 `validate`는 구버전 번들 수명 동안 유지.

### 2. 포트 (ports/author.py)

```python
@dataclass(frozen=True, slots=True)
class TextAuthorRequest:
    messages: tuple[ChatMessage, ...]
    model_config_version: str
    operation_name: str = "generate-character-dialogue"
    metadata: tuple[tuple[str, str], ...] = ()

@dataclass(frozen=True, slots=True)
class TextAuthorCompletion:
    text: str
    provider: str
    model: str
    usage: dict[str, Any] | None = None
    response_id: str | None = None
    streamed: bool = False
    time_to_first_token_ms: int | None = None
    provider_latency_ms: int | None = None

class TextStreamingAuthorClient(Protocol):
    def complete_text_stream(
        self, request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None,
    ) -> TextAuthorCompletion: ...
```

기존 `StructuredAuthorClient` / `StreamingStructuredAuthorClient`는 유지.

### 3. 어댑터 (adapters/llm/)

- `openai_compatible_chat`: `complete_text_stream` 구현. `response_format` 블록
  생략, 기존 `_consume_stream`에 델타 포워딩 추가(gemini 어댑터와 동일 패턴).
  refusal / finish_reason / 빈 출력 검사는 동일 유지, JSON 파싱만 제거.
- `gemini_openai_compatible`: 동일. `_consume_stream`은 이미 on_text_delta를
  받으므로 `response_format` 생략 경로만 추가.
- `stub`: 텍스트 큐 기반 `complete_text_stream` 추가(테스트·오프라인 리플레이).
- canary의 스트리밍 위임 래퍼(operations/canary.py)에 `complete_text_stream`
  위임 추가.

### 4. 컴파일러·파이프라인 (domain/prompting/split.py, application/chapter_generation.py)

- `compile_dialogue`: 번들의 `dialogue.responseSchemaVersion`이
  `character-dialogue-text-v1`이면 `response_schema=None`인 컴파일 결과 생성.
- `generate_dialogue`:
  - 텍스트 경로: `complete_text_stream` 호출. `_DialogueSentenceStream`에
    `feed_text(delta)` 추가 — `_partial_json_string_field` 우회, `_pending`에
    직접 누적. 문장 분리·프리픽스 가드(`_stream_prefix_is_safe` → 내부적으로
    `validate_text` 사용) 로직은 공유. 완료 후 `validate_text`가 커밋 게이트.
  - JSON 경로: 현행 유지 (진행 중 run 호환).
- repair 제거: dialogue 텍스트 경로는 단일 시도 + 검증 + 예외.
  `SplitOutputValidationError`는 그대로 워커까지 전파되어 기존 재시도
  (`RQC_WORKER_MAX_ATTEMPTS=3`, 지수 백오프)를 탄다.
  `GeneratedDialogue.repaired` / `attempt_*` 필드는 시그니처 호환을 위해
  유지하되 단일 attempt 값으로 채운다. `_complete_with_repair` 함수 자체는
  다른 세 경로가 사용하므로 존치.

### 5. 콘텐츠 (data/)

체인: quest → chapterRevision → chapter_definition(splitPromptBundleRevision)
→ bundle(frameRevision, dialogue.responseSchemaVersion) → frame.

- 새 프레임 리비전(예: `split-frame-r5-v8`): dialogue 출력 지시를 "JSON 없이
  캐릭터 발화 텍스트만 출력, 따옴표·설명·라벨·추가 필드 금지"로 교체.
  `outputContract`의 STRUCTURED_OUTPUT_CONTRACT 문구도 텍스트 계약으로.
- 활성 번들 범프(9개 확인: first-meeting-generic-r5-v7, first-date-musical-r5-v6,
  some-date-yajang-r5-v6, wang-first-meeting-night-store-r9,
  wang-first-date-photo-booth-r8, wang-some-date-pojang-r6,
  moon-first-meeting-cafe-r1, moon-first-date-musical-r1,
  moon-some-date-yajang-r1):
  `dialogue.responseSchemaVersion → character-dialogue-text-v1`,
  `frameRevision → 새 리비전`. 상위 캐스케이드(chapter_definition → quest →
  pointer)는 기존 bump CLI(content_cli) 절차를 따른다.
- 배포 순서(필수): 코드 먼저(양 경로 지원) → 콘텐츠 publish. 역순 금지.

### 6. 테스트

- 단위: `validate_text` 규칙(말투 2종, 종결 제안, 500자), 어댑터별 플레인
  요청 형식(`response_format` 부재 확인), 델타 포워딩, `feed_text` 문장 분리,
  텍스트 경로 검증 실패 시 예외 전파(repair 미발동).
- 통합: 신구 번들 각각으로 `generate_dialogue` 왕복. 구 JSON 경로 회귀
  없음이 최우선 확인 항목.
- Golden evaluation: "대사만, 여담·라벨 없음" 케이스 추가.

## 배포 게이트

1. Langfuse에서 최근 dialogue repair 발동률 측정. 5% 초과 시 프롬프트 보강을
   선행하고 재측정 후 진행.
2. 코드 배포 후 구경로 회귀 없음 확인 → 콘텐츠 publish.
3. publish 후 `responseSchemaVersion` 메타데이터로 신경로 비율·실패율 모니터링.

## 리스크

| 리스크 | 완화 |
|---|---|
| 스키마 강제 해제로 모델이 여담/라벨 출력 | 프레임 지시문 강화 + Golden 케이스 + 2층 검증(말투·길이)이 상당 부분 포착 |
| 검증 실패가 repair 없이 워커 재시도로 감 → 지연 증가 | 발생률 = repair율, 배포 게이트에서 실측. 재생성은 2-3문장이라 비용 낮음 |
| 신구 경로 병존 중 분기 누락 | 통합 테스트가 양 경로를 모두 커버, 스키마 버전이 단일 분기점 |
