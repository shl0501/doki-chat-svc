# Hexagonal Alias Removal Cycle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** hex 정렬 프로그램 A~E가 남긴 한 주기 별칭(구 심볼·구 모듈·구 패키지·구 CLI)을 전부 지우고, `split_in_memory.py`를 `in_memory.py`로 승격해 저장소에 정본 이름만 남긴다.

**Architecture:** 각 태스크는 "테스트·문서 호출부를 정본으로 옮긴다 → 별칭 정의/껍데기 모듈을 지운다 → '별칭이 없다'를 테스트로 잠근다" 순서다. 별칭 그룹별로 한 커밋이라 어느 커밋에서 멈춰도 스위트는 초록이다. Task 1의 AST 테스트가 "src 정본 본문은 별칭을 쓰지 않는다"를 먼저 잠그고, 마지막 태스크가 "별칭 모듈·이름이 존재하지 않는다"를 잠근다.

**Tech Stack:** git rm / git mv, 정규식·AST 기반 일괄 치환(파이썬 원라이너), pytest AST 경계 테스트, ruff, uv.

**Spec:** `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` — §4 별칭 규약(3항: "별칭을 지우는 커밋은 다음 사이클"), §16 실행 결과의 **별칭 삭제 목록**이 이 플랜의 요구사항이다.

## Global Constraints

- 공개 HTTP 경로·DTO 키·상태 코드·SSE 이벤트 어휘 불변. DB 스키마·직렬형 불변. Langfuse 원격 prompt/dataset 이름 불변. 콘텐츠 revision 문자열(`first-meeting-dialogue-writer-v1`, `split_prompt_bundle` kind 등) 불변.
- **테스트 파일명 유지**: `tests/test_poc_*.py`, `tests/test_split_*.py`, `tests/test_outbound_internal_*.py`, `tests/test_chat_worker*.py`. 본문 import만 바꾼다.
- **역사 문서 개명 금지**: `docs/superpowers/**`(이 플랜과 스펙 §16 갱신 제외), `docs/evaluations/**`의 옛 이름은 그대로 둔다.
- compose 서비스명 `chat-worker`(배포 어휘)는 유지. 지우는 것은 콘솔 스크립트 `relationship-quest-chat-worker`뿐이다.
- `relationship-quest-poc-api` 콘솔 스크립트는 **이 사이클 범위 밖**(hex 프로그램 이전부터 있던 배포 커맨드 표면, `docs/deployment/chat-svc-docker.md`가 지원 command로 명시). 지우려면 배포 소비자 확인 후 별도 결정.
- 스펙 §7 표 밖 `Split*` 클래스(`SplitOutputValidationIssue/Error`, `SplitOutputInvalidAfterRepair`, `R5SplitGenerationContext`, `SplitCompiledPrompt`/`SplitPromptCompiler`/`SplitPromptKind`, `SplitPromptBundle`)는 별칭이 아니라 정본 이름이므로 **건드리지 않는다**.
- 각 태스크 끝: `uv run ruff check . && uv run pytest -q` 초록(1751 passed 기준선, pg marker는 `RQC_DATABASE_URL` 없이 skip).
- 커밋 메시지는 `.gitmessage` 템플릿(`type(scope)` + `[왜]/[무엇을]/[영향]`), `Refs:` 없음. main 직행(이 저장소 관행).
- 한 태스크가 초록이 된 뒤에만 다음 태스크.

## Key Decisions

1. **`split_in_memory.py → in_memory.py`는 껍데기 없이 옮긴다.** 스펙 §4-2는 모듈 이동에 한 주기 re-export를 두라 하지만, 이 사이클이 바로 그 "다음 사이클"이고 이 파일 하나 때문에 세 번째 사이클을 만드는 것은 규약의 목적(호출부가 깨지지 않게 한 주기 유예)과 맞지 않는다. src 호출부는 2곳, 테스트는 8곳이라 같은 커밋에서 전부 옮긴다.
2. **삭제 순서는 B → C → D → 파일명 승격.** 착지 역순이 아니라 착지 순서다 — 각 그룹은 서로 독립이라 순서는 임의지만, 스펙 §16 목록 순서를 따라 대조하기 쉽게 한다.
3. **"별칭이 없다" 테스트를 남긴다.** 별칭 동일성 테스트를 지우기만 하면 누군가 편의로 별칭을 되살려도 잡히지 않는다. 각 그룹마다 `hasattr`/`find_spec` 부정 단언 하나를 남긴다.

## 별칭 인벤토리 (2026-08-16 `4f4928e` 기준)

| 그룹 | 정의 위치 | src 사용처(정본 본문) | tests 사용처 |
|---|---|---|---|
| B-1 `PocRunStore`, `DEFAULT_POC_USER_ID`, `POC_WRITER_REGISTER`, `POC_ASSESSOR_VOCABULARY`, `POC_MODEL_CONFIGS`, `poc_response_context`, `_poc_response_context`, `PocFinalBarrierTimeout`, `PocGenerationFailure` | `application/run_support.py`, `adapters/http/service.py` | 없음 | 22 파일(`PocRunStore`), 6(`DEFAULT_POC_USER_ID`), 4(`PocGenerationFailure`), 2(`PocFinalBarrierTimeout`), 1(`_poc_response_context`), 1(`POC_*`/`poc_response_context`) |
| B-2 `chat_worker/` 패키지, CLI `relationship-quest-chat-worker` | `src/relationship_quest_chat/chat_worker/{__init__,loop,__main__}.py`, `pyproject.toml` | 없음(assessment_worker 독스트링 언급만) | `test_chat_worker.py`(별칭 테스트), `test_hexagonal_boundaries.py`, `test_legacy_path_retired.py` |
| B-3 `adapters/internal/` 패키지 | `adapters/internal/{__init__,catalog,tts,vod}.py` | 없음(outbound 독스트링 언급만) | `test_outbound_internal_tts.py`, `test_outbound_internal_vod.py`(별칭 테스트), `test_hexagonal_boundaries.py` |
| C-1 `SplitChapterSnapshot`, `SplitChapterRuntime`, `SplitRuntimeViolation`, `application/split_runtime.py` | `domain/chapter/snapshot.py`, `application/chapter_runtime.py`, 껍데기 | 독스트링 1건(snapshot.py) | `test_chapter_snapshot.py`(별칭 테스트) |
| C-2 `SplitRunRepository`, `SplitRepositoryError`, `ports/split_run_repository.py`, `SplitSerdeError`, `adapters/storage/split_serde.py`, `InMemorySplitRunRepository`, `PostgresSplitRunRepository` | `ports/chapter_run_repository.py`, `adapters/storage/chapter_serde.py`, `split_in_memory.py`, `postgres/repository.py`, 껍데기 2 | **`split_in_memory.py`·`postgres/repository.py`가 `SplitRepositoryError`를 import·raise, 독스트링에 `SplitRunRepository`; `run_support.py` 주석** | `test_split_run_repository_contract.py`(별칭 테스트) |
| C-3 `SplitModelPipeline`, `application/split_generation.py`, `domain/split_contracts.py` | `application/chapter_generation.py`, 껍데기 2 | **`chapter_generation.py`가 `domain.split_contracts`를 import** | `test_split_generation.py`(별칭 테스트) |
| D `ports/split_managed_prompt.py` | 껍데기 | 없음 | `test_split_generation.py`(별칭 테스트) |
| 승격 `split_in_memory.py` | `adapters/storage/split_in_memory.py` | `adapters/storage/__init__.py`, `adapters/http/service.py` | 8 파일 |

