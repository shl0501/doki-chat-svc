# 캐릭터 원장 ↔ chat-svc 매핑 이관 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 캐릭터 위임 매핑을 backend2 코드 하드코딩(`CHARACTER_MAP`)에서 캐릭터 원장(`character.chat_character_id` 컬럼)으로 옮기고, 실존하는 chat-svc 슬러그 3종(han-seoyun · wang-dagyeong · moon-haewon)으로 매핑 데이터를 채우고, 신규 캐릭터 온보딩 절차를 문서로 고정한다.

**Architecture:** backend2 `character` 테이블이 캐릭터 원장(이름·프로필·voice + `chat_character_id`)을 소유하고, chat-svc는 그 슬러그로 저작·발행된 페르소나/챕터 프롬프트를 소유한다. 연결점은 `chat_character_id` 하나뿐이며 NULL이면 위임하지 않고 로컬 LLM으로 돈다(기존 폴백 의미 유지). 챕터 선택은 이름 조립(`chapter_for`)을 버리고 journey 응답의 상태 기반 선택으로 바꾼다.

**Tech Stack:** FastAPI + SQLAlchemy(async) + Alembic (api-server/backend2), httpx, pytest(asyncio_mode=auto), PostgreSQL(도커 `dokilabs-postgres`), chat-svc(포트 8010, trusted-header 인증).

**Spec:** 대화에서 합의된 설계(A안). 요지: ① 매핑을 원장 컬럼으로 이관 ② chat-svc에 실존하는 3캐릭터를 backend2 원장에 최소 필드로 시드하고 매핑 ③ 온보딩 파이프라인 문서화. 원장에는 페르소나 전체가 아니라 `character` 테이블 스키마에 이미 있는 필드만 넣는다.

## Global Constraints

- 작업 저장소: `/Users/johnhuh619/projects/api-server` (Task 1·2), `/Users/johnhuh619/projects/relationship-quest-chat` (Task 2 재발행, Task 3 문서).
- 브랜치: api-server에서 `codex/chat-svc-character-ledger`.
- chat-svc DB와 Platform 사이에 FK를 만들지 않는다(경계 계약). chat-svc는 backend2 숫자 id를 모르고, backend2는 프롬프트 내용을 모른다.
- `chat_character_id IS NULL` = 위임 안 함 = 로컬 LLM 폴백. 이 의미를 깨는 변경 금지.
- chat-svc 호출 실패는 항상 폴백으로 흡수한다(기존 원칙: 통신 실패가 화면을 깨면 안 된다).
- 로컬 검증 환경: backend2 DB는 `dokilabs-postgres`(user postgres, db dokilabs), chat-svc는 `localhost:8010`, 내부 토큰 `local-chat-token`, chat-db는 `localhost:54329`(rqc/rqc-local).
- chat-svc 호출 헤더: `X-User-Id: {member_id}` + `X-RQC-Internal-Token`. 카탈로그 포함 전 경로에 필요하다(trusted-header 모드).
- 커밋은 태스크 단위로 자주. 메시지는 conventional commit.

---

### Task 1: `chat_character_id` 컬럼 신설 + 매핑을 원장으로 이관

**Files:**
- Create: `backend2/alembic/versions/028_chat_character_id.py`
- Create: `backend2/tests/__init__.py` (빈 파일), `backend2/tests/test_chat_svc.py`
- Modify: `backend2/app/models/character/character.py` (컬럼 추가)
- Modify: `backend2/app/services/character/chat_svc.py` (`CHARACTER_MAP`·`slug_for`·`chapter_for` 제거, 시그니처 변경, `pick_chapter` 신설)
- Modify: `backend2/app/services/character/relationship.py:52` (slug 조회 후 주입)
- Modify: `backend2/app/services/character_chat/service.py:201,282` (행에서 slug 직접 읽기)
- Modify: `backend2/app/services/conversation/service.py:179` (slug 조회 후 주입)

**Interfaces:**
- Produces (chat_svc.py 새 공개 시그니처 — Task 2·3이 전제):
  - `async def journey_stage(member_id: int, slug: str) -> int | None`
  - `async def ensure_run(member_id: int, character_id: int, slug: str) -> str | None` (기존 `stage` 파라미터 삭제 — 챕터를 journey 상태로 고르므로 불필요)
  - `def reset_for_new_call(member_id: int, character_id: int, slug: str | None) -> None`
  - `def pick_chapter(chapters: list[dict]) -> str | None` (순수 함수, 단위 테스트 대상)
  - `send_turn`은 변경 없음(run_id 기반).
