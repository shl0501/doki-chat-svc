# Chapter Entry and Free-chat Credit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 챕터는 도전 시작 시 크레딧을 한 번 내고 전체 대화를 이용하며, 자유 채팅만 발화별 크레딧을 사용하는 구조를 구현합니다.

**Architecture:** api-svc 지갑을 공통 사용하되 `CHAPTER_ENTRY`와 `FREE_CHAT_UTTERANCE`로 과금 대상을 구분합니다. 챕터 입장은 기존 chat-svc의 멱등 session 생성과 연결해 도전 시작 처리·차감을 확정하고, 자유 채팅은 기존 생성 결과 조회·반영 경로에서 차감을 확정합니다. 앱·통화 연결 ID와 과금 대상은 분리합니다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy async, PostgreSQL, Alembic, pytest, iOS SwiftUI, Web React/TypeScript/Zustand, Android Kotlin/Compose를 사용합니다.

**Spec:** [Conversation Credit Design](../specs/2026-09-09-conversation-credit-design.md)를 함께 읽습니다. 이번 개정은 사용자의 과금 단위 정정을 반영한 계획이며 코드 구현은 수행하지 않았습니다.

## Global Constraints

- 챕터 도전 시작 시 크레딧을 한 번 차감하고 해당 run의 진행을 허용합니다. 자유 채팅만 발화별로 차감합니다.
- 챕터 과금 대상은 한 번의 run이며, 별도 도전권 개념·상품·보유 수량·발급·소모 상태를 만들지 않습니다.
- 결제한 챕터는 지갑 잔액이 0이어도 남은 대화를 진행할 수 있습니다.
- 앱 복귀·전송 재시도·통화 재연결은 같은 도전을 재개하며 새 결제를 만들지 않습니다.
- 명시적인 재도전은 새 입장 비용을 내고, 포기는 환급하지 않는 안을 제안합니다. 서비스 귀책 보상과 가격·무료 지급량은 별도 출시 정책으로 확정합니다.
- `chapter_entry_cost`와 `free_chat_utterance_cost`를 구분하며 이전 회원 30·일일 10·게스트 3크레딧 제안을 기본값으로 사용하지 않습니다.
- 실제 과금 모드는 서버의 챕터 계약과 run으로 결정합니다. 클라이언트의 mode·가격을 신뢰하지 않습니다.
- 잔액 변경은 api-svc만 수행하고, 무료 크레딧부터 사용합니다. `total = paid + free`, `available = total - reserved`를 유지합니다.
- DB 트랜잭션·잠금을 유지한 채 원격 session 생성·모델·음성·스토어 API를 호출하지 않습니다.
- 기존 session 멱등성, 이력 참조, 유한 생성 조회와 attempt 검증을 재사용하고 퇴역한 terminal outbox는 복구하지 않습니다.
- 기존 진행 중 챕터는 무료 계속 이용 권한으로 이관하고 소급 과금하지 않습니다.
- 진행 권한은 기존 run의 소유권·진행 상태와 연결된 입장 비용 차감 또는 면제 기록으로 판단합니다. 별도 권한 테이블이나 티켓 수명주기를 추가하지 않습니다.

## Repository Baseline

| 별칭 | 기준 및 위치 |
|---|---|
| API | 저장소는 `/Users/johnhuh619/projects/api-svc`입니다. 계획 기준은 로컬 `main`의 `8c0d418`이며, 읽기 검증은 `.worktrees/local-main-container`에서 수행했습니다. 기본 폴더의 오래된 기능 브랜치를 구현 기준으로 사용하지 않습니다. |
| Chat | `/Users/johnhuh619/projects/relationship-quest-chat`의 `4b3a84e`를 확인했습니다. |
| App | `/Users/johnhuh619/projects/frontend`의 `main`인 `7370462`를 확인했습니다. |
| BO | `/Users/johnhuh619/projects/backoffice`에서 회원 상세 프로토타입과 API 구조를 확인했습니다. |

아래 경로는 각 저장소 기준입니다. 새 migration은 구현 시작 시 최신 Alembic head 뒤에 추가합니다. 조사 시 API head 파일은 `061_chat_history_references.py`였지만, 번호를 예약하거나 기존 migration을 고치지 않습니다.

## Delivery Order