굵은 글씨 두 건은 C가 정본 본문에 남긴 결함(별칭 이름·껍데기 모듈을 정본이 import)이다. Task 1이 먼저 고친다.

## File map

| 파일 | 이 사이클에서 |
|---|---|
| `tests/test_hexagonal_boundaries.py` | Task 1: `test_src_uses_canonical_names_only` 추가. Task 3·4: 별칭 패키지 스캔 줄 삭제. Task 9: 최종 부재 테스트 |
| `application/run_support.py` | Task 2: `DEFAULT_POC_USER_ID`·`POC_*`·`poc_response_context`·`_poc_response_context` 삭제 |
| `adapters/http/service.py` | Task 2: `PocRunStore`·`Poc*` 재export·`_poc_response_context`·`DEFAULT_POC_USER_ID` 삭제 |
| `chat_worker/` | Task 3: 삭제. `pyproject.toml`에서 구 CLI 삭제 |
| `adapters/internal/` | Task 4: 삭제 |
| `domain/chapter/snapshot.py`, `application/chapter_runtime.py`, `application/split_runtime.py` | Task 5 |
| `ports/chapter_run_repository.py`, `ports/split_run_repository.py`, `adapters/storage/chapter_serde.py`, `adapters/storage/split_serde.py`, `adapters/storage/split_in_memory.py`, `adapters/storage/postgres/repository.py` | Task 1(정본 본문 수정), Task 6(별칭 삭제) |
| `application/chapter_generation.py`, `application/split_generation.py`, `domain/split_contracts.py`, `ports/split_managed_prompt.py` | Task 1(import 수정), Task 7(별칭 삭제) |
| `adapters/storage/split_in_memory.py → in_memory.py` | Task 8 |
| `README.md`, `CLAUDE.md`, `docs/deployment/chat-svc-docker.md`, `docs/deployment/chat-svc-outbound-internal-api.md`, 스펙 §16 | 각 태스크의 라이브 문서 줄 + Task 9 |

---

### Task 1: 정본 본문의 별칭 사용을 먼저 끊고 AST로 잠근다

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/split_in_memory.py` (import 목록, `raise SplitRepositoryError` 6곳, 독스트링 2곳)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py` (import 목록, `raise SplitRepositoryError` 5곳, 독스트링 3곳)
- Modify: `src/relationship_quest_chat/application/chapter_generation.py:46` (`domain.split_contracts` → `domain.chapter_output_contracts`)
- Modify: `src/relationship_quest_chat/application/run_support.py:39` (주석)
- Modify: `src/relationship_quest_chat/domain/chapter/snapshot.py:69` (독스트링 `SplitChapterRuntime.resolve_beat`)
- Test: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Consumes: 정본 이름 `ChapterRepositoryError`(`ports.chapter_run_repository`), `domain.chapter_output_contracts`
- Produces: `tests/test_hexagonal_boundaries.py::test_src_uses_canonical_names_only` — 이후 모든 태스크의 상수 `ALIAS_MODULES`/`ALIAS_NAMES`가 여기 있다

- [ ] **Step 1: AST 테스트를 추가한다 (아직 빨갛다)**

`tests/test_hexagonal_boundaries.py` 끝에:

```python
# hex 별칭 삭제 사이클 — src 정본 본문은 구 이름·구 모듈을 쓰지 않는다. 별칭을 *정의*하는
# 모듈(같은 이름을 Store 문맥으로 한 번 대입)과 re-export 껍데기 모듈만 예외다.
ALIAS_MODULES = {
    "relationship_quest_chat.application.split_runtime",
    "relationship_quest_chat.application.split_generation",
    "relationship_quest_chat.domain.split_contracts",
    "relationship_quest_chat.ports.split_run_repository",
    "relationship_quest_chat.ports.split_managed_prompt",
    "relationship_quest_chat.adapters.storage.split_serde",
    "relationship_quest_chat.chat_worker",
    "relationship_quest_chat.adapters.internal",
}
ALIAS_NAMES = {
    "PocRunStore",
    "DEFAULT_POC_USER_ID",
    "POC_WRITER_REGISTER",
    "POC_ASSESSOR_VOCABULARY",
    "POC_MODEL_CONFIGS",
    "poc_response_context",
    "_poc_response_context",
    "PocFinalBarrierTimeout",
    "PocGenerationFailure",
    "SplitChapterSnapshot",
    "SplitChapterRuntime",
    "SplitRuntimeViolation",
    "SplitRunRepository",
    "SplitRepositoryError",
    "SplitSerdeError",
    "InMemorySplitRunRepository",
    "PostgresSplitRunRepository",
    "SplitModelPipeline",
}
ALIAS_SHIM_FILES = {
    SRC / "application" / "split_runtime.py",
    SRC / "application" / "split_generation.py",
    SRC / "domain" / "split_contracts.py",
    SRC / "ports" / "split_run_repository.py",
    SRC / "ports" / "split_managed_prompt.py",
    SRC / "adapters" / "storage" / "split_serde.py",
}
ALIAS_SHIM_PACKAGES = (SRC / "chat_worker", SRC / "adapters" / "internal")
# service.py는 run_support의 별칭 이름을 import해서 __all__로 재export한다(B의 "한 주기 더").
# Task 2가 지울 때까지 import 이름 검사에서만 예외.
ALIAS_REEXPORT_FILES = {SRC / "adapters" / "http" / "service.py"}


def _is_alias_shim(path: Path) -> bool:
    return path in ALIAS_SHIM_FILES or any(
        pkg in path.parents for pkg in ALIAS_SHIM_PACKAGES
    )


def test_src_uses_canonical_names_only() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if _is_alias_shim(path):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module in ALIAS_MODULES or any(
                    node.module.startswith(m + ".") for m in ALIAS_MODULES
                ):
                    offenders.append(f"{path}: from {node.module}")
                for alias in node.names:
                    if alias.name in ALIAS_NAMES and path not in ALIAS_REEXPORT_FILES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ALIAS_MODULES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Name) and node.id in ALIAS_NAMES:
                # `PocRunStore = RunStore` 같은 별칭 *정의*는 Store 문맥이라 허용(삭제 전까지).
                if isinstance(node.ctx, ast.Store):
                    continue
                offenders.append(f"{path}:{node.lineno}: {node.id}")
    assert offenders == []
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py::test_src_uses_canonical_names_only`
Expected: FAIL. offenders에 `split_in_memory.py`·`postgres/repository.py`의 `SplitRepositoryError` import/raise 11건과 `chapter_generation.py`의 `from relationship_quest_chat.domain.split_contracts` 1건.

- [ ] **Step 3: 정본 본문을 고친다**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
python3 - <<'EOF'
import re
from pathlib import Path
for rel in (
    "src/relationship_quest_chat/adapters/storage/split_in_memory.py",
    "src/relationship_quest_chat/adapters/storage/postgres/repository.py",
):
    p = Path(rel); s = p.read_text()
    s = re.sub(r"\bSplitRepositoryError\b", "ChapterRepositoryError", s)   # import·raise·독스트링
    s = re.sub(r"\bSplitRunRepository\b", "ChapterRunRepository", s)       # 독스트링(1행·283행·1행)
    p.write_text(s)
