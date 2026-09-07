# POC 실배선 — r5 라이브 플레이 + 성공 세션 carryover 설계

- 대체됨(2026-09-07 인덱스 감사): 부분 — carryover 메커니즘은 현행. 뒤집힌 것: 기본 선택형 → 자동 predecessor(`CLAUDE.md` §1-13, 스펙 없음), in-memory → DB 영속화(`docs/superpowers/plans/2026-08-12-chat-db-persistence.md`), 한서윤 r5 → 5인 팩(`2026-08-27-pdf-canonical-five-character-pack-design.md`). 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-09
- 상태: 설계 승인됨 (구현 전)
- 대상: `src/relationship_quest_chat/poc_api/`, `apps/poc-web/`
- 선행 결정: journey hosted experiment 평가 보류
  (`docs/evaluations/persona-r5-langfuse-readiness-20260809.md` §6.2)

## 1. 목표

세 챕터(FIRST_MEETING_CAFE / FIRST_DATE_MUSICAL / SOME_DATE_YAJANG)를 실제
provider(gemini-3.6-flash)로 라이브 플레이하고, deterministic 정산으로 PASS/HOLD/FAIL을
확인할 수 있게 POC를 완성한다. 현재 POC는 runtime·라우팅·정산은 실물이지만 대사가 스텁,
assessment가 합성, Ch3 미배선, persona/provider 부재다.

## 2. 확정 결정

1. **persona는 r5 고정** (`han-seoyun-musical-r5` + 챕터 relationship profile).
   사용자가 직접 플레이해 본 결과 r5가 더 나았고, modular 구조가 캐릭터 확장에 유리하다는
   판단. r4 arm 전환 기능은 만들지 않는다.
2. **R1·R2 품질 회귀(Ch3 화계, Ch2 '오빠' 호칭)는 이번 범위에서 수정하지 않는다.**
   POC 완성이 먼저고, profile 수정은 별도 사이클.
3. **carryover는 선택형이다.** 기본은 기억 없는 독립 플레이
   (`no-carryover-evaluation-v1`), 챕터 시작 시 성공 세션을 선택하면 그 계보의 archive를
   이어받아(`successful-chapter-transcript-v1`) r5 프롬프트의 prior placeholder(페르소나
   섹션의 지정 위치)에 주입한다.
4. **프롬프트는 로컬 컴파일.** managed prompt 검증기를 장착하지 않는다 — POC는 `.env`의
   provider key만으로 동작해야 하고, 로컬 컴파일과 managed의 byte-parity는 이미 테스트로
   고정돼 있다.
5. Langfuse 트레이싱, placeholder 분리(캐릭터 N명 확장), streaming, 영속화는 범위 밖.

## 3. 계보(lineage) 모델

코드가 강제하는 제약(`modular_frames.py resolve_character_context`):

- 기본 정책에서 prior archive는 required predecessor와 **순서까지 정확히 일치**
  (Ch2 ← Ch1 하나, Ch3 ← Ch1+Ch2 둘 — `transcript.py:102`).
- 모든 prior archive는 **하나의 `quest_session_id`를 공유**해야 한다. 서로 다른 세션의
  archive 혼합은 검증기가 거부한다.
- 마지막 archive의 `resulting_stage`가 챕터 `entry_stage`와 일치해야 한다.

따라서 선택 단위는 개별 archive가 아니라 **계보**다.

- run은 생성 시 `quest_session_id`를 갖는다. 기억 없이 시작하면 새 계보를 연다.
- PASS 완주 시 그 자리의 in-memory `SplitChapterSnapshot`에서
  `build_successful_chapter_archive(snapshot, quest_session_id)`로 archive를 만들어
  RunRecord에 보관한다. **직렬화된 artifact에서 archive를 재구성하는 경로는 금지**(기존
  설계 원칙 유지).
- carryover로 생성된 run은 선택된 세션의 `quest_session_id`와 prior archive 튜플을
  이어받고, 자신이 PASS하면 자기 archive를 그 뒤에 덧붙인다.

