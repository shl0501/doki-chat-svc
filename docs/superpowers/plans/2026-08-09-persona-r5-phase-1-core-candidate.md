# Persona r5 Phase 1 — Core Candidate Implementation Plan

- 작성일: 2026-08-09
- 상태: 현재 구현 범위
- 상위 로드맵: `docs/superpowers/plans/2026-08-09-persona-r5-prior-successful-transcript-carryover.md`

**Goal:** 기존 r1~r4 경로를 바꾸지 않고 한서윤 r5 고정 persona와 챕터 관계 프로필을 도입하고,
성공한 이전 챕터의 원문 대화를 받을 수 있는 세 prompt의 local candidate를 완성한다.

**Completion boundary:** 이 단계는 prompt candidate와 순수 domain 계약까지만 소유한다. 카드 해금,
quest session 저장, POC/web, live evaluation, Langfuse, Golden 신규 버전, 실제 provider 호출은 하지
않는다.

## 1. 포함 범위

1. legacy r4 source/renderer/prompt wire baseline 고정
2. `PersonaSpecV5`와 nested exact-field/reference validation
3. `han-seoyun-musical-r5.json` 저작
4. Ch1 STRANGER, Ch2 ACQUAINTANCE, Ch3 FLIRTING 관계 프로필 3종
5. `ChapterDialogueArchive` 순수 모델과 PASS snapshot 변환
6. Ch2·Ch3 `entry_stage` 명시 및 불일치 fail-fast
7. r5 fixed persona/current relationship/prior transcript renderer
8. dialogue·assessor·final compiler에 동일한 resolved context 전달
9. `split_generation.py`의 local generation 입력 전달과 validator 연결
10. targeted test, 전체 Python suite, ruff

## 2. 제외 범위

- `ChapterProgressionStore`와 카드 해금 상태
- 사용자의 카드 선택 API와 chapter run 생성 orchestration
- POC API, `poc-web`, Ch3 화면 배선
- `split_chapter_live.py`, chapter별 live runner와 CLI
- Langfuse managed prompt·remote label
- Golden dataset/manifest 신규 버전
- 실제 모델 호출과 A/B
- 압축·retrieval·DB persistence

제외 범위 파일에는 새 변경을 만들지 않는다. 작업 시작 시 이미 존재한 dirty/untracked 변경은 사용자
소유로 보고 보존한다.

## 3. 구현 순서

### Task A: legacy baseline

- r4 persona digest와 stage별 renderer hash를 기록한다.
- Ch1·Ch2·Ch3 대표 dialogue/assessor/final wire 회귀 기준을 고정한다.
- 기존 suite/ruff baseline을 기록한다.

### Task B: r5 persona와 관계 프로필

- r5 dataclass/schema discriminator와 exact nested validation을 추가한다.
- duplicate/dangling/empty/unknown field를 fail-fast한다.
- 한서윤 r4 문장을 사실·심리·행동·표현·생활 소재로 분해해 r5로 저작한다.
- 관계 프로필은 current stage의 자세·공개/애정 상한·speech level·enabled loop ref만 소유한다.
- r4 loader/renderer output이 byte-identical인지 검증한다.

### Task C: 순수 transcript archive와 stage 불변식

- `COMPLETED && settlement.outcome == PASS`만 archive로 변환한다.
- normal committed pairs 뒤에 terminal user proposal/final character response를 붙인다.
- assessment, score, system, prefill, repair, HOLD/FAIL을 제외한다.
- Ch2·Ch3는 runtime initial state 생략을 허용하지 않고 contract entry stage와 일치시킨다.
- 이 단계에서는 archive 저장소·해금·다음 chapter create를 구현하지 않는다.

### Task D: r5 prompt/compiler

- Ch1은 prior block 없음, Ch2는 Ch1 archive, Ch3는 Ch1→Ch2 archive fixture를 받는다.
- 과거 role/text/order를 보존하고 그 뒤에 current relationship/scene을 다시 고정한다.
- enabled loop만 렌더하고 current utterance가 trigger인 규칙을 명시한다.
- assessor는 과거 transcript를 current evidence로 채점하지 못한다.
- final은 engine의 required act를 loop보다 우선한다.
- r5가 legacy `relationshipCanon`과 prior transcript를 동시에 렌더하지 않게 한다.

### Task E: local generation plumbing

- dialogue·assessor·final이 같은 persona/profile/archive revision과 digest를 사용한다.
- current speech level 누락 시 validator를 건너뛰지 않고 compile 전에 실패한다.
- live/evaluation runner와 remote observability는 변경하지 않는다.

## 4. Phase 1 acceptance

- r1~r4 asset/parser/renderer/prompt wire 회귀 green
- r5 schema/reference/profile 검증 green
- PASS terminal pair archive 변환 및 HOLD/FAIL 거부 green
- Ch2·Ch3 entry stage 불일치 fail-fast
- Ch1/Ch2/Ch3 prior transcript message-role snapshot green
- dialogue·assessor·final resolved context 일치
- inactive loop와 미래 stage profile 미노출
- response schema와 model config 불변
- `uv run pytest -q`
- `uv run ruff check .`

## 5. Handoff to Phase 2

Phase 1은 다음 산출물만 넘긴다.

- immutable r5 persona/profile revisions와 digests
- validated `ChapterDialogueArchive`
- prior archive를 받는 local compiler interface
- stage validation contract
- prompt wire tests

Phase 2는 이를 local-only Langfuse evaluation readiness에 연결한다. 관계 축 baseline 승계/초기화,
새 챕터 state의 `version=0` 재기준화, Ch3 PASS의 product quest-complete 표현은 평가와 분리해
Phase 4 product progression backend 계획에서 확정한다. Phase 2 정본은
`docs/superpowers/plans/2026-08-09-persona-r5-phase-2-langfuse-evaluation-readiness.md`다.