p = Path("src/relationship_quest_chat/application/chapter_generation.py"); s = p.read_text()
old = "from relationship_quest_chat.domain.split_contracts import (\n"
assert s.count(old) == 1
p.write_text(s.replace(old, "from relationship_quest_chat.domain.chapter_output_contracts import (\n"))
p = Path("src/relationship_quest_chat/application/run_support.py"); s = p.read_text()
assert s.count("# SplitRepositoryError라 ") == 1
p.write_text(s.replace("# SplitRepositoryError라 ", "# ChapterRepositoryError라 "))
p = Path("src/relationship_quest_chat/domain/chapter/snapshot.py"); s = p.read_text()
assert s.count("`SplitChapterRuntime.resolve_beat`") == 1
p.write_text(s.replace("`SplitChapterRuntime.resolve_beat`", "`ChapterRuntime.resolve_beat`"))
print("ok")
EOF
```

`split_in_memory.py`·`postgres/repository.py`의 import 목록은 `ChapterRepositoryError`가 이미 정렬 순서상 다른 자리이므로 `uv run ruff check src --fix`로 isort를 맞춘다.

- [ ] **Step 4: 통과 확인**

Run: `uv run ruff check . --fix && uv run pytest -q tests/test_hexagonal_boundaries.py tests/test_split_run_repository_contract.py tests/test_split_serde.py tests/test_split_generation.py`
Expected: PASS. 이어서 `uv run pytest -q` 전체 초록.

- [ ] **Step 5: 커밋**

```bash
git add src tests
git commit -m "$(cat <<'EOF'
refactor(hex): stop canonical modules from using alias names

[왜]
C가 정본 본문 두 곳에 별칭을 남겼다 — storage adapter가 SplitRepositoryError를
raise하고, chapter_generation이 껍데기 domain.split_contracts를 import한다. 별칭을
지우기 전에 정본이 정본만 쓰게 하고 그것을 AST로 잠근다.

[무엇을]
- split_in_memory / postgres repository: ChapterRepositoryError, 독스트링 ChapterRunRepository
- chapter_generation: domain.chapter_output_contracts 직접 import
- run_support 주석·snapshot 독스트링의 구 이름 정리
- test_src_uses_canonical_names_only: src에서 별칭 모듈 import·별칭 이름 사용 금지
  (별칭 정의 줄과 껍데기 모듈만 예외)

