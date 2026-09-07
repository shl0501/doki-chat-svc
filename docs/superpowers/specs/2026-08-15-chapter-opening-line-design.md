# 챕터 시작 고정 오프닝 대사 설계

- 대체됨(2026-09-07 인덱스 감사): → `2026-08-29-generated-session-opening-design.md` → 현행 authored opening(`docs/deployment/chat-svc-internal-api.md`, 스펙 없음). 고정 문구는 fallback으로만 생존. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-15
- 상태: APPROVED — 2026-08-15 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-15-chapter-opening-line.md`
- 선행: `docs/deployment/chat-svc-internal-api.md` (202 + `GET /events` 계약),
  `docs/superpowers/specs/2026-08-15-public-generation-contract-align-design.md`
- 전제: `DialogueTurn`은 유저·캐릭터 쌍이다. 생성은 `POST /messages`의
  `userMessage`로만 시작한다. 세션 create는 지금 빈 `messages`를 준다.

## 1. 목표

챕터를 **처음 열 때** 캐릭터가 고정 한 줄을 먼저 말하게 한다. LLM·TTS·SSE·
assessor를 쓰지 않는다. 15턴 예산을 쓰지 않는다.

한 줄: 새 run의 `messages[0]`은
`{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }`다.

## 2. 범위

### 포함

- 챕터당 고정 오프닝. 이 릴리스는 세 챕터 모두 같은 문구
  `안녕하세요, 반가워요.`
- 새 세션 create 때 그 줄을 run에 pin하고 DTO `messages` 맨 앞에 실음.
- 재개/`GET /run`은 pin된 줄을 다시 보여 줌. 다시 쓰지 않음.
- 계약 문서(md/html/플랫폼 요약)에 위 표면을 적음.
- 옛 run(필드 없음)은 소급 삽입하지 않음.

### 제외

- 캐릭터별·만남 맥락별 다른 오프닝.
- generation job, `GET /events`, TTS/media.
- 오프닝을 `dialogue_turns`에 넣는 것, 가짜 userMessage, 턴 예산 차감.
- 카탈로그에 오프닝을 올리는 것. 선택 화면은 계속 `chapters[].goal`.
- 이미 발행된 chapter_definition revision을 제자리 수정하는 것.
- POC `sendMessageStream` 개편, README 옛 POST SSE 정리.

## 3. 공개 계약

새 run의 `messages`는 오프닝 한 줄로 시작한다.

```json
[
  { "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }
]
```

규칙:

- `turnNo: 0`은 예산 밖이다. create 직후 `turn.used`는 0이다.
- 유저 턴이 커밋되면 그 뒤에 `turnNo: 1` 유저/캐릭터 쌍이 붙는다.
- 재개는 같은 pin을 그대로 돌려준다. 두 번째 오프닝을 붙이지 않는다.
- `POST /messages` / `GET /events` / `/finalize`는 바꾸지 않는다.

## 4. 저작과 pin

저작 정본은 코드 모듈이다. `ChapterModule`에 `opening_line: str`을 두고 세 챕터
모두 `"안녕하세요, 반가워요."`다. `title`/`goal_summary`와 같은 표시 메타다.

콘텐츠 정의 `display.openingLine`은 **선택**이다. 있으면 모듈보다 우선한다.
이번 릴리스는 발행된 revision을 고치지 않으므로 서빙 경로도 모듈 값을 쓴다.
새 chapter revision을 낼 때 `openingLine`을 넣을 수 있다.

`SplitChapterRuntime.start` / 세션 create가 해석한 줄을
`SplitChapterSnapshot.opening_dialogue`에 복사한다. 이후 이 run은 그 문자열만
본다. publish로 모듈 문구가 바뀌어도 진행 중 run은 안 바뀐다.

## 5. 저장

`opening_dialogue`는 `dialogue_turns`가 아니다. 엔진 쌍 불변을 깨지 않는다.

영속: `chapter_runs.opening_dialogue` nullable TEXT. 없으면 오프닝 없음
(구 run). expand만 하고 기존 행은 NULL. in-memory adapter도 같은 필드.

serde는 이 컬럼을 스냅샷과 왕복한다. 값이 있으면 DTO가 앞에 붙이고, 없으면
지금처럼 빈 전사다.

assessment job, generation job, `current_turn_no`는 오프닝 때문에 올리지 않는다.

## 6. 테스트

| 케이스 | 기대 |
|---|---|
| 새 세션 | `messages[0] == {turnNo: 0, role: character, text: "안녕하세요, 반가워요."}`, `turn.used == 0` |
| 같은 세션 재개 | 같은 한 줄. 오프닝이 두 개가 아님 |
| 유저 턴 커밋 후 GET | 오프닝 다음에 `turnNo: 1` 쌍 |
| 스냅샷 | `opening_dialogue`는 있고 `dialogue_turns`는 비어 있음 (create 직후) |
| 구 스냅샷 (컬럼 NULL) | `messages`가 오프닝 없이 시작 |
| 모듈 세 챕터 | `opening_line`이 같은 문구 |

계약 테스트: internal md/html과 플랫폼 요약이 `turnNo: 0` 캐릭터 오프닝과
「카탈로그에 오프닝 없음」을 말한다.

## 7. 영향

- Alembic: `chapter_runs.opening_dialogue` nullable 추가. 다운타임 없이
  구 이미지와 공존 가능(구 이미지는 컬럼을 무시).
- 이미 열린 run은 오프닝이 없다. 새로 연 방만 있다.
- 마이그레이션 후 publish는 필수가 아니다(모듈 값만 씀).

## 8. 하지 않는 것 (나중에 여는 조건)

- 챕터·캐릭터별 다른 인사: `display.openingLine`이 있는 새 revision.
- 오프닝 TTS: 별 스펙. userMessage 없는 생성이 필요해진다.
- 구 run 백필: 제품이 진행 중 방에도 인사를 넣기로 할 때.
