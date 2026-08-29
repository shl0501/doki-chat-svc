# Character UID Quest v3 — chat-svc Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** chat-svc가 `character-quest-v3` 스키마로 캐릭터·챕터 UID 사본을 파싱·검증하고
카탈로그로 서빙하며, 활성 퀘스트 5개를 v3로 재발급한다.

**Architecture:** UID의 정본은 api-server 원장이고, 퀘스트 JSON의
`characterUid`·`chapters[].chapterUid`는 저작 시점에 기입되는 사본이다. v3 파서가
UUID 형식과 중복을 검증하고, 카탈로그가 그 값을 그대로 서빙한다. v1/v2 revision과
기존 run pin은 손대지 않는다.

**Tech Stack:** Python 3.12, FastAPI, pytest, 기존 content CLI(publish/verify).

**Spec:** `../../../../api-server/docs/superpowers/specs/2026-08-30-character-uid-ledger-design.md`

## Global Constraints

- v1/v2 퀘스트는 계속 파싱되며 UID 접근자는 `None`이다. 발행된 구 revision은 불변이다.
- UUID는 RFC 4122 소문자 하이픈 형식만 허용한다:
  `^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`
- 고정 UID 값은 spec §5.2의 발급 표가 정본이다. 다른 곳에서 생성하지 않는다.
- 이번 콘텐츠 변경은 퀘스트 5개와 포인터뿐이다. 챕터·페르소나·프롬프트 revision과
  기존 prompt hash는 바뀌면 안 된다.
- 이 재발급은 git+CLI 경로의 마지막 발행이다. 이후 신규 콘텐츠는 admin API 단일 경로다.
- 계획 실행 중 커밋은 사용자가 승인했을 때만 한다. 각 task의 메시지는 권장안이다.

## 파일 지도

- Modify: `src/relationship_quest_chat/domain/quest/models.py` — v3 스키마 파서.
- Modify: `src/relationship_quest_chat/domain/content/character_pack.py` — v3 수용.
- Modify: `src/relationship_quest_chat/application/catalog.py` — UID 서빙.
- Create: `data/quests/lee-seoyeon-quest-v4.json` 외 4개 — v3 재발급.
- Modify: `data/pointers/content-pointers-v1.json`
- Modify: `docs/deployment/platform-api-chat-contract.md`, `docs/runbooks/agent-character-onboarding.md`
- Test: `tests/test_quest_models.py`, `tests/test_character_pack_publish.py`,
  `tests/test_poc_character_catalog.py`

---

### Task 1: character-quest-v3 파서

**Files:**

- Modify: `src/relationship_quest_chat/domain/quest/models.py`
- Test: `tests/test_quest_models.py`

**Interfaces:**

- Produces: `QUEST_SCHEMA_VERSION_V3 = "character-quest-v3"`,
  `QuestSpec.character_uid: str | None`, `QuestChapterBinding.chapter_uid: str | None`.
  v3에서는 두 값이 항상 str이고, v1/v2에서는 항상 `None`이다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_quest_models.py`에 추가한다. 기존 테스트의 v2 payload helper를 참고해
v3 payload를 만드는 helper를 두고 다음을 고정한다.

```python
V3_CHAR_UID = "b505a441-2f48-4616-9c87-d6a16589d7b5"
V3_CHAPTER_UIDS = (
    "495aea8d-fd46-474b-a1b3-62d718020e03",
    "e9558ae6-4120-4e5c-a683-9d578d428cf6",
    "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
)


def _v3_payload() -> dict:
    payload = _v2_payload()  # 기존 helper. 없으면 v2 fixture를 deepcopy한다.
    payload["schemaVersion"] = "character-quest-v3"
    payload["characterUid"] = V3_CHAR_UID
    for binding, uid in zip(payload["chapters"], V3_CHAPTER_UIDS):
        binding["chapterUid"] = uid
    return payload


def test_v3_quest_parses_uids() -> None:
    quest = parse_quest(REVISION_KEY, _v3_payload(), "digest")
    assert quest.character_uid == V3_CHAR_UID
    assert tuple(b.chapter_uid for b in quest.chapters) == V3_CHAPTER_UIDS


def test_v2_quest_uid_accessors_are_none() -> None:
    quest = parse_quest(REVISION_KEY, _v2_payload(), "digest")
    assert quest.character_uid is None
    assert all(b.chapter_uid is None for b in quest.chapters)


def test_v3_requires_character_uid() -> None:
    payload = _v3_payload()
    del payload["characterUid"]
    with pytest.raises(QuestSpecError):
        parse_quest(REVISION_KEY, payload, "digest")