`1. 공통 지갑 → 2. 가격·조회 → 3. 챕터 시작 과금 → 4. 자유 채팅 → 5. 복구·운영 → 8. 통합 출시` 순서로 진행합니다. API 계약 이후 `6. iOS·Web`과 `7. Android`는 병렬로 진행할 수 있습니다. `9. 유료 충전`은 별도 출시 단위이며, 첫 출시부터 유료 충전을 포함하면 출시 선행 조건으로 옮깁니다.

### Task 1: Shared Wallet Ledger

**Files:** API의 `app/models/credit/{user_credit,credit_lot,credit_history}.py`, `app/models/__init__.py`를 수정합니다. `app/models/credit/{credit_reservation,credit_reservation_allocation}.py`, `app/services/credit/{wallet,types,policy}.py`, 새 additive migration, `tests/services/test_credit_wallet.py`, `tests/migrations/test_credit_wallet_migration.py`, `tests/integration/test_credit_wallet_postgres.py`를 추가합니다.

**Interfaces:** 지갑 함수는 `AsyncSession`을 받아 상태를 변경하고 내부 commit을 하지 않습니다. 입장·발화별 서비스가 원자적 경계를 소유합니다.

```python
from dataclasses import dataclass
from typing import Literal
from sqlalchemy.ext.asyncio import AsyncSession

ChargeKind = Literal['CHAPTER_ENTRY', 'FREE_CHAT_UTTERANCE']

@dataclass(frozen=True)
class WalletSnapshot:
    balance: int
    paid_credit: int
    free_credit: int
    reserved_credit: int
    available_credit: int
    wallet_version: int

@dataclass(frozen=True)
class ReservationSnapshot:
    reservation_id: str
    charge_kind: ChargeKind
    subject_id: str
    cycle: int
    amount: int
    state: str  # reserved / captured / released

async def read_wallet(db: AsyncSession, *, member_id: int) -> WalletSnapshot: ...
async def grant_credit(db: AsyncSession, *, member_id: int, amount: int,
                       credit_type: str, source_key: str) -> WalletSnapshot: ...
async def reserve_credit(db: AsyncSession, *, member_id: int, charge_kind: ChargeKind,
                         subject_id: str, cycle: int, amount: int,
                         pricing_version: str) -> ReservationSnapshot: ...
async def capture_credit(db: AsyncSession, *, reservation_id: str,
                         cycle: int) -> WalletSnapshot: ...
async def release_credit(db: AsyncSession, *, reservation_id: str,
                         cycle: int, reason_code: str) -> WalletSnapshot: ...
```

위 코드는 함수의 입출력 계약이며 함수 본문은 테스트와 함께 구현합니다.

- [ ] 기존 잔액·지급분·이력을 읽기 전용으로 대조하고 nullable·음수·불일치·지급분 누락을 구분합니다. 금액을 추정해서 맞추지 않습니다.
- [ ] 무료 2·유료 3에서 4를 예약하면 총잔액 5·예약 4·사용 가능 1, 확정 후 무료 0·유료 1·예약 0이 되는 테스트를 작성합니다. 해제하면 총잔액 5가 유지되어야 합니다. 이 숫자는 테스트 값입니다.
- [ ] 지급분에 `reserved_amount`를 두고 `remaining_amount - reserved_amount`만 예약합니다. 예약·할당·거래를 원자적으로 기록하고 `sum(lot.remaining_amount) = wallet.total`, `sum(lot.reserved_amount) = sum(active allocations) = wallet.reserved`를 검증합니다.
- [ ] 과금 종류와 대상별 확정 거래 고유 제약을 추가합니다. 실제 기존 잠금 순서를 확인해 수명주기 → 도전/턴 → 필요한 대화방 → 지갑 → 지급분으로 통일하고, 지급 경로가 뒤늦게 도전/턴 잠금을 얻지 않게 합니다. 두 PostgreSQL 연결로 도전 시작 비용 예약과 자유 채팅 예약의 경합을 검증합니다.
- [ ] 기존 지갑 이관용 지급분·근거 이력을 멱등하게 생성하는 migration을 검증합니다. `uv run pytest tests/services/test_credit_wallet.py tests/migrations/test_credit_wallet_migration.py` 및 폐기 가능한 PostgreSQL 경합 테스트를 실행한 뒤 리뷰·커밋합니다.