- Produces (모델): `Character.chat_character_id: str | None` (unique, nullable).

- [ ] **Step 1: 실패하는 테스트 작성** — `backend2/tests/test_chat_svc.py`

```python
"""chat_svc 챕터 선택 — journey 상태만 보고 고른다. 이름 규칙 조립은 없다."""
from app.services.character.chat_svc import pick_chapter


def test_pick_chapter_prefers_first_openable():
    chapters = [
        {"chapterId": "A", "status": "PASSED"},
        {"chapterId": "B", "status": "FAILED"},
        {"chapterId": "C", "status": "AVAILABLE"},
    ]
    # FAILED 는 재도전 가능이므로 순서상 먼저 온 B 를 고른다.
    assert pick_chapter(chapters) == "B"


def test_pick_chapter_in_progress_is_openable():
    assert pick_chapter([{"chapterId": "X", "status": "IN_PROGRESS"}]) == "X"


def test_pick_chapter_none_when_nothing_openable():
    chapters = [
        {"chapterId": "A", "status": "PASSED"},
        {"chapterId": "B", "status": "LOCKED"},
    ]
    assert pick_chapter(chapters) is None


def test_pick_chapter_empty():
    assert pick_chapter([]) is None
```

- [ ] **Step 2: 실패 확인**

Run: `cd /Users/johnhuh619/projects/api-server/backend2 && uv run pytest tests/test_chat_svc.py -v`
Expected: FAIL — `ImportError: cannot import name 'pick_chapter'`

- [ ] **Step 3: 모델 + 마이그레이션**

`character.py`의 `tmi` 컬럼 아래에 추가:

```python
    #: chat-svc 콘텐츠 슬러그. NULL 이면 위임하지 않는다(로컬 LLM).
    #: chat-svc 에 이 슬러그로 저작·발행된 콘텐츠가 있어야만 값을 넣는다.
    chat_character_id: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
```

`028_chat_character_id.py`:

```python
"""character.chat_character_id — chat-svc 위임 매핑을 코드에서 원장으로 옮긴다."""

import sqlalchemy as sa
from alembic import op

revision = "028_chat_character_id"
down_revision = "027_affinity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("character", sa.Column("chat_character_id", sa.String(100), nullable=True))
    op.create_unique_constraint(
        "uq_character_chat_character_id", "character", ["chat_character_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_character_chat_character_id", "character", type_="unique")
    op.drop_column("character", "chat_character_id")
```

- [ ] **Step 4: chat_svc.py 리팩터** — 아래 변경을 정확히 적용

1. 모듈 docstring에서 "캐릭터 매핑이 비어 있으면…" 문단을 "매핑은 `character.chat_character_id` 가 소유한다. NULL 이면 위임하지 않는다." 로 교체. `CHARACTER_MAP`, `slug_for`, `chapter_for` 삭제.
2. 순수 함수 신설:

```python
#: 열 수 있는 챕터 상태. FAILED 는 재도전 가능 — 재시도가 이 게임의 기본이다.
_OPENABLE = ("AVAILABLE", "IN_PROGRESS", "FAILED")


def pick_chapter(chapters: list[dict]) -> str | None:
    """journey 응답에서 지금 열 수 있는 첫 챕터. 없으면 None.

    챕터 ID 는 캐릭터마다 명명이 다르다(FIRST_MEETING_CAFE vs
    WANG_FIRST_MEETING_NIGHT_STORE). 이름을 조립하지 말고 상태만 본다.
    """
    return next(
        (c["chapterId"] for c in chapters if c.get("status") in _OPENABLE), None
    )
```