def test_v3_rejects_malformed_uuid() -> None:
    payload = _v3_payload()
    payload["characterUid"] = "B505A441-2F48-4616-9C87-D6A16589D7B5"  # 대문자 거부
    with pytest.raises(QuestSpecError):
        parse_quest(REVISION_KEY, payload, "digest")


def test_v3_rejects_duplicate_chapter_uid() -> None:
    payload = _v3_payload()
    payload["chapters"][1]["chapterUid"] = payload["chapters"][0]["chapterUid"]
    with pytest.raises(QuestSpecError):
        parse_quest(REVISION_KEY, payload, "digest")


def test_v2_rejects_uid_fields() -> None:
    payload = _v2_payload()
    payload["characterUid"] = V3_CHAR_UID
    with pytest.raises(QuestSpecError):
        parse_quest(REVISION_KEY, payload, "digest")
```

`REVISION_KEY`와 `_v2_payload`는 기존 테스트 파일의 이름을 따른다. 실제 파일에 있는
helper 이름이 다르면 그 이름을 쓴다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/test_quest_models.py`
Expected: 새 테스트가 `unsupported quest schema` 또는 exact-field 오류로 실패한다.

- [ ] **Step 3: 파서 구현**

`models.py`에 다음을 추가·수정한다.

```python
import re

QUEST_SCHEMA_VERSION_V3 = "character-quest-v3"

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)

_ROOT_FIELDS_V3 = _ROOT_FIELDS | {"characterUid"}
_CHAPTER_FIELDS_V3 = _CHAPTER_FIELDS_V2 | {"chapterUid"}


def _uuid_text(value: object, path: str) -> str:
    text = _text(value, path)
    if not _UUID_RE.match(text):
        raise QuestSpecError(f"{path} must be a lowercase RFC 4122 UUID")
    return text
```

- `QuestSpec`에 `character_uid: str | None`, `QuestChapterBinding`에
  `chapter_uid: str | None` 필드를 추가한다(frozen dataclass 필드 순서 주의 —
  기본값 없는 필드 뒤에 두거나 `default=None`으로 둔다).
- `parse_quest`: schema_version 허용 집합에 V3를 추가하고, root exact-field 집합을
  v3면 `_ROOT_FIELDS_V3`, 아니면 `_ROOT_FIELDS`로 분기한다. v3면
  `character_uid=_uuid_text(payload["characterUid"], "characterUid")`, 아니면 `None`.
- `_binding`: v3면 `_CHAPTER_FIELDS_V3`로 exact-field 검사하고
  `chapter_uid=_uuid_text(payload["chapterUid"], f"{path}.chapterUid")`를 넣는다.
- `parse_quest` 마지막에 챕터 UID 중복 검사를 추가한다.

```python
    if schema_version == QUEST_SCHEMA_VERSION_V3:
        uids = [binding.chapter_uid for binding in chapters]
        if len(set(uids)) != len(uids):
            raise QuestSpecError("chapters must not repeat chapterUid")
```

- `__all__`에 `QUEST_SCHEMA_VERSION_V3`를 추가한다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest -q tests/test_quest_models.py tests/test_content_resolvers.py`
Expected: PASS.

- [ ] **Step 5: 승인된 경우 커밋**

권장 메시지: `feat(quest): parse character and chapter uids in quest v3`

---

### Task 2: 팩 검증기 v3 수용

**Files:**

- Modify: `src/relationship_quest_chat/domain/content/character_pack.py`
- Test: `tests/test_character_pack_publish.py`

**Interfaces:**

- Consumes: Task 1의 `QUEST_SCHEMA_VERSION_V3`.
- Produces: `resolve_character_pack`이 v2와 v3 퀘스트를 모두 수용한다. admin Draft
  경로가 이 함수를 쓰므로, 이 변경이 단일 경로의 v3 반입을 가능하게 한다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_character_pack_publish.py`의 기존 pack fixture를 참고해, v3 퀘스트로 만든
팩이 통과하고 v3에서 UID가 빠지면 실패하는 테스트를 추가한다.

```python
def test_pack_accepts_quest_v3(v3_pack_source) -> None:
    closure = resolve_character_pack(
        v3_pack_source, V3_QUEST_REVISION, APPROVED_FRAME_REVISION
    )
    assert closure.quest.character_uid is not None


def test_pack_rejects_unknown_schema(v2_pack_source_with_bad_schema) -> None:
    with pytest.raises(CharacterPackInvalid):
        resolve_character_pack(
            v2_pack_source_with_bad_schema, QUEST_REVISION, APPROVED_FRAME_REVISION
        )
```