### Task 2: Pricing, Grants and Wallet Queries

**Files:** API의 `app/services/credit/{service,grants,policy}.py`, `app/api/routes/credits.py`, `app/api/schemas/credit.py`, `app/services/member/profile.py`, `app/config.py`를 수정합니다. `app/api/routes/usage_quote.py`, `tests/routes/test_usage_quote.py`, `tests/services/test_credit_grants.py`를 추가합니다.

**Interfaces:** `GET /characters/{character_ref}/usage-quote`는 서버가 확인한 billing mode, 챕터 UID, 해당 비용, 가격 버전, 활성 도전을 반환합니다. 크레딧 조회에는 총잔액·예약·사용 가능 금액을 반환하며 모든 화면에 공통인 `message_cost`는 만들지 않습니다.

```text
CHAPTER_ENTRY capture subject = entry_request_id
CHAPTER_ENTRY execution uniqueness = member_id + run_id
FREE_CHAT_UTTERANCE capture subject = member_id + client_message_id
grant uniqueness = member_id + grant_policy_id + grant_period
```

- [ ] 서버의 `character_chapter.turn_limit` 및 run 계약을 기준으로 모드를 구분하는 테스트를 작성합니다. 클라이언트가 FREE_CHAT을 유료 입장 완료 챕터로 가장하거나 가격을 바꾸면 거절되어야 합니다.
- [ ] 챕터 UID별 입장 가격과 자유 채팅 발화 가격을 분리합니다. 시작 전 표시한 가격 버전이 바뀌면 새 가격을 확인하도록 409를 반환하고 자동으로 더 높은 가격을 청구하지 않습니다.
- [ ] 지급은 고유 근거 키를 사용하고, 반복 지급·시각 경계·게스트 자격을 테스트합니다. 실제 최초·일일 지급량은 설정으로 관리하며 정책이 정해지기 전에는 자동 지급 기능을 켜지 않습니다. 게스트 미리보기는 전체 챕터 진행 권한과 구분합니다.
- [ ] 잔액·거래·예약 조회에서 소유자를 검증하고 지갑 버전으로 오래된 응답의 덮어쓰기를 막습니다. 기존 `/members/me/payments` 계약은 보존하고 새 내역에는 도전·자유 채팅·지급·보상을 구분합니다.
- [ ] `uv run pytest tests/routes/test_credits_api.py tests/routes/test_usage_quote.py tests/services/test_credit_grants.py tests/routes/test_members_me.py`를 실행하고 API 문서를 갱신한 뒤 리뷰·커밋합니다.

### Task 3: Chapter Start and Access

**Files:** API에 `app/services/credit/chapter_entry.py`, `app/api/routes/chapter_entry.py`, 관련 schema, `tests/services/test_chapter_entry.py`, `tests/routes/test_chapter_entry.py`를 추가합니다. 공통 `credit_reservation`에 입장 요청 키·챕터·고정 session 키·연결 run을 기록하고 필요한 migration을 추가합니다. 별도 도전권 모델은 만들지 않습니다. `app/services/character/{chat_svc,chat_svc_http}.py`, `app/services/conversation/{service,finalization}.py`, `app/api/routes/conversations.py`를 수정합니다. Chat의 `application/journey.py`, `application/run_support.py`와 session 테스트는 기존 계약 확인·회귀 검증 대상입니다.

**Interfaces:** `POST /characters/{character_ref}/chapter-entry`는 `client_action_id`, `chapter_uid`, `pricing_version`을 받습니다. `start_chapter(...)`는 입장 요청 ID·처리 결과·정확한 run·지갑을 반환하고, `require_chapter_access(...)`는 회원·캐릭터·챕터·run의 일치와 진행 가능 상태, 연결된 차감 또는 명시적 비용 면제 기록을 확인합니다.

```text
PREPARE: persist entry_request_id and session key in credit_reservation; reserve CHAPTER_ENTRY
REMOTE: use existing /me/characters/{characterUid}/chapters/{chapterUid}/session
COMMIT: verify and bind exact run + capture entry cost in one API transaction
ACCESS: owned resumable run + captured entry fee or explicit fee exemption
RESUME: reuse same run and entry transaction; no new charge
FINISH: use existing run COMPLETED or ABANDONED; no separate ticket state
RETRY: explicit new action -> new attempt and new entry charge
```