### 선택 규칙 (UI에 그대로 반영)

| 챕터 | 선택지 |
| --- | --- |
| Ch1 | 없음 — 항상 새 계보 |
| Ch2 | "기억 없이" 또는 Ch1 PASS 세션 하나 |
| Ch3 | "기억 없이" 또는 **체인이 완전한 Ch2 PASS 세션**(그 Ch2가 Ch1 기억을 이어받아 플레이돼 같은 계보에 Ch1+Ch2 archive 쌍이 있는 경우만). 기억 없이 플레이된 Ch2 PASS는 요건(archive 2개)을 못 채우므로 목록에서 제외하고 사유를 표시 |

서버는 in-memory이므로 재시작 시 세션·계보가 소멸한다. POC 한계로 명시하고 영속화는
Phase 4에서 다룬다.

## 4. 아키텍처

### 4.1 생성 계층 조립 (신규 `poc_api/generation.py`)

- 앱 기동 시 1회: `.env`에서 provider key 로드, `build_author_client`로 3 role 클라이언트
  (dialogue minimal / assessor low / final minimal, `langfuse_tracing=False`) 생성 — 이
  클라이언트들은 무상태이므로 모든 run이 공유한다.
- persona(`han-seoyun-musical-r5`)와 챕터별 relationship profile, 챕터별
  contract/`load_chapter_assets`는 기동 시 로드해 캐시한다.
- **`SplitModelPipeline`은 run별로 생성한다** — `r5_context`가 그 run의 prior archive
  튜플과 carryover 정책에 의존하기 때문. 생성 비용은 순수 로컬(네트워크 0)이라 싸다.
- 조립 정본은 평가 CLI의 candidate arm 구성(`cli.py` `R5SplitGenerationContext` 조립부)을
  따른다. 재구현하지 않고 같은 로더·같은 시임을 쓴다.

### 4.2 PocRunStore 실배선

- `create(character_id, chapter_id, meeting_context?, carryover_from_run_id?)`
  - Ch3 배선 추가(`some_date_contract()`).
  - 시작 상태는 챕터 정본 시작 상태를 단일 출처에서 로드한다(현행 하드코딩 제거). 구현 시
    template_assets/Golden 정본과 일치함을 테스트로 고정한다.
  - `carryover_from_run_id`가 오면: 해당 run이 PASS이고 계보가 이 챕터의 predecessor
    요구를 정확히 채우는지 검증 후 archive 튜플·`quest_session_id`를 이어받는다. 아니면
    400 계열 오류.
  - Ch1 `meeting_context`(소개팅/우연)는 r5 컴파일 경로가 지원하는지 구현 계획에서 확인해
    지원 시 배선, 미지원이면 v1에서 필드를 무시하고 고정 컨텍스트로 둔다(스텁 시절과 동일).
- `send_message` 일반 턴: `generate_dialogue` → `commit_dialogue` → `assess_turn` →
  `submit_assessment` 동기 순차. 합성 assessment·스텁 대사 코드는 제거한다.
- **Ch2 beat**: 사용자 턴이 `beat.trigger_response_no`에 도달하면 live 러너와 같은 경로로
  `resolve_beat` → beat variant 대사 생성 → `BeatDialogueGuard` 통과. 현재 POC에 이 분기가
  없으므로 신설한다.
- final proposal: `begin_final_proposal` → `settle` → 엔진이 pin한 act로
  `generate_final_dialogue` → `complete`. 하드코딩된 `_final_line`은 제거한다.
  15턴 무제안 HOLD 경로는 기존 로직 유지(최종 대사 없음).