fixture는 기존 v2 pack fixture를 복제해 퀘스트만 v3 payload(Task 1의 UID 값)로 바꿔
만든다. 기존 fixture 구성 방식(파일 기반인지 dict 기반인지)을 그대로 따른다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/test_character_pack_publish.py -k v3`
Expected: `schemaVersion` invalid로 실패한다.

- [ ] **Step 3: 구현**

`character_pack.py`의 고정 검사를 집합 검사로 바꾼다.

```python
        if quest.schema_version not in {"character-quest-v2", "character-quest-v3"}:
            _invalid(quest_revision, "schemaVersion")
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest -q tests/test_character_pack_publish.py tests/test_admin_character_pack_promotion.py`
Expected: PASS.

- [ ] **Step 5: 승인된 경우 커밋**

권장 메시지: `feat(pack): accept quest v3 in the character pack validator`

---

### Task 3: 카탈로그 UID 서빙

**Files:**

- Modify: `src/relationship_quest_chat/application/catalog.py`
- Test: `tests/test_poc_character_catalog.py`

**Interfaces:**

- Consumes: Task 1의 `QuestSpec.character_uid`, `QuestChapterBinding.chapter_uid`.
- Produces: 카탈로그 응답에 `characterUid`(최상위)와 `chapters[].chapterUid`가
  포함된다. v3 이전 퀘스트에서는 두 키가 아예 없다(null로 넣지 않는다).

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_catalog_serves_uids_for_v3_quest(v3_catalog_store) -> None:
    entry = v3_catalog_store.character_catalog("han-somin")
    assert entry["characterUid"] == "b505a441-2f48-4616-9c87-d6a16589d7b5"
    uids = [c["chapterUid"] for c in entry["chapters"]]
    assert len(uids) == 3 and len(set(uids)) == 3


def test_catalog_omits_uids_for_v2_quest(v2_catalog_store) -> None:
    entry = v2_catalog_store.character_catalog("han-somin")
    assert "characterUid" not in entry
    assert all("chapterUid" not in c for c in entry["chapters"])
```

fixture는 기존 카탈로그 테스트의 store 구성 방식을 그대로 쓰되 퀘스트 payload만
바꾼다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/test_poc_character_catalog.py -k uid`
Expected: KeyError `characterUid`로 실패한다.

- [ ] **Step 3: 구현**

`catalog.py`의 `_catalog_entry`에서 chapter dict과 반환 dict에 조건부로 넣는다.

```python
            chapter_entry = { ...기존 키 그대로... }
            if binding.chapter_uid is not None:
                chapter_entry["chapterUid"] = binding.chapter_uid
            chapters.append(chapter_entry)
        entry = {
            "characterId": quest.character_id,
            "name": quest.display_name,
            "tagline": quest.tagline,
            "chapters": chapters,
        }
        if quest.character_uid is not None:
            entry["characterUid"] = quest.character_uid
        return entry
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest -q tests/test_poc_character_catalog.py`
Expected: PASS.

- [ ] **Step 5: 승인된 경우 커밋**

권장 메시지: `feat(catalog): serve character and chapter uids`

---

### Task 4: 활성 퀘스트 5개 v3 재발급 (git+CLI 경로의 마지막 발행)

**Dependencies:** Task 1~3 코드가 배포 가능한 상태여야 한다. 운영 publish는 chat-svc
코드 배포(spec §10 순서 1) 뒤에만 수행한다. 로컬 저작·테스트는 기다릴 필요 없다.

**Files:**

- Create: `data/quests/lee-seoyeon-quest-v4.json`
- Create: `data/quests/lee-haeun-quest-v4.json`
- Create: `data/quests/han-somin-quest-v4.json`
- Create: `data/quests/park-sera-quest-v5.json`
- Create: `data/quests/seo-jian-quest-v5.json`
- Modify: `data/pointers/content-pointers-v1.json`

- [ ] **Step 1: v3 퀘스트 파일 저작**

각 캐릭터의 현재 활성 revision 파일(lee-seoyeon/lee-haeun/han-somin `-v3`,
park-sera/seo-jian `-v4`)을 복사해 새 revision 파일을 만들고 다음만 바꾼다.

- `schemaVersion`: `character-quest-v3`
- `questRevision`: 새 파일 이름과 같게 (예: `han-somin-quest-v4`)
- `characterUid`: spec §5.2 표의 값.
- `chapters[n].chapterUid`: spec §5.2 표의 챕터 n 값. 배열 순서가 곧 number다.

spec §5.2 고정 값 (재수록):

| characterId | characterUid | ch1 | ch2 | ch3 |
|---|---|---|---|---|
| lee-seoyeon | `c6fca6ba-406f-4ec2-a3dd-9677f7215dfe` | `74d2ca6b-83b0-4cc4-94c2-5d61e0962166` | `4b0be885-922a-406c-9f66-31a048155c93` | `d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5` |
| lee-haeun | `481c1c0e-d1c8-46c1-bd9c-823660c1e39a` | `4a0d2292-c644-42ad-852f-97a892854fdd` | `6eb9ae63-edb9-474f-98ce-53157c52098c` | `d6d0bf24-001e-4b74-9990-a1307f684c57` |
| han-somin | `b505a441-2f48-4616-9c87-d6a16589d7b5` | `495aea8d-fd46-474b-a1b3-62d718020e03` | `e9558ae6-4120-4e5c-a683-9d578d428cf6` | `75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1` |
| park-sera | `79a8a81a-aa02-4a97-b4de-36e37bd923ae` | `8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9` | `e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1` | `63d777c8-a83c-430f-b58b-8dd2911e3c4a` |
| seo-jian | `d52fae6c-e439-4b47-beb7-8c00485be58f` | `d999f04d-58ec-47d5-863f-551d92f977b2` | `a680cd90-ccf9-4e4e-9001-be0b2a9c95b3` | `290a798c-aa11-4d8b-815f-a69594e25f01` |

다른 필드(display, personaRevision, chapterRevision, profileRevision)는 byte-identical
해야 한다. 기존 활성 파일은 수정하지 않는다.

- [ ] **Step 2: 포인터 갱신**

`data/pointers/content-pointers-v1.json`의 quest 포인터 5건을 새 revision으로 바꾼다.

- [ ] **Step 3: 콘텐츠 테스트 확인**

Run: `uv run pytest -q tests/test_quest_models.py tests/test_content_resolvers.py tests/test_served_bundle_invariants.py tests/test_poc_character_catalog.py`
Expected: PASS. 활성 퀘스트 revision을 상수로 pin한 테스트가 있으면 새 revision으로
갱신한다. prompt hash fixture에는 diff가 없어야 한다 — 있으면 중단하고 원인을 찾는다.

- [ ] **Step 4: publish/verify (배포 후, 비운영 먼저)**

```bash
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