- [ ] 같은 요청 키의 중복 시작, 다른 키의 두 기기 동시 시작, 응답 유실, 기존 유료 run 반환, 기존 무료 run 이관, 잘못된 챕터를 테스트합니다. 한 run에 두 입장 거래가 생기면 실패해야 합니다.
- [ ] API의 `_open_run`이 만드는 임의 키 대신 공통 크레딧 처리 기록에 고정한 키를 기존 session endpoint에 전달합니다. `session_run_id`의 기존 계약을 재사용합니다. 정확한 run에 연결한 뒤에는 session을 다시 만들지 않고 저장된 run을 조회합니다. 다른 기존 run을 반환받으면 그 실행의 유효 권한을 재사용하고 새 예약은 해제합니다.
- [ ] `CHAPTER_ENTRY`의 `(member_id, client_action_id)`와 `(member_id, run_id)`에 해당하는 요청·차감 고유 제약을 추가합니다. 기존 회원·캐릭터 수명주기 잠금과 크레딧 요청 기록으로 중복 입장을 막고 run 연결과 비용 확정을 한 트랜잭션에서 수행합니다. 도전 완료·포기 상태는 기존 run을 사용하며 별도로 복제하지 않습니다.
- [ ] `start_call`을 신규 도전 구매와 재연결로 구분합니다. 현재 사용자 발화가 있으면 이전 run을 닫는 경로가 재접속에서 실행되지 않게 합니다. 잠시 나가기·앱 백그라운드는 같은 도전을 유지하고 명시적 포기만 abandon합니다. 이미 완료된 도전은 이어하기로 다시 열지 않습니다.
- [ ] 챕터의 일반 메시지·SSE·오프닝·통화 경로 모두 `require_chapter_access`를 통과시킵니다. 권한이 없으면 `CHAPTER_ENTRY_REQUIRED`를 반환하고 `ensure_run`이 새 챕터를 암묵적으로 열지 못하게 합니다. 잔액 0의 ACTIVE 도전은 정상 진행해야 합니다.
- [ ] API의 `tests/services/test_chapter_entry.py`, `tests/routes/test_chapter_entry.py`와 기존 session·통화·finalization 테스트를 실행합니다. 테스트 입장 비용 10으로 10턴 진행 후 총차감이 10이며 20이 아니고, 재개·판정·메시지 재시도는 추가 차감 0인지 확인한 뒤 리뷰·커밋합니다.

### Task 4: Free-chat Utterance Charging

**Files:** API의 `app/api/routes/{conversation_stream,conversations}.py`, `app/api/schemas/{conversation,chat_stream}.py`, `app/services/chat_stream/{ledger,persistence,retrieval}.py`, `app/services/character_chat/service.py`를 수정합니다. `app/services/credit/free_chat.py`를 추가하고 기존 stream·persistence·ledger 테스트에 회귀 사례를 넣습니다.

**Interfaces:** `reserve_free_chat_turn(...)`, `capture_free_chat_turn(...)`, `release_free_chat_turn(...)`는 Task 1의 공통 지갑 함수를 호출합니다. `FREE_CHAT_UTTERANCE`에는 논리적 `client_message_id`, 예약 주기, 예상 attempt, 확정 job을 연결합니다. 챕터에서는 이 함수를 호출하지 않고 Task 3의 권한 검사만 수행합니다.