3. `journey_stage(member_id, character_id)` → `journey_stage(member_id, slug)`: 함수 첫머리의 `slug = slug_for(character_id); if slug is None: return None` 을 삭제하고 파라미터 slug 를 그대로 사용.
4. `reset_for_new_call(member_id, character_id)` → `reset_for_new_call(member_id, character_id, slug)`: `if slug_for(character_id) is None` → `if slug is None`. `_close_active_run(member_id, character_id)` → `_close_active_run(member_id, character_id, slug)` 로 slug 를 끝까지 전달(`_resets` 키는 `(member_id, character_id)` 유지 — `_accumulate` 가 로컬 호감도 행을 찾는 데 character_id 가 필요하다).
5. `ensure_run(member_id, character_id, stage)` → `ensure_run(member_id, character_id, slug)`: `chapter = chapter_for(...)` 삭제. journey 를 읽어 usable 한 `activeRunId` 재사용은 기존대로, 없으면(또는 방금 정산했으면) journey 를 다시 읽고 `chapter = pick_chapter(chapters)` 로 고른다. `chapter is None` 이면 `return None`. 기존의 "LOCKED·PASSED 면 다음 챕터로 갈아타기" 블록은 통째로 삭제(선택 로직이 이미 상태 기반이므로 불필요).

- [ ] **Step 5: 호출부 3곳 수정**

`relationship.py` `get_stage` (52행 근처) — 파일 상단에 `from app.models.character.character import Character` 추가 후:

```python
    slug = await db.scalar(
        select(Character.chat_character_id).where(Character.id == character_id)
    )
    if slug is None:
        return local
    remote = await chat_svc.journey_stage(member_id, slug)
```

`character_chat/service.py` — 201행: `is_delegated = character.chat_character_id is not None`. 282행: `run_id = await chat_svc.ensure_run(member_id, character.id, character.chat_character_id)` (기존 `relationship_stage` 인자 삭제. `relationship_stage` 변수 자체는 말투 밴드 선택에 계속 쓰이므로 남긴다).

`conversation/service.py` 179행 — `Character` 임포트 추가 후:

```python
    chat_slug = await db.scalar(
        select(Character.chat_character_id).where(Character.id == character_id)
    )
    chat_svc.reset_for_new_call(member_id, character_id, chat_slug)
```

- [ ] **Step 6: 테스트 통과 + 잔재 검사**

Run: `cd /Users/johnhuh619/projects/api-server/backend2 && uv run pytest tests/ -v`
Expected: 4 PASS
Run: `rg -n 'CHARACTER_MAP|slug_for|chapter_for' app/`
Expected: 출력 없음

- [ ] **Step 7: 마이그레이션 적용 + 커밋**

Run: `cd /Users/johnhuh619/projects/api-server/backend2 && uv run alembic upgrade head` (또는 컨테이너 재시작 — entrypoint 가 upgrade 를 돈다)
Verify: `docker exec dokilabs-postgres psql -U postgres -d dokilabs -c '\\d character' | grep chat_character_id`

```bash
cd /Users/johnhuh619/projects/api-server
git checkout -b codex/chat-svc-character-ledger
git add backend2/alembic/versions/028_chat_character_id.py backend2/app backend2/tests
git commit -m "feat: move chat-svc character mapping from code to ledger column"
```

---

### Task 2: 매핑 데이터 시드 + chat-svc 콘텐츠 재발행 + 스모크

**Files:**
- Create: `backend2/scripts/seed_delegated_characters.sql` (멱등)
- Modify: `backend2/.env` (chat-svc 접속 정보 — 커밋하지 않음)

**Interfaces:**
- Consumes: Task 1 의 `chat_character_id` 컬럼.
- Produces: 원장에 han-seoyun · wang-dagyeong · moon-haewon 행(최소 필드 + 매핑). Task 3 문서가 이 시드를 절차의 예시로 인용한다.

- [ ] **Step 1: 시드 SQL 작성** — 원장 최소 필드만. 페르소나 본문은 chat-svc 소유라 넣지 않는다. 값 출처: quest JSON 의 `display`(이름·tagline), 페르소나 `identity`(나이·직업).