Expected: `driftCount=0`. 카탈로그 `GET /v1/characters/han-somin`이 `characterUid`를
반환한다.

- [ ] **Step 5: 승인된 경우 커밋**

권장 메시지: `content: reissue active quests as v3 with ledger uids`

---

### Task 5: 계약 문서와 런북 갱신

**Files:**

- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `docs/runbooks/agent-character-onboarding.md`

- [ ] **Step 1: 카탈로그 계약 문서에 UID 필드 추가**

`platform-api-chat-contract.md`의 카탈로그 응답 예시에 `characterUid`와
`chapters[].chapterUid`를 추가하고, 다음을 명시한다.

- 두 값의 정본은 api-server 원장이며 퀘스트 v3에 기입된 사본을 서빙한다.
- v3 이전 퀘스트에서는 필드가 없다. api-server의 UID 검증 코드가 배포된 뒤에는
  UID 없는 카탈로그로 활성화·재동기화가 거부된다.

- [ ] **Step 2: 온보딩 런북에 단일 경로 확정 반영**

`agent-character-onboarding.md`의 "Git-우선 발행 절차" 절 서두에 다음을 명시한다.

- 신규 캐릭터의 정본 경로는 chat admin API(Draft 반입→검증→승인→발행)다. 순서의
  정본은 backoffice `docs/runbooks/character-onboarding.md`다.
- git `data/` 커밋과 CLI 발행은 기존 다섯 캐릭터의 이력 보존용으로 동결한다.
  Task 4의 v3 재발급이 이 경로의 마지막 발행이다.
- 저작 전에 platform admin에서 `characterUid` 1개와 `chapterUid` 3개를 발급받아
  퀘스트 v3에 기입해야 한다.

- [ ] **Step 3: 문서 테스트 확인**

Run: `uv run pytest -q tests/test_chat_svc_contract_docs.py`
Expected: PASS. 문서 assertion이 있으면 새 계약에 맞게 갱신한다.

- [ ] **Step 4: 승인된 경우 커밋**

권장 메시지: `docs: freeze the git publish path and document catalog uids`

## 완료 조건

- v3 파서가 UID 필수·형식·중복을 강제하고 v1/v2를 계속 읽는다.
- 팩 검증기가 v3를 수용한다.
- 카탈로그가 v3 퀘스트의 UID를 서빙하고 v2에서는 키를 생략한다.
- 활성 퀘스트 5개가 v3 revision으로 발행되고 drift 0이다.
- 챕터·페르소나·프롬프트 revision과 prompt hash가 바뀌지 않았다.