- [ ] 같은 입력을 챕터와 FREE_CHAT에서 보냈을 때 전자는 추가 차감 0, 후자는 정상 완료 발화당 한 번 차감되는 테스트를 작성합니다. FREE_CHAT 새 run 생성이나 통화 시작은 무료여야 합니다.
- [ ] 자유 채팅 접수와 예약을 한 트랜잭션에서 기록합니다. 일반 API에도 `client_message_id`를 추가하고 SSE 실패 후 대체 전송에서 동일 ID를 사용합니다. 로컬 LLM 경로가 남아 있으면 같은 정책을 집행하며 임의의 무료 fallback을 허용하지 않습니다.
- [ ] `_persist_terminal_locked`의 현재 attempt와 예약 주기가 일치하고 결과가 `NEW`일 때만 이력 참조와 차감 또는 해제를 원자적으로 저장합니다. `REPLAY/REJECTED`는 금액을 바꾸지 않습니다. `mark_retry_submitted` 직후 과거 실패가 조회돼도 새 예약이 유지되어야 합니다.
- [ ] 모델 생성 전 잔액 부족을 409로 거절하고 입력을 보존합니다. 이미 완료된 발화, 오프닝, 재생, 챕터 판정은 다시 예약하지 않습니다. TTS 실패만으로 정상 완료된 텍스트 발화 비용을 취소하지 않습니다.
- [ ] 기존 stream API·ledger·persistence·PostgreSQL 동시성 테스트를 실행합니다. Chat의 `tests/test_inline_generation_postgres_integration.py`와 `tests/test_inline_generation_voice.py` 계약을 확인하고 세 클라이언트 대체 경로를 대조한 뒤 리뷰·커밋합니다.

### Task 5: Recovery and Compensation

**Files:** API에 `app/services/credit/{reconciliation,adjustments}.py`, `app/api/routes/internal_credits.py`, `scripts/credit_admin.py`, `tests/services/test_credit_reconciliation.py`, `tests/routes/test_internal_credits.py`를 추가합니다. `app/main.py`, 원장 모델·migration과 기존 `chat_stream/retrieval.py`, `conversation/finalization.py`를 연결합니다.

**Interfaces:** `reconcile_pending_credits(session_factory, *, limit)`는 과금 종류로 분기합니다. 챕터 입장은 고정 session 키/도전 ID로 정확한 run과 권한 상태를 확인하고, 자유 채팅은 `reconcile_turns`의 생성 결과를 확인합니다. 챕터의 개별 발화 실패를 도전 시작 비용 환급로 처리하지 않습니다.

- [ ] 두 종류 모두 `prepared → dispatching → bound` 전송 상태와 DB lease·다음 확인 시각을 저장합니다. 실제 원격 호출 전에 조건부 `prepared → dispatching` 갱신이 성공해야 합니다. `prepared` 취소와 경합한 원 요청은 더 이상 전송하지 못해야 합니다.
- [ ] 입장 예약 직후 종료, run 생성 직후 API 종료, run 연결·차감 commit 직후 응답 유실, 자유 채팅 완료 직후 종료를 각각 재현합니다. `dispatching`의 timeout·404는 자동 해제하지 않고 같은 대상 ID로 복구합니다.
- [ ] 취소된 접수 키는 기록을 보존하고 고정 오류를 반환합니다. 자유 채팅의 전송 전 취소는 로컬 failed·`CREDIT_ADMISSION_CANCELLED`로 표시해 생성 결과 조회 대상에서 제외합니다. 도전 시작 취소도 run 생성이 더 이상 일어나지 않는다는 근거가 있을 때만 해제합니다.
- [ ] 지갑 조회·앱 복귀와 API lifespan의 제한된 주기 점검을 연결합니다. replica 간 중복 조회와 한 건의 장기 오류가 전체 복구를 막지 않도록 lease·backoff·순회를 적용하고 원격 요청 중 DB 잠금을 유지하지 않습니다.
- [ ] 챕터 완료 불가 보상은 정확한 run을 종료·차단한 결과를 확인한 뒤 원래 차감 거래를 참조한 보상 거래를 기록합니다. 보상 처리 여부는 거래 이력으로 관리하고 별도의 도전권 상태는 만들지 않습니다. 생성이 아직 진행 중이면 차단·종료가 확정될 때까지 보상을 완료하지 않습니다. 부분 발화 실패·사용자 포기·챕터 FAIL에는 자동으로 이 경로를 호출하지 않습니다.
- [ ] 운영 지급·보상에 사유·담당자·권한·원거래·고유 요청 키를 요구하고 원거래를 초과한 보상을 막습니다. 관련 API·복구·경합 테스트를 실행하고 운영 절차를 문서화한 뒤 리뷰·커밋합니다.

### Task 6: iOS and Web Experience

**Files:** 아래 위치를 수정하고 각 클라이언트에 입장 처리·run 조회 API 모듈과 기존 도전 화면의 상태 관리를 추가합니다.