- **실패 처리**: 1회 repair 후에도 invalid(`SplitOutputInvalidAfterRepair`)면
  - dialogue 단계: 턴 미커밋 상태이므로 502 + 오류 코드 반환, 클라이언트 재시도 안전.
  - assessor 단계: 대사는 이미 커밋돼 사용자에게 보인 뒤다. 대사는 유지하고 오류를
    반환하되, 그 턴의 assessment가 pending으로 남아 다음 `send_message` 진입 시(및 final
    barrier 전) 먼저 재시도한다. 대사 재생성은 하지 않는다.

  > **정정 (2026-08-10 최종 리뷰 정정)**: 이 절은 원래 `SplitOutputInvalidAfterRepair`만
  > 이름을 댔다 — provider 전송 오류(`AuthorClientError` 계열: 429/timeout/connection/5xx,
  > `ports/author.py`·`adapters/llm/gemini_openai_compatible.py`)는 고려하지 않은
  > 명세 결함이었다. 최종 전체 브랜치 리뷰(C1)에서 이 결함이 실제로 재현됐다 — 세 생성
  > 호출부가 `SplitOutputInvalidAfterRepair`만 잡아, 전송 오류가 raw 예외로 전파되며 위
  > 보상 경로(dialogue 미커밋/assessment pending/final pending) 중 어느 것도 실행되지
  > 않아 run이 복구 불가능하게 망가졌다. 실패 처리는 repair 실패
  > (`SplitOutputInvalidAfterRepair`)와 provider 전송 오류(`AuthorClientError` 계열)를
  > 동일한 보상 경로로 처리한다.

### 4.3 API 계약

- `POST /runs` body에 `carryoverFromRunId?: string` 추가.
- 시작 화면용 조회를 신규 endpoint로 추가: `GET /carryover-options?chapterId=...` —
  선택 가능 세션 목록(eligible PASS 세션의 runId, 계보 id, 결과 stage, 완주 정보)과
  부적격 세션(사유 포함, Ch3의 체인 불완전 등)을 함께 반환한다.
- 기존 run DTO 계약은 유지한다. `debug`에 계보 정보(`questSessionId`, carryover 여부,
  prior chapter ids/digest)를 추가한다.
- 오류 응답: 생성 실패(502, 재시도 가능 표시), carryover 부적격(400 계열).

### 4.4 Front (`apps/poc-web`)

- 챕터 시작 화면에 성공 세션 선택 UI를 추가한다. 기본값 "기억 없이". Ch3에서 부적격
  세션은 사유와 함께 비활성 표시.
- provider 지연(턴당 수 초)에 대한 로딩 표시, 502 시 재시도 안내가 없으면 최소한으로
  추가한다. 그 외 front 재설계는 하지 않는다.

## 5. 테스트 전략

- stub `StructuredAuthorClient` 주입으로 전 경로 오프라인 검증:
  - 3챕터 create/일반 턴/최종 정산(PASS·HOLD·FAIL·15턴 무제안 HOLD)
  - Ch2 beat 분기(`WITH_SELECTION`/`DEFAULT_PICK`)
  - carryover: Ch1 PASS → Ch2 이어받기 → Ch3 체인, 부적격 선택 거부(기억 없는 Ch2로 Ch3
    시도, 비-PASS run 선택, 챕터 불일치), no-carryover 기본 경로 불변
  - 실패 처리: dialogue 실패 시 상태 불변, assessor 실패 시 pending 재시도
- 기존 provider·네트워크 0 sentinel 테스트가 계속 통과해야 한다(테스트는 `.env`를 읽지
  않는다).
- 실제 provider 플레이 검증은 구현 완료 후 사용자가 직접 한다(일반 턴 ≈ 2콜, final 턴
  3콜, repair 시 +1).

## 6. 참고 코드 지점

- `application/split_generation.py` — `SplitModelPipeline`, `R5SplitGenerationContext`,
  `SplitOutputInvalidAfterRepair`
- `domain/chapter/transcript.py` — `build_successful_chapter_archive`,
  `required_predecessor_chapter_ids`
- `domain/prompting/modular_frames.py` — `resolve_character_context`의 계보 검증
- `adapters/llm/factory.py` — `build_author_client`
- `evaluation/cli.py` candidate arm 조립부 — r5 컨텍스트 구성 정본
- `evaluation/split_chapter_live.py` — beat 해석·생성 경로 참조