```sql
-- 멱등: handle 이 이미 있으면 건너뛴다. id 는 박지 않는다(시퀀스에 맡긴다).
-- voice 는 캐릭터당 한 행(placeholder). 실제 성우 배정은 voice-service 원장 몫이다.
INSERT INTO voice (description)
SELECT v.d FROM (VALUES
  ('han-seoyun default voice'),
  ('wang-dagyeong default voice'),
  ('moon-haewon default voice')
) AS v(d)
WHERE NOT EXISTS (SELECT 1 FROM voice WHERE description = v.d);

INSERT INTO character (voice_id, name, handle, gender, age, description, job, chat_character_id)
SELECT (SELECT id FROM voice WHERE description = c.voice_desc),
       c.name, c.handle, 'female', c.age, c.description, c.job, c.slug
FROM (VALUES
  ('han-seoyun default voice',  '한서윤', 'han-seoyun',  '28',
   '뮤지컬을 좋아하는 북 디자이너', '출판 브랜드 편집 디자이너', 'han-seoyun'),
  ('wang-dagyeong default voice','왕다경', 'wang-dagyeong','26',
   '겁 없고 직설적인 감사팀 회계사', '감사팀 회계사', 'wang-dagyeong'),
  ('moon-haewon default voice', '문해원', 'moon-haewon', '22',
   '중고 만화책 낙서를 모으는 동물병원 야간 접수보조', '동물병원 야간 접수보조', 'moon-haewon')
) AS c(voice_desc, name, handle, age, description, job, slug)
WHERE NOT EXISTS (SELECT 1 FROM character WHERE handle = c.handle);
```

- [ ] **Step 2: 시드 적용 + 확인**

Run: `docker exec -i dokilabs-postgres psql -U postgres -d dokilabs < backend2/scripts/seed_delegated_characters.sql`
Verify: `docker exec dokilabs-postgres psql -U postgres -d dokilabs -c "SELECT id, name, handle, chat_character_id FROM character ORDER BY id"`
Expected: 비비안(매핑 NULL) + 신규 3행(매핑 채워짐)

- [ ] **Step 3: chat-svc 콘텐츠 재발행** — 라이브 카탈로그에 moon-haewon 이 없다(발행이 구버전).

relationship-quest-chat 저장소에서:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
RQC_CONTENT_DATABASE_URL=postgresql+psycopg://rqc:rqc-local@localhost:54329/rqc \
RQC_CONTENT_SOURCE_COMMIT=local RQC_CONTENT_PUBLISHED_BY=onboarding \
  uv run relationship-quest-content publish
RQC_CONTENT_DATABASE_URL=postgresql+psycopg://rqc:rqc-local@localhost:54329/rqc \
  uv run relationship-quest-content verify
```

Verify: `curl -s -H 'X-User-Id: smoke-1' -H 'X-RQC-Internal-Token: local-chat-token' http://localhost:8010/v1/characters` 에 3캐릭터가 모두 보인다.

- [ ] **Step 4: backend2 → chat-svc 접속 설정**

`backend2/.env` 에 (없으면) 추가 — backend2 는 도커 안이므로 호스트 포트로 부른다:

```
CHAT_SVC_BASE_URL=http://host.docker.internal:8010
CHAT_SVC_INTERNAL_TOKEN=local-chat-token
```

적용: `cd backend2 && docker compose up -d` (재기동, entrypoint 가 alembic 도 돈다).

- [ ] **Step 5: 스모크 — 위임 왕복 확인**

chat-svc 직접 (연결 대상이 살아 있는지):

```bash
curl -s -X POST -H 'X-User-Id: smoke-1' -H 'X-RQC-Internal-Token: local-chat-token' \
  -H 'Content-Type: application/json' -H "Idempotency-Key: $(uuidgen)" -d '{}' \
  http://localhost:8010/v1/me/characters/han-seoyun/chapters/FIRST_MEETING_CAFE/session
```

Expected: 200/201 + `runId`.

backend2 경유 (원장 매핑이 실제로 위임을 트리거하는지): backend2 로그를 지켜보며 채팅 한 턴을 보낸다. 앱 인증 계정이 필요하므로 이 단계는 로그 확인으로 갈음한다 —

Run: `docker logs -f backend2-api 2>&1 | grep chat_svc` (컨테이너 이름은 `docker ps` 로 확인)
Expected: 턴 발화 시 `chat_svc.turn_ok` (또는 최소한 `chat_svc.skip` 이 **안** 뜸). `chat_svc.skip` 이 뜨면 base/slug 설정을 재점검.

- [ ] **Step 6: 커밋**

```bash
cd /Users/johnhuh619/projects/api-server
git add backend2/scripts/seed_delegated_characters.sql
git commit -m "feat: seed delegated characters mapped to chat-svc content"
```

---

### Task 3: 온보딩 파이프라인 문서 + 소유권 결정 기록