| 클라이언트 | 수정 위치와 신규 책임 |
|---|---|
| Web | `WEB/src/api/{types,conversationApi,conversationTurnStream}.ts`, `WEB/src/pages/chat/ChatRoomPage.tsx`, `WEB/src/call/useCallTurn.ts`, `WEB/src/pages/call/VideoCallPage.tsx`, `WEB/src/pages/my/{MyPage,RechargeSheet}.tsx`, `WEB/src/domain/guestGates.ts`를 수정합니다. `WEB/src/api/creditApi.ts`와 `WEB/src/stores/creditStore.ts`를 추가합니다. |
| iOS | `IOS/dokilabs/Services/{ConversationAPI,ConversationTurnStream,MemberAPI}.swift`, `IOS/dokilabs/Views/{ChatViews,VideoCallView,SettingsView}.swift`, `IOS/dokilabs/Theme/AppConfig.swift`를 수정합니다. `Services/CreditAPI.swift`와 `Models/CreditStore.swift`를 추가합니다. 기존 게스트 gate 호출부도 서버 잔액과 연결합니다. |

**Interfaces:** 도전 UI는 `가격 확인 → 입장 처리 중 → 도전 중 → 완료/포기` 상태와 `client_action_id`를 유지합니다. 자유 채팅 UI는 `draft → submitting → reserved → completed/failed`와 `client_message_id`를 유지합니다.

- [ ] 챕터 시작 버튼에 입장 가격과 전체 이용 범위를 표시하고, ACTIVE에서는 `이어하기`를 표시합니다. 진행 중 잔액이 0이어도 입력을 막지 않고 발화별 비용 표시를 숨깁니다.
- [ ] 잠시 나가기·백그라운드·재연결과 명시적인 포기를 구분합니다. 포기는 해당 도전이 끝난다는 설명을 제공하고, 실패 후 재도전·다음 챕터 시작은 비용을 안내한 별도 사용자 동작으로 처리합니다.
- [ ] 자유 채팅에서만 발화 비용·사용 가능 잔액과 부족 안내를 표시합니다. 실패한 입력을 보존하고 SSE와 일반 API 대체 전송에서 동일 발화 ID를 사용합니다.
- [ ] 지갑을 전역 상태 하나로 관리하고 모의 충전 구현을 제거합니다. 내역에서 챕터 도전·자유 채팅·보상을 구분하며, 게스트 미리보기 gate가 유효한 전체 챕터 진행 권한을 중단시키지 않게 합니다.
- [ ] Web의 `npm test`, `npm run build`, `npm run lint`와 iOS `dokilabs` scheme의 Simulator 테스트를 실행합니다. 결제 직후 앱 종료·두 기기 이어하기·잔액 0의 챕터·새 재도전·자유 채팅 부족 화면을 검증한 뒤 리뷰·커밋합니다.

### Task 7: Android Parity

**Files:** App의 `AND/app/src/main/java/com/dokilabs/android/network/{DokiApiClient,DokiRepository}.kt`, `data/Models.kt`, `MainActivity.kt`를 수정합니다. `data/CreditState.kt`, `network/CreditRepository.kt`, `network/ChapterEntryRepository.kt`와 지갑·도전·요청 테스트를 추가합니다.

- [ ] 기존 일반 메시지 API에 자유 채팅의 발화 ID와 챕터의 도전 권한 참조를 전달합니다. 스트리밍을 추가하지 않더라도 같은 과금 규칙이 적용되게 합니다.
- [ ] 챕터 시작·이어하기·포기·재도전과 자유 채팅 부족 안내를 구현합니다. 현재 오류를 조용히 버리는 처리를 제거하고 입력·재시도 상태를 보존합니다.
- [ ] 구현되지 않은 Android 실시간 통화를 유료 기능으로 표시하지 않습니다. 실제 지원되는 대화와 챕터 흐름에서 서버 정책을 집행합니다.
- [ ] `./gradlew testDebugUnitTest assembleDebug`를 실행하고 에뮬레이터에서 입장 완료 후 잔액 0의 진행, 앱 복귀, 새 재도전, 자유 채팅 과금을 검증한 뒤 리뷰·커밋합니다.

### Task 8: Migration, Verification and Rollout