[영향]
동작 불변. 이 테스트의 ALIAS_MODULES/ALIAS_NAMES가 이후 삭제 태스크의 목록이다.
EOF
)"
```

---

### Task 2: B-1 `Poc*` / `POC_*` 심볼 별칭 삭제

**Files:**
- Modify: `tests/*.py` 22+ 파일 (아래 스크립트가 일괄), `tests/chapter_unlock.py`
- Modify: `tests/test_poc_store_facade.py` (별칭 테스트 3개 → 부재 테스트 1개)
- Modify: `tests/test_http_exception_system.py:33-34` (`_FORBIDDEN_ROUTE_EXCEPTIONS`가 정본 예외명을 보게 됨 — 스크립트가 처리)
- Modify: `src/relationship_quest_chat/application/run_support.py` (별칭 6줄 + 주석 삭제)
- Modify: `src/relationship_quest_chat/adapters/http/service.py` (재export 3개·별칭·`__all__` 5항목 삭제)
- Modify: `CLAUDE.md:309` (`PocRunStore` → `RunStore`)

**Interfaces:**
- Consumes: `RunStore`, `DEFAULT_LOCAL_USER_ID`(둘 다 `adapters.http.service`가 계속 export), `AssessmentBarrierTimeout`·`GenerationFailure`(`application.errors`), `response_context`(`application.run_support`)
- Produces: `service.__all__`에서 `DEFAULT_POC_USER_ID`·`PocFinalBarrierTimeout`·`PocGenerationFailure`·`PocRunStore`·`_poc_response_context` 제거

- [ ] **Step 1: 테스트 호출부를 정본으로 옮긴다**

정규식으로 이름을 바꾸고, `adapters.http.service`에서 가져오던 예외·response_context는 AST로 정본 모듈에서 가져오게 import 줄을 다시 쓴다.

```bash
python3 - <<'EOF'
import ast, re
from pathlib import Path

RENAMES = [
    (re.compile(r"\bPocRunStore\b"), "RunStore"),
    (re.compile(r"\bDEFAULT_POC_USER_ID\b"), "DEFAULT_LOCAL_USER_ID"),
    (re.compile(r"\bPocGenerationFailure\b"), "GenerationFailure"),
    (re.compile(r"\bPocFinalBarrierTimeout\b"), "AssessmentBarrierTimeout"),
    (re.compile(r"\b_poc_response_context\b"), "response_context"),
]
SERVICE = "relationship_quest_chat.adapters.http.service"
MOVE = {  # service.py가 더 이상 export하지 않는 이름 → 정본 모듈
    "GenerationFailure": "relationship_quest_chat.application.errors",
    "AssessmentBarrierTimeout": "relationship_quest_chat.application.errors",
    "response_context": "relationship_quest_chat.application.run_support",
}

def fmt(mod, names):
    one = f"from {mod} import {', '.join(names)}\n"
    if len(one) <= 100:
        return one
    return f"from {mod} import (\n" + "".join(f"    {n},\n" for n in names) + ")\n"

def rewrite_imports(src: str) -> str:
    tree = ast.parse(src)
    lines = src.splitlines(keepends=True)
    edits = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ImportFrom) and node.module == SERVICE):
            continue
        keep = [a.name for a in node.names if a.name not in MOVE]
        moved: dict[str, list[str]] = {}
        for a in node.names:
            if a.name in MOVE:
                moved.setdefault(MOVE[a.name], []).append(a.name)
        if not moved:
            continue
        indent = " " * node.col_offset
        text = ""
        if keep:
            text += indent + fmt(SERVICE, keep).replace("\n    ", "\n" + indent + "    ").replace("\n)", "\n" + indent + ")")
        for mod, names in moved.items():
            text += indent + fmt(mod, sorted(names)).replace("\n    ", "\n" + indent + "    ").replace("\n)", "\n" + indent + ")")
        edits.append((node.lineno, node.end_lineno, text))
    for start, end, text in sorted(edits, reverse=True):
        lines[start - 1:end] = [text]
    return "".join(lines)

changed = 0
for path in sorted(Path("tests").rglob("*.py")):
    if path.name == "test_hexagonal_boundaries.py":
        continue  # ALIAS_NAMES 잠금 문자열을 건드리면 안 된다
    s = path.read_text(); orig = s
    for rx, rep in RENAMES:
        s = rx.sub(rep, s)
    if s != orig:
        s = rewrite_imports(s)
        path.write_text(s); changed += 1
print("files:", changed)
EOF
uv run ruff check tests --fix
```

스크립트가 못 잡는 것 하나: `tests/test_poc_live_generation.py`의 세 함수 안 `from ...service import _poc_response_context`는 정규식이 `response_context`로 바꾸고 AST 단계가 `application.run_support`로 옮긴다 — 함수 안 import라 `indent` 처리가 있다. 결과를 눈으로 확인한다:

Run: `grep -n "response_context" tests/test_poc_live_generation.py | head`
Expected: `from relationship_quest_chat.application.run_support import response_context` 3건, `service` import 없음.

- [ ] **Step 2: 별칭 동일성 테스트를 부재 테스트로 바꾼다**

`tests/test_poc_store_facade.py`에서 `test_run_store_alias_is_the_same_class`, `test_local_user_id_alias_matches`, `test_run_support_wire_aliases_match` 세 함수를 지우고 아래를 넣는다.

```python
def test_poc_aliases_are_gone() -> None:
    from relationship_quest_chat.adapters.http import service
    from relationship_quest_chat.application import run_support

    for name in (
        "PocRunStore",
        "DEFAULT_POC_USER_ID",
        "PocFinalBarrierTimeout",
        "PocGenerationFailure",
        "_poc_response_context",
    ):
        assert not hasattr(service, name), name
        assert name not in service.__all__, name
    for name in (
        "DEFAULT_POC_USER_ID",
        "POC_WRITER_REGISTER",
        "POC_ASSESSOR_VOCABULARY",
        "POC_MODEL_CONFIGS",
        "poc_response_context",
        "_poc_response_context",
    ):
        assert not hasattr(run_support, name), name
```

Run: `uv run pytest -q tests/test_poc_store_facade.py::test_poc_aliases_are_gone`
Expected: FAIL (별칭이 아직 있다).

- [ ] **Step 3: 별칭 정의를 지운다**

`src/relationship_quest_chat/application/run_support.py`:

```python
# 지울 줄
DEFAULT_POC_USER_ID = DEFAULT_LOCAL_USER_ID  # one-cycle alias (hex alignment B)

# One-cycle aliases (hex alignment B). New code imports the names above.
POC_WRITER_REGISTER = WRITER_REGISTER
POC_ASSESSOR_VOCABULARY = ASSESSOR_VOCABULARY
POC_MODEL_CONFIGS = MODEL_CONFIGS

# One-cycle aliases (hex alignment B).
poc_response_context = response_context
_poc_response_context = response_context
```

`src/relationship_quest_chat/adapters/http/service.py`:

```python
# 지울 import 두 블록
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout as PocFinalBarrierTimeout,
)
from relationship_quest_chat.application.errors import (
    GenerationFailure as PocGenerationFailure,
)
# run_support import 목록에서 지울 두 이름
    DEFAULT_POC_USER_ID,
    _poc_response_context,
# 지울 별칭
# One-cycle alias (hex alignment B). New code imports `RunStore`.
PocRunStore = RunStore
# __all__에서 지울 항목
    "DEFAULT_POC_USER_ID",
    "PocFinalBarrierTimeout",
    "PocGenerationFailure",
    "PocRunStore",
    "_poc_response_context",
# 모듈 독스트링 마지막 문장
`PocRunStore` is a one-cycle alias (hex alignment B).
```

`CLAUDE.md:309` `- \`PocRunStore\`가 포트를 소비한다` → `- \`RunStore\`가 포트를 소비한다`.

- [ ] **Step 4: 통과 확인**

Run: `uv run ruff check . && uv run pytest -q`
Expected: 전부 PASS. `grep -rn "PocRunStore\|DEFAULT_POC_USER_ID\|POC_WRITER_REGISTER\|PocGenerationFailure\|PocFinalBarrierTimeout\|_poc_response_context" src tests CLAUDE.md README.md` → `tests/test_poc_store_facade.py`의 부재 테스트 문자열과 `tests/test_hexagonal_boundaries.py`의 `ALIAS_NAMES`만 남는다.

- [ ] **Step 5: 커밋**

```bash
git add src tests CLAUDE.md
git commit -m "$(cat <<'EOF'
refactor(http): drop Poc* and POC_* aliases

[왜]
hex B가 남긴 한 주기 별칭의 유예가 끝났다. 정본은 RunStore / DEFAULT_LOCAL_USER_ID /
WRITER_REGISTER / ASSESSOR_VOCABULARY / MODEL_CONFIGS / response_context다.

[무엇을]
- run_support·service에서 Poc*·POC_*·poc_response_context 별칭과 재export 삭제
- 테스트 호출부는 정본 이름으로, 예외는 application.errors에서 직접 import
- test_poc_aliases_are_gone으로 부재를 잠근다

[영향]
공개 HTTP 불변. 외부에서 adapters.http.service의 Poc* 이름을 import하던 코드가 있으면
즉시 ImportError — 저장소 안에는 없다.
EOF
)"
```

---

### Task 3: B-2 `chat_worker` 별칭 패키지·구 CLI 삭제

**Files:**
- Delete: `src/relationship_quest_chat/chat_worker/__init__.py`, `loop.py`, `__main__.py`
- Modify: `pyproject.toml:23` (`relationship-quest-chat-worker` 삭제)
- Modify: `tests/test_chat_worker.py` (`test_assessment_worker_package_exists` → 부재 테스트)
- Modify: `tests/test_hexagonal_boundaries.py:25` (chat_worker 스캔 줄 삭제)
- Modify: `tests/test_legacy_path_retired.py:190` (`PRODUCT`에서 `"chat_worker"` 삭제)
- Modify: `src/relationship_quest_chat/assessment_worker/__init__.py:6`, `__main__.py:10` (별칭 언급 삭제)
- Modify: `README.md:41`, `docs/deployment/chat-svc-docker.md:28`, `CLAUDE.md:306` (별칭 문구 삭제)

**Interfaces:**
- Consumes: `relationship_quest_chat.assessment_worker`(정본), CLI `relationship-quest-assessment-worker`
- Produces: `.venv/bin/relationship-quest-chat-worker` 없음

- [ ] **Step 1: 부재 테스트로 바꾼다**

`tests/test_chat_worker.py`의 `test_assessment_worker_package_exists`를 지우고:

```python
def test_chat_worker_alias_package_is_gone() -> None:
    import importlib.util

    assert importlib.util.find_spec("relationship_quest_chat.chat_worker") is None
    assert importlib.util.find_spec("relationship_quest_chat.assessment_worker.loop") is not None
```

Run: `uv run pytest -q tests/test_chat_worker.py::test_chat_worker_alias_package_is_gone`
Expected: FAIL.

- [ ] **Step 2: 패키지·CLI를 지운다**

```bash
git rm -r -q src/relationship_quest_chat/chat_worker
python3 - <<'EOF'
from pathlib import Path
p = Path("pyproject.toml"); s = p.read_text()
old = 'relationship-quest-chat-worker = "relationship_quest_chat.assessment_worker.__main__:main"\n'
assert s.count(old) == 1; p.write_text(s.replace(old, ""))

p = Path("tests/test_hexagonal_boundaries.py"); s = p.read_text()
old = '''    imported = (
        _imported_modules(SRC / "assessment_worker")
        | _imported_modules(SRC / "chat_worker")  # one-cycle alias package (hex B)
        | _imported_modules(SRC / "chat_generation_worker")
    )
'''
new = '''    imported = _imported_modules(SRC / "assessment_worker") | _imported_modules(
        SRC / "chat_generation_worker"
    )
'''
assert s.count(old) == 1; p.write_text(s.replace(old, new))

p = Path("tests/test_legacy_path_retired.py"); s = p.read_text()
old = '    "chat_worker",  # one-cycle alias package (hex B)\n'
assert s.count(old) == 1; p.write_text(s.replace(old, ""))

p = Path("src/relationship_quest_chat/assessment_worker/__init__.py"); s = p.read_text()
old = '''(또는 콘솔 스크립트 `relationship-quest-assessment-worker`; 구 이름
`relationship-quest-chat-worker` / `relationship_quest_chat.chat_worker`는 한 주기 별칭).
'''
new = '''(또는 콘솔 스크립트 `relationship-quest-assessment-worker`).
'''
assert s.count(old) == 1; p.write_text(s.replace(old, new))

p = Path("src/relationship_quest_chat/assessment_worker/__main__.py"); s = p.read_text()
old = "\n구 콘솔 스크립트 `relationship-quest-chat-worker`는 같은 `main`에 묶인 한 주기 별칭이다.\n"
assert s.count(old) == 1; p.write_text(s.replace(old, "\n"))

p = Path("README.md"); s = p.read_text()
old = "| assessment-worker | `relationship-quest-assessment-worker` (구 `relationship-quest-chat-worker`는 같은 엔트리의 별칭) | `assessment_jobs` outbox |\n"
assert s.count(old) == 1
p.write_text(s.replace(old, "| assessment-worker | `relationship-quest-assessment-worker` | `assessment_jobs` outbox |\n"))

p = Path("docs/deployment/chat-svc-docker.md"); s = p.read_text()
old = "relationship-quest-assessment-worker [--once|--check]   # 구 relationship-quest-chat-worker는 같은 엔트리의 별칭\n"
assert s.count(old) == 1
p.write_text(s.replace(old, "relationship-quest-assessment-worker [--once|--check]\n"))
print("ok")
EOF
uv sync -q
```

`CLAUDE.md` §5의 `assessment_worker` 항목에서 문장 "구 패키지 `chat_worker`와 구 CLI `relationship-quest-chat-worker`는 같은 본문을 가리키는 한 주기 별칭(hex 정렬 Phase B, 2026-08-16)"을 지운다(앞 문장 끝의 `.`까지 정리).

- [ ] **Step 3: 통과 확인**

Run: `test ! -e .venv/bin/relationship-quest-chat-worker && uv run relationship-quest-assessment-worker --help | head -1 && uv run ruff check . && uv run pytest -q`
Expected: 구 스크립트 파일 없음(있으면 `uv sync --reinstall-package relationship-quest-chat` 후 재확인), 새 CLI usage 출력, 전부 PASS.

- [ ] **Step 4: 커밋**

```bash
git add -A src tests pyproject.toml uv.lock README.md CLAUDE.md docs/deployment/chat-svc-docker.md
git commit -m "$(cat <<'EOF'
refactor(worker): drop chat_worker alias package and old CLI

[왜]
hex B의 한 주기 유예가 끝났다. 정본은 assessment_worker 패키지와
relationship-quest-assessment-worker다.

[무엇을]
- chat_worker/ 껍데기 3파일 삭제, pyproject의 relationship-quest-chat-worker 삭제
- 경계·legacy 스캔에서 별칭 패키지 제거, 부재 테스트 추가
- README·docker 문서·assessment_worker 독스트링의 별칭 문구 삭제

[영향]
compose command는 이미 새 CLI(B에서 전환). compose 서비스명 chat-worker는 유지.
구 CLI를 직접 부르는 외부 스크립트가 있으면 깨진다 — 저장소 안에는 없다.
EOF
)"
```

---

### Task 4: B-3 `adapters/internal` 별칭 패키지 삭제

**Files:**
- Delete: `src/relationship_quest_chat/adapters/internal/__init__.py`, `catalog.py`, `tts.py`, `vod.py`
- Modify: `tests/test_hexagonal_boundaries.py` (`DRIVEN_ADAPTERS`, `test_driven_adapters_do_not_import_evaluation` 목록)
- Modify: `tests/test_outbound_internal_tts.py`, `tests/test_outbound_internal_vod.py` (별칭 테스트 → 부재 테스트)
- Modify: `src/relationship_quest_chat/adapters/outbound/__init__.py` (독스트링)
- Modify: `docs/deployment/chat-svc-outbound-internal-api.md:4`

- [ ] **Step 1: 부재 테스트**

`tests/test_outbound_internal_tts.py`의 `test_outbound_alias_is_the_same_class`를 아래로 바꾸고, `tests/test_outbound_internal_vod.py`의 같은 이름 테스트는 지운다.

```python
def test_internal_alias_package_is_gone() -> None:
    import importlib.util

    assert importlib.util.find_spec("relationship_quest_chat.adapters.internal") is None
    assert importlib.util.find_spec("relationship_quest_chat.adapters.outbound.tts") is not None
```

Run: `uv run pytest -q tests/test_outbound_internal_tts.py::test_internal_alias_package_is_gone`
Expected: FAIL.

- [ ] **Step 2: 삭제·갱신**

```bash
git rm -r -q src/relationship_quest_chat/adapters/internal
python3 - <<'EOF'
from pathlib import Path
p = Path("tests/test_hexagonal_boundaries.py"); s = p.read_text()
old = '''# `internal` is the one-cycle alias package of `outbound` (hex B); both stay driven.
DRIVEN_ADAPTERS = ("storage", "llm", "content", "outbound", "internal")
'''
new = '''DRIVEN_ADAPTERS = ("storage", "llm", "content", "outbound")
'''
assert s.count(old) == 1; s = s.replace(old, new)
old = '''    for name in ("http", "storage", "llm", "content", "outbound", "internal"):
'''
new = '''    for name in ("http", "storage", "llm", "content", "outbound"):
'''
assert s.count(old) == 1; s = s.replace(old, new)
p.write_text(s)

p = Path("src/relationship_quest_chat/adapters/outbound/__init__.py")
p.write_text('''"""Outbound HTTP clients (TTS / VOD) the generation worker composes. Inbound routes live
in `adapters.http`."""
''')

p = Path("docs/deployment/chat-svc-outbound-internal-api.md"); s = p.read_text()
old = "**Code catalog:** `src/relationship_quest_chat/adapters/outbound/catalog.py` (`adapters/internal` is a one-cycle alias)\n"
assert s.count(old) == 1
p.write_text(s.replace(old, "**Code catalog:** `src/relationship_quest_chat/adapters/outbound/catalog.py`\n"))
print("ok")
EOF
```

- [ ] **Step 3: 통과 확인**

Run: `uv run ruff check . && uv run pytest -q`
Expected: PASS. `test ! -d src/relationship_quest_chat/adapters/internal`.

- [ ] **Step 4: 커밋**

```bash
git add -A src/relationship_quest_chat/adapters tests docs/deployment/chat-svc-outbound-internal-api.md
git commit -m "$(cat <<'EOF'
refactor(adapters): drop adapters/internal alias package

[왜]
hex B의 한 주기 유예가 끝났다. 정본은 adapters/outbound다.

[무엇을]
- adapters/internal 껍데기 4파일 삭제
- 경계 테스트 driven 목록에서 internal 제거, 부재 테스트 추가
- outbound 독스트링·outbound-internal-api 문서의 별칭 문구 삭제

[영향]
TTS/VOD HTTP 계약 불변. 워커는 이미 outbound를 import한다.
EOF
)"
```

---

### Task 5: C-1 스냅샷·런타임 별칭 삭제

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/snapshot.py` (별칭·`__all__`)
- Modify: `src/relationship_quest_chat/application/chapter_runtime.py` (별칭 3줄·`__all__` 3항목)
- Delete: `src/relationship_quest_chat/application/split_runtime.py`
- Modify: `tests/test_chapter_snapshot.py` (별칭 테스트 2개 → 부재 테스트 1개)
- Modify: `CLAUDE.md:216,218` (별칭 문구)

- [ ] **Step 1: 부재 테스트**

`tests/test_chapter_snapshot.py`에서 `test_chapter_snapshot_alias`, `test_chapter_runtime_alias`를 지우고:

```python
def test_split_runtime_aliases_are_gone() -> None:
    import importlib.util

    from relationship_quest_chat.application import chapter_runtime
    from relationship_quest_chat.domain.chapter import snapshot

    assert importlib.util.find_spec("relationship_quest_chat.application.split_runtime") is None
    for module, names in (
        (snapshot, ("SplitChapterSnapshot",)),
        (chapter_runtime, ("SplitChapterSnapshot", "SplitChapterRuntime", "SplitRuntimeViolation")),
    ):
        for name in names:
            assert not hasattr(module, name), name
            assert name not in module.__all__, name
```

Run: `uv run pytest -q tests/test_chapter_snapshot.py::test_split_runtime_aliases_are_gone`
Expected: FAIL.

- [ ] **Step 2: 삭제**

```bash
git rm -q src/relationship_quest_chat/application/split_runtime.py
python3 - <<'EOF'
from pathlib import Path
p = Path("src/relationship_quest_chat/domain/chapter/snapshot.py"); s = p.read_text()
old = '''# One-cycle alias (hex alignment C). New code imports `ChapterSnapshot`.
SplitChapterSnapshot = ChapterSnapshot

'''
assert s.count(old) == 1; s = s.replace(old, "")
old = '    "SplitChapterSnapshot",\n'
assert s.count(old) == 1; s = s.replace(old, "")
p.write_text(s)

p = Path("src/relationship_quest_chat/application/chapter_runtime.py"); s = p.read_text()
old = '''# One-cycle aliases (hex alignment C). New code imports the Chapter* names.
SplitChapterRuntime = ChapterRuntime
SplitRuntimeViolation = ChapterRuntimeViolation
SplitChapterSnapshot = ChapterSnapshot

'''
assert s.count(old) == 1; s = s.replace(old, "")
for name in ("SplitChapterRuntime", "SplitChapterSnapshot", "SplitRuntimeViolation"):
    old = f'    "{name}",\n'
    assert s.count(old) == 1, name
    s = s.replace(old, "")
p.write_text(s)
print("ok")
EOF
```

`CLAUDE.md` §5: 216행 "구 `split_runtime.py`·`SplitChapterRuntime`은 한 주기 별칭(hex 정렬 Phase C, 2026-08-16)" 문장 삭제, 218행 "`ChapterSnapshot`(별칭 `SplitChapterSnapshot`)" → "`ChapterSnapshot`".

- [ ] **Step 3: 통과 확인**

Run: `uv run ruff check . && uv run pytest -q`
Expected: PASS.

- [ ] **Step 4: 커밋**

```bash
git add -A src tests CLAUDE.md
git commit -m "$(cat <<'EOF'
refactor(runtime): drop SplitChapter* aliases and split_runtime shim

[왜]
hex C의 한 주기 유예가 끝났다. 정본은 ChapterSnapshot / ChapterRuntime /
ChapterRuntimeViolation, 모듈 application.chapter_runtime이다.

[무엇을]
- snapshot.py·chapter_runtime.py의 별칭·__all__ 항목 삭제, split_runtime.py 삭제
- 부재 테스트 추가, CLAUDE.md 별칭 문구 삭제

[영향]
동작 불변. evaluation 러너 파일명(split_chapter_live.py 등)은 정본이라 그대로.
EOF
)"
```

---

### Task 6: C-2 저장소 포트·serde 별칭 삭제

**Files:**
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py` (별칭 2줄·`__all__` 2항목)
- Delete: `src/relationship_quest_chat/ports/split_run_repository.py`
- Modify: `src/relationship_quest_chat/adapters/storage/chapter_serde.py` (`SplitSerdeError` 별칭·`__all__`)
- Delete: `src/relationship_quest_chat/adapters/storage/split_serde.py`
- Modify: `src/relationship_quest_chat/adapters/storage/split_in_memory.py` (`InMemorySplitRunRepository` 별칭·`__all__`)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py` (`PostgresSplitRunRepository` 별칭·`__all__`)
- Modify: `tests/test_split_run_repository_contract.py` (별칭 테스트 → 부재 테스트)
- Modify: `CLAUDE.md:274,277,280` (별칭 문구)

- [ ] **Step 1: 부재 테스트**

`tests/test_split_run_repository_contract.py`의 `test_chapter_run_repository_aliases`를 아래로 바꾼다.

```python
def test_split_repository_aliases_are_gone() -> None:
    import importlib.util

    from relationship_quest_chat.adapters.storage import chapter_serde, split_in_memory
    from relationship_quest_chat.adapters.storage.postgres import repository
    from relationship_quest_chat.ports import chapter_run_repository

    for module_name in (
        "relationship_quest_chat.ports.split_run_repository",
        "relationship_quest_chat.adapters.storage.split_serde",
    ):
        assert importlib.util.find_spec(module_name) is None, module_name
    for module, name in (
        (chapter_run_repository, "SplitRunRepository"),
        (chapter_run_repository, "SplitRepositoryError"),
        (chapter_serde, "SplitSerdeError"),
        (split_in_memory, "InMemorySplitRunRepository"),
        (repository, "PostgresSplitRunRepository"),
    ):
        assert not hasattr(module, name), name
        assert name not in module.__all__, name
```

Run: `uv run pytest -q tests/test_split_run_repository_contract.py::test_split_repository_aliases_are_gone`
Expected: FAIL.

- [ ] **Step 2: 삭제**

```bash
git rm -q src/relationship_quest_chat/ports/split_run_repository.py src/relationship_quest_chat/adapters/storage/split_serde.py
python3 - <<'EOF'
from pathlib import Path
def drop(rel, blocks, all_names):
    p = Path(rel); s = p.read_text()
    for b in blocks:
        assert s.count(b) == 1, (rel, b[:40]); s = s.replace(b, "")
    for n in all_names:
        old = f'    "{n}",\n'; assert s.count(old) == 1, (rel, n); s = s.replace(old, "")
    p.write_text(s)

drop("src/relationship_quest_chat/ports/chapter_run_repository.py",
     ['''# One-cycle aliases (hex alignment C). New code imports the Chapter* names.
SplitRepositoryError = ChapterRepositoryError
SplitRunRepository = ChapterRunRepository

'''], ["SplitRepositoryError", "SplitRunRepository"])
drop("src/relationship_quest_chat/adapters/storage/chapter_serde.py",
     ['''# One-cycle alias (hex alignment C).
SplitSerdeError = ChapterSerdeError

'''], ["SplitSerdeError"])
drop("src/relationship_quest_chat/adapters/storage/split_in_memory.py",
     ['''# One-cycle alias (hex alignment C).
InMemorySplitRunRepository = InMemoryChapterRunRepository

'''], [])
drop("src/relationship_quest_chat/adapters/storage/postgres/repository.py",
     ['''# One-cycle alias (hex alignment C).
PostgresSplitRunRepository = PostgresChapterRunRepository

'''], [])
# 두 adapter의 __all__은 한 줄 리스트라 별도 처리
p = Path("src/relationship_quest_chat/adapters/storage/split_in_memory.py"); s = p.read_text()
old = '__all__ = ["InMemoryChapterRunRepository", "InMemorySplitRunRepository"]\n'
assert s.count(old) == 1; p.write_text(s.replace(old, '__all__ = ["InMemoryChapterRunRepository"]\n'))
p = Path("src/relationship_quest_chat/adapters/storage/postgres/repository.py"); s = p.read_text()
old = '__all__ = ["PostgresChapterRunRepository", "PostgresSplitRunRepository"]\n'
assert s.count(old) == 1; p.write_text(s.replace(old, '__all__ = ["PostgresChapterRunRepository"]\n'))
print("ok")
EOF
```

`CLAUDE.md` §5: 274행 "(구 `split_run_repository.py`는 별칭)", 277행 "(구 `split_serde.py`는 별칭)", 280행 "(별칭 `InMemorySplitRunRepository`)" 세 괄호를 지운다.

- [ ] **Step 3: 통과 확인**

Run: `uv run ruff check . && uv run pytest -q`
Expected: PASS.

- [ ] **Step 4: 커밋**

```bash
git add -A src tests CLAUDE.md
git commit -m "$(cat <<'EOF'
refactor(ports): drop SplitRunRepository and serde aliases

[왜]
hex C의 한 주기 유예가 끝났다. 정본은 ChapterRunRepository / ChapterRepositoryError /
ChapterSerdeError / InMemoryChapterRunRepository / PostgresChapterRunRepository다.

[무엇을]
- 별칭 5개와 __all__ 항목 삭제, split_run_repository.py·split_serde.py 껍데기 삭제
- 부재 테스트 추가, CLAUDE.md 별칭 문구 삭제

[영향]
DB 스키마·직렬형·예외 HTTP 매핑 불변.
EOF
)"
```

---

### Task 7: C-3·D generation·output contracts·managed_prompt 별칭 삭제

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_generation.py` (`SplitModelPipeline` 별칭·`__all__`)
- Delete: `src/relationship_quest_chat/application/split_generation.py`, `src/relationship_quest_chat/domain/split_contracts.py`, `src/relationship_quest_chat/ports/split_managed_prompt.py`
- Modify: `tests/test_split_generation.py` (`test_chapter_generation_aliases`, `test_managed_prompt_port_alias` → 부재 테스트)
- Modify: `CLAUDE.md:221,227,295` (별칭 문구)

- [ ] **Step 1: 부재 테스트**

`tests/test_split_generation.py`에서 두 별칭 테스트를 지우고:

```python
def test_generation_aliases_are_gone() -> None:
    import importlib.util

    from relationship_quest_chat.application import chapter_generation

    for module_name in (
        "relationship_quest_chat.application.split_generation",
        "relationship_quest_chat.domain.split_contracts",
        "relationship_quest_chat.ports.split_managed_prompt",
    ):
        assert importlib.util.find_spec(module_name) is None, module_name
    assert not hasattr(chapter_generation, "SplitModelPipeline")
    assert "SplitModelPipeline" not in chapter_generation.__all__
```

Run: `uv run pytest -q tests/test_split_generation.py::test_generation_aliases_are_gone`
Expected: FAIL.

- [ ] **Step 2: 삭제**

```bash
git rm -q src/relationship_quest_chat/application/split_generation.py src/relationship_quest_chat/domain/split_contracts.py src/relationship_quest_chat/ports/split_managed_prompt.py
python3 - <<'EOF'
from pathlib import Path
p = Path("src/relationship_quest_chat/application/chapter_generation.py"); s = p.read_text()
old = '''# One-cycle alias (hex alignment C). New code imports `ChapterModelPipeline`.
SplitModelPipeline = ChapterModelPipeline

'''
assert s.count(old) == 1; s = s.replace(old, "")
old = '    "SplitModelPipeline",\n'
assert s.count(old) == 1; s = s.replace(old, "")
p.write_text(s); print("ok")
EOF
```

`CLAUDE.md` §5: 221행 "(구 `split_generation.py`는 별칭)", 227행 "(구 `split_contracts.py`는 별칭)", 295행 "(구 `split_managed_prompt.py`는 별칭)" 세 괄호를 지운다.

- [ ] **Step 3: 통과 확인**

Run: `uv run ruff check . && uv run pytest -q`
Expected: PASS.

- [ ] **Step 4: 커밋**

```bash
git add -A src tests CLAUDE.md
git commit -m "$(cat <<'EOF'
refactor(generation): drop split_generation, split_contracts, split_managed_prompt shims

[왜]
hex C·D의 한 주기 유예가 끝났다. 정본은 application.chapter_generation(ChapterModelPipeline),
domain.chapter_output_contracts, ports.managed_prompt다.

[무엇을]
- SplitModelPipeline 별칭과 껍데기 모듈 3개 삭제
- 부재 테스트 추가, CLAUDE.md 별칭 문구 삭제

[영향]
provider JSON Schema·schemaVersion 값 불변.
EOF
)"
```

---

### Task 8: `split_in_memory.py → in_memory.py` 승격

**Files:**
- Rename: `src/relationship_quest_chat/adapters/storage/split_in_memory.py` → `in_memory.py`
- Modify: `src/relationship_quest_chat/adapters/storage/__init__.py`, `src/relationship_quest_chat/adapters/http/service.py` (import 경로)
- Modify: `tests/test_poc_store_persistence.py`, `tests/test_poc_identity_idempotency.py`, `tests/test_poc_journey.py`, `tests/test_chat_generation_worker.py`, `tests/test_chat_worker.py`, `tests/test_split_run_repository_contract.py`, `tests/test_poc_live_generation.py`, `tests/test_application_services.py` (import 경로)
- Modify: `CLAUDE.md:279-281`

**Interfaces:**
- Produces: `relationship_quest_chat.adapters.storage.in_memory.InMemoryChapterRunRepository` (클래스명 불변). `legacy/in_memory.py`(`InMemoryCoreRunRepository`)와는 패키지가 다르다.

- [ ] **Step 1: 부재/존재 테스트**

`tests/test_split_run_repository_contract.py`의 `test_split_repository_aliases_are_gone`(Task 6) 안 `find_spec` 목록에 한 줄을 더한다:

```python
        "relationship_quest_chat.adapters.storage.split_in_memory",
```

그리고 같은 테스트 마지막에:

```python
    assert (
        importlib.util.find_spec("relationship_quest_chat.adapters.storage.in_memory") is not None
    )
```

Run: `uv run pytest -q tests/test_split_run_repository_contract.py::test_split_repository_aliases_are_gone`
Expected: FAIL.

- [ ] **Step 2: 이동·import 갱신**

```bash
git mv src/relationship_quest_chat/adapters/storage/split_in_memory.py src/relationship_quest_chat/adapters/storage/in_memory.py
python3 - <<'EOF'
import re
from pathlib import Path
rx = re.compile(r"relationship_quest_chat\.adapters\.storage\.split_in_memory\b")
n = 0
for root in ("src", "tests"):
    for p in Path(root).rglob("*.py"):
        s = p.read_text(); t = rx.sub("relationship_quest_chat.adapters.storage.in_memory", s)
        if t != s: p.write_text(t); n += 1
print("files:", n)   # 기대 10 (src 2 + tests 8)
p = Path("tests/test_split_run_repository_contract.py"); s = p.read_text()
old = "    from relationship_quest_chat.adapters.storage import chapter_serde, split_in_memory\n"
assert s.count(old) == 1
s = s.replace(old, "    from relationship_quest_chat.adapters.storage import chapter_serde, in_memory\n")
s = s.replace("        (split_in_memory, \"InMemorySplitRunRepository\"),\n", "        (in_memory, \"InMemorySplitRunRepository\"),\n")
p.write_text(s)
EOF
uv run ruff check src tests --fix
```

`CLAUDE.md` §5 279~281행을 아래로 바꾼다.

```markdown
- `src/relationship_quest_chat/adapters/storage/in_memory.py`
  - `InMemoryChapterRunRepository` — 직렬형 행으로 저장하는 기본 adapter, 도커 없는 기본
    스위트가 serde를 관통한다(결합형 `InMemoryCoreRunRepository`는 `legacy/in_memory.py`)
```

- [ ] **Step 3: 통과 확인**

Run: `uv run ruff check . && uv run pytest -q && grep -rn "split_in_memory" src tests CLAUDE.md README.md || echo "(no residual)"`
Expected: PASS, 잔여 없음(`tests/test_split_run_repository_contract.py`의 부재 문자열만).

- [ ] **Step 4: 커밋**

```bash
git add -A src tests CLAUDE.md
git commit -m "$(cat <<'EOF'
refactor(storage): promote split_in_memory to in_memory

[왜]
D가 결합형 in_memory.py를 legacy/로 옮겨 이름이 비었다. 현행 chapter in-memory adapter가
split_ 접두사 없는 파일명을 가져간다(스펙 §16 마지막 항목).

[무엇을]
- adapters/storage/split_in_memory.py → in_memory.py(git mv). 클래스명 불변
- src 2곳·tests 8곳 import 갱신. 껍데기는 두지 않는다(별칭 삭제 사이클 안이라)
- 부재/존재 테스트, CLAUDE.md 갱신

[영향]
동작 불변. legacy/in_memory.py(InMemoryCoreRunRepository)와 패키지가 달라 충돌 없음.
EOF
)"
```

---

### Task 9: 사이클 게이트와 문서 마감

**Files:**
- Modify: `tests/test_hexagonal_boundaries.py` (Task 1 테스트의 껍데기 예외 제거 + 최종 부재 테스트)
- Modify: `CLAUDE.md` §8 hex 문단, 스펙 §16
- Modify: `README.md`(별칭 문구 잔여 확인)

- [ ] **Step 1: 껍데기 예외를 없애고 최종 부재 테스트를 추가한다**

Task 1의 `_is_alias_shim`·`ALIAS_SHIM_FILES`·`ALIAS_SHIM_PACKAGES`·`ALIAS_REEXPORT_FILES`를 지우고 `test_src_uses_canonical_names_only`에서 `if _is_alias_shim(path): continue`, `and path not in ALIAS_REEXPORT_FILES`, Store 문맥 예외(`if isinstance(node.ctx, ast.Store): continue`)를 뺀다 — 이제 별칭 정의 자체가 없어야 한다. 그리고:

```python
def test_alias_modules_and_packages_are_gone() -> None:
    import importlib.util

    for module_name in sorted(ALIAS_MODULES | {"relationship_quest_chat.adapters.storage.split_in_memory"}):
        assert importlib.util.find_spec(module_name) is None, module_name
    for path in (
        SRC / "chat_worker",
        SRC / "adapters" / "internal",
        SRC / "application" / "split_runtime.py",
        SRC / "application" / "split_generation.py",
        SRC / "domain" / "split_contracts.py",
        SRC / "ports" / "split_run_repository.py",
        SRC / "ports" / "split_managed_prompt.py",
        SRC / "adapters" / "storage" / "split_serde.py",
        SRC / "adapters" / "storage" / "split_in_memory.py",
    ):
        assert not path.exists(), path
```

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py`
Expected: PASS(Task 2~8이 끝났으므로).

- [ ] **Step 2: 전체 게이트**

Run: `uv run ruff check . && uv run pytest -q`
Expected: 전부 PASS.

Run: `grep -rn "one-cycle\|한 주기 별칭\|hex alignment [BCD]" src tests README.md CLAUDE.md docs/deployment | grep -v "test_hexagonal_boundaries.py"`
Expected: 매치 없음(있으면 문구를 정리한다 — 코드 주석의 역사 언급은 지우고, 문서는 현재형으로).

Run: `grep -rn "relationship-quest-chat-worker\|adapters/internal\|chat_worker\b" README.md CLAUDE.md docs/deployment apps/poc-web/README.md compose.yaml compose.local.yaml docker`
Expected: compose 서비스명 `chat-worker`(허용)와 `docker compose up -d chat-api chat-worker …` 문구만.

- [ ] **Step 3: 스펙 §16·CLAUDE.md §8 마감**

`docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16 끝의 "다음 사이클(별칭 삭제) 목록: …" 문단 앞에 한 줄:

```markdown
**별칭 삭제 사이클 완료(실행일 YYYY-MM-DD, 플랜 `docs/superpowers/plans/2026-08-16-hexagonal-alias-removal.md`, 커밋 첫 해시…끝 해시).** 아래 목록은 그때 지운 것이다.
```

실행일과 두 해시는 `git log --oneline`에서 읽어 실제 값으로 적는다.

`CLAUDE.md` §8 "hex 패키지·이름 정렬" 문단의 "**구 이름은 전부 한 주기 별칭으로 남아 있다** — 삭제는 다음 사이클(§16 목록)이며 같은 사이클에서 `split_in_memory.py → in_memory.py` 승격을 한다." 문장을 "**구 이름·껍데기 모듈은 전부 삭제됐다**(별칭 삭제 사이클, 실행일 YYYY-MM-DD) — `tests/test_hexagonal_boundaries.py::test_alias_modules_and_packages_are_gone`·`test_src_uses_canonical_names_only`가 재도입을 막는다."로 바꾼다.

- [ ] **Step 4: 커밋**

```bash
git add tests/test_hexagonal_boundaries.py CLAUDE.md docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md README.md
git commit -m "$(cat <<'EOF'
test(hex): lock alias removal and close the cycle

[왜]
별칭·껍데기가 전부 사라졌으니 재도입을 막는 잠금이 필요하고, 스펙 §16과 CLAUDE.md가
"별칭 남아 있음"을 말하고 있다.

[무엇을]
- test_src_uses_canonical_names_only에서 껍데기·Store 예외 제거
- test_alias_modules_and_packages_are_gone 추가
- 스펙 §16·CLAUDE.md §8 마감 문구

[영향]
테스트·문서만.
EOF
)"
```

---

## 제외 (이 사이클에서 하지 않는 것)

- `relationship-quest-poc-api` 콘솔 스크립트(`pyproject.toml:21`, `docs/deployment/chat-svc-docker.md:27`) — hex 프로그램 이전 배포 표면. 지우려면 배포 소비자 확인 후 별도 커밋.
- 스펙 §7 표 밖 `Split*` 정본 이름들(`SplitPromptCompiler` 등)의 개명 — 별칭이 아니다. 하려면 새 스펙.
- evaluation 러너 파일명(`split_chapter_live.py` 등)·테스트 파일명 — 스펙 Key Decision 6·8.
- `run_support.py`의 밑줄 별칭(`_history_from_turns` 등) — "옮긴 메서드 본문의 지역명 유지"용이며 hex 프로그램의 별칭 규약 대상이 아니다.
- `docs/evaluations/**`·`docs/superpowers/**` 역사 문서의 옛 이름.