**Files:**
- Create: `docs/character-onboarding.md` (api-server 저장소 루트의 docs/)
- Modify: `backend2/app/services/character/chat_svc.py` (docstring 의 ADR-0015 경고 블록 갱신)

**Interfaces:**
- Consumes: Task 1 의 컬럼 의미, Task 2 의 시드 절차(문서의 예시).

- [ ] **Step 1: 온보딩 문서 작성** — `docs/character-onboarding.md`

내용(전문을 그대로 쓴다):

```markdown
# 새 캐릭터 온보딩

캐릭터 하나가 살아 움직이려면 두 저장소에 각각 한 벌씩 필요하다.

| 소유자 | 소유물 | 키 |
|---|---|---|
| backend2 \`character\` 테이블 | 원장: 이름·프로필·voice·미디어 | 숫자 id (내부) |
| chat-svc \`data/\` + publish | 페르소나·챕터 프롬프트·퀘스트·관계 프로필 | 슬러그 |

연결점은 \`character.chat_character_id\` 하나다. NULL 이면 위임하지 않는다
(로컬 LLM 폴백). chat-svc 는 backend2 의 숫자 id 를 모르고, backend2 는
프롬프트 내용을 모른다. 두 DB 사이에 FK 를 만들지 않는다.

## 절차

1. **저작** — relationship-quest-chat \`data/\` 에 페르소나·챕터·퀘스트·관계
   프로필을 저작한다. \`docs/character-authoring/\` 가이드를 따른다.
   퀘스트 JSON 의 \`characterId\` 가 곧 슬러그다.
2. **발행** — \`relationship-quest-content publish && verify\`.
   카탈로그(\`GET /v1/characters\`)에 슬러그가 보여야 다음 단계 의미가 있다.
3. **원장 등록** — backend2 \`character\` 에 행을 만들고
   \`chat_character_id\` 에 슬러그를 넣는다. 최소 필드면 된다 — 페르소나
   본문은 chat-svc 소유라 원장에 복사하지 않는다.
   예시: \`backend2/scripts/seed_delegated_characters.sql\`.
4. **스모크** — 슬러그로 세션을 열어 run 이 생기는지, backend2 로그에
   \`chat_svc.turn_ok\` 가 찍히는지 확인한다.

발행 없이 3번만 하면 매 턴 404 를 부른다. 순서를 지킨다.

## 소유권 결정 (ADR-0015 갱신)

관계 단계의 정본은 chat-svc journey 다. \`member_character.stage\` 는
미러(캐시)이고 내려가지 않는다(\`max()\` 원칙). ADR-0015 의 "로컬 stage 가
권위값" 조항은 위임 캐릭터에 한해 이 문서로 대체된다.
```

- [ ] **Step 2: chat_svc.py docstring 갱신** — "⚠️ ADR-0015 와 어긋난다 … 결정이 필요하다" 블록을 다음으로 교체:

```python
> 소유권 결정은 docs/character-onboarding.md 에 있다. 위임 캐릭터의 stage 정본은
> chat-svc journey 이고 member_character.stage 는 미러다(ADR-0015 는 그 범위에서 대체).
```

- [ ] **Step 3: 확인 + 커밋**

Run: `cd /Users/johnhuh619/projects/api-server/backend2 && uv run pytest tests/ -v` (문서 변경이 코드를 깨지 않았는지 회귀 확인)

```bash
cd /Users/johnhuh619/projects/api-server
git add docs/character-onboarding.md backend2/app/services/character/chat_svc.py
git commit -m "docs: character onboarding pipeline and stage ownership decision"
```

---

## Self-Review 결과

- 스펙 커버리지: ① 이관=Task 1 ② 데이터 교정(A안)+챕터 선택 수리=Task 1 Step 4 + Task 2 ③ 온보딩 문서화+ADR=Task 3. 라이브에서 발견된 문해원 미발행은 Task 2 Step 3 이 덮는다.
- 타입 일관성: `pick_chapter` 는 Task 1 Step 1 테스트와 Step 4 구현이 동일 시그니처. `ensure_run` 새 시그니처는 Step 5 호출부와 일치.
- 미해결 항목(의도된 범위 밖): 비비안 콘텐츠 저작(C안 후속), backend2 앱 계정 통한 완전 e2e(수동 확인으로 갈음), admin 화면에서 chat_character_id 편집 UI.