**Files:** API의 API 계약·schema·ERD·관련 LLMWiki, App 동작 문서, Chat session 계약의 참조를 갱신합니다. 운영 문서는 API의 `docs/runbooks/conversation-credits.md`에 둡니다.

- [ ] 기존 진행 중 챕터의 run에 `MIGRATED_FREE` 사유의 입장 비용 면제 기록을 한 번 연결합니다. 과거 유료·무료 잔액을 보존하고 새 정책 때문에 진행 중 챕터를 막거나 중간 과금하지 않습니다.
- [ ] shadow 모드에서 신규 도전별 입장 비용과 FREE_CHAT 정상 완료 발화별 비용을 합산합니다. 챕터 발화 수를 입장 비용에 다시 더하면 실패로 판정합니다.
- [ ] 신규 입장·같은 도전 재개·포기·재도전·다음 챕터·FREE_CHAT 전환, 세 클라이언트, 일반 API 대체, 두 기기 동시 요청, 서버 재시작을 검증합니다. 과금 mode·임의 run 조작에 대한 서버 차단도 확인합니다.
- [ ] 기존 고객이 이미 비용을 낸 도전을 보존하면서 지원 앱과 서버가 준비된 사용자부터 적용합니다. 신규 요청의 과금은 접수 당시 가격으로 고정하고, 중단 시 신규 구매·신규 발화만 제한하며 기존 유료 챕터 이용과 거래 복구는 유지합니다.
- [ ] `git diff --check`, API의 `python scripts/llmwiki validate`, `python scripts/sync-agent-skills --check`와 변경 범위 테스트를 실행합니다. 실제 가격·무료 지급량·재도전·포기·장애 보상 정책이 운영 설정과 화면에 일치하는지 확인하고 출시합니다.

### Task 9: Paid Purchase Release as a Separate Project

첫 무료 버전의 완료 조건과 유료 판매의 완료 조건을 분리합니다. 유료 판매를 첫 출시부터 원하면 아래 작업을 출시 선행 조건으로 옮기되 Task 1~8의 지갑·복구 작업은 동일하게 사용합니다.

**Files:** API의 `app/models/credit/{payment,credit_package,credit_lot}.py`, 신규 `app/services/credit/purchases.py`, `app/api/routes/credit_purchases.py`와 스토어별 검증 어댑터를 추가합니다. iOS에는 StoreKit 구매 상태 소유자를, Android에는 Play Billing 구매 상태 소유자를 추가합니다.

- [ ] 실제 상품 ID·노출 가격·무료 보너스·판매 플랫폼을 결정하고 서버 상품표와 스토어 상품을 일치시킵니다. 기존 원격 UI 가격표나 하드코딩 상품은 결제 권한의 근거로 쓰지 않습니다.
- [ ] 스토어 검증 후 결제 기록·지급분·거래 이력을 한 트랜잭션으로 저장합니다. Apple의 스토어 환경·transaction ID, Google의 purchase token을 고유하게 관리하고 계정 연결을 검증합니다.
- [ ] 중복 영수증, 다른 계정의 영수증, 결제 보류·취소, 서버 검증 지연, 지급 직후 앱 종료, 재설치·재로그인, 다중 수량 구매를 검증합니다. 앱에서 성공을 표시한 것만으로 지급하지 않습니다.
- [ ] 환불·철회 통지의 중복·역순 도착과 부분 환불을 처리합니다. 아직 남은 구매분과 이미 사용한 구매분을 구분하고, 미회수량 처리 정책을 확정합니다. 권한 있는 운영자는 원결제와 원거래를 함께 추적할 수 있어야 합니다.
- [ ] 각 스토어의 시험 구매·환불과 전달 완료 처리를 검증한 뒤 해당 플랫폼의 결제 기능만 활성화합니다. Web 결제는 별도 선택이며, 소모형 상품을 재조회했다는 이유로 다시 지급하지 않습니다.

## Planning Verification

이번 개정에서 챕터와 FREE_CHAT의 서버 구분, 기존 session의 고정 Idempotency-Key·run 재사용, 통화 시작·포기·재접속 경계를 확인했습니다. 문서의 과금 단위·API·모델·앱 상태·테스트 기준을 함께 수정했습니다. 애플리케이션 코드·DB·운영 배포는 변경하지 않았으며 실제 가격·무료 지급량은 확정하지 않았습니다.
