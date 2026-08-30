# chat-svc 내부 콘텐츠 제어 API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** chat-svc의 공개 앱에 `/internal/content/v1` 내부 콘텐츠 제어 API(head·validate·publish·reconcile)를 추가해서, 분리될 admin 프로젝트가 콘텐츠 검증·발행을 원격으로 수행할 수 있게 한다.

**Architecture:** 기존 admin 패키지의 검증 시퀀스(`application/admin/artifacts.py`)와 발행 게이트웨이(`adapters/content/admin_publication.py`)를 admin 의존이 없는 `application/content_control/` 패키지로 이동·재포장하고, 그 위에 전용 토큰으로 인증되는 얇은 FastAPI 라우터를 얹는다. 발행 직렬화(advisory lock + expectedReleaseId)는 기존 발행기 안에 그대로 있고, 이 작업은 그 앞의 호출 경로만 HTTP로 노출한다. 이 계획은 순수 추가다: 기존 admin 코드는 건드리지 않으며, 그 제거는 Plan 3이 담당한다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, PostgreSQL, pytest (`uv run pytest`), ruff.

**Spec:** `docs/superpowers/specs/2026-08-30-admin-control-plane-extraction-design.md` (§5, §7.1이 이 계획의 범위다)

## Global Constraints

- 저장소 루트: `/Users/johnhuh619/projects/relationship-quest-chat`. 모든 명령은 여기서 실행한다.
- 테스트 실행: `uv run pytest <파일>::<테스트> -v`. PostgreSQL 테스트(`pytestmark = pytest.mark.pg`)는 로컬 compose postgres(RQC_DATABASE_URL 설정)가 필요하며, 없으면 자동 skip된다.
- lint: 커밋 전 `uv run ruff check .` 통과.
- 에러 봉투는 `{"error": {"code", "message", "metadata"}}` 형태다(admin_app과 동일, 공개 앱의 `{"detail": ...}`와 다름에 주의).
- 새 라우트의 JSON은 camelCase이고 요청 unknown 필드는 422로 거부한다(`extra="forbid"`).
- 응답·로그에 콘텐츠 본문(페르소나·프롬프트·시나리오 원문)을 싣지 않는다. 식별자·다이제스트·머신 코드만 허용된다.
- 새 환경 변수: `RQC_CONTENT_CONTROL_TOKEN`. `RQC_INTERNAL_AUTH_TOKEN`과 값이 같으면 SettingsError. 미설정이면 라우터를 마운트하지 않는다(fail-closed).
- 기존 admin 코드(`application/admin/`, `admin_app.py` 등)는 이 계획에서 수정·삭제하지 않는다. 이동 대상 코드는 **복사**해 가고 원본은 남긴다(Plan 3에서 제거).
- 커밋 메시지는 저장소 관례를 따른다: `feat(scope): ...`, `test(scope): ...` 형태의 소문자 영어.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `src/relationship_quest_chat/application/content_control/errors.py` (신규) | 내부 API 전용 bounded 에러 타입 5종 |
| `src/relationship_quest_chat/application/content_control/validation.py` (신규) | 아티팩트 실체화→트리 검증→closure 해석 시퀀스 (artifacts.py의 이식) |
| `src/relationship_quest_chat/application/content_control/service.py` (신규) | head/validate/publish/reconcile 4개 유스케이스 |
| `src/relationship_quest_chat/adapters/http/content_control_app.py` (신규) | APIRouter, 토큰 인증, 요청/응답 모델, 에러 핸들러 |
| `src/relationship_quest_chat/adapters/http/app.py` (수정) | 라우터 조건부 마운트 |
| `src/relationship_quest_chat/config.py` (수정) | `content_control_token` 설정 |
| `tests/test_content_control_service.py` (신규) | 유스케이스 단위 테스트 (fake gateway/store) |
| `tests/test_content_control_api.py` (신규) | HTTP 계약 테스트 (인증·봉투·필드) |
| `tests/test_content_control_pg.py` (신규) | PostgreSQL 통합: publish/reconcile 실동작 |

`adapters/content/admin_publication.py`의 `PostgresContentPublicationGateway`와 `adapters/content/artifact_store.py`의 `FileContentArtifactStore`는 admin 패키지에 의존하지 않으므로 이동 없이 그대로 재사용한다.

---

### Task 1: content_control 에러 타입과 검증 시퀀스

**Files:**
- Create: `src/relationship_quest_chat/application/content_control/__init__.py`
- Create: `src/relationship_quest_chat/application/content_control/errors.py`
- Create: `src/relationship_quest_chat/application/content_control/validation.py`
- Test: `tests/test_content_control_service.py`

**Interfaces:**
- Consumes: `ContentArtifactStore`(ports/content_artifact.py), `load_data_tree`/`validate_tree`(content_cli/loader.py), `resolve_character_pack`/`active_shared_prompt_frame_revision`(domain/content/character_pack.py), `ContentDefinitionSource`(ports/content_registry.py)
- Produces: `ContentControlError`(base, `.code: str`, `.metadata: Mapping`), 하위 타입 `ContentControlAuthFailed`/`ContentControlConflict`/`ContentControlInputInvalid`/`ContentPackInvalid`/`ContentControlDependencyUnavailable`; `ArtifactValidation`(dataclass: `data_dir: Path`, `artifact_sha256: str`, `loaded_tree: LoadedTree`, `closure: CharacterPackClosure`); `ArtifactValidator.validate(reference, expected_sha256, quest_revision)` 컨텍스트 매니저

이 태스크는 `application/admin/artifacts.py`(132줄)와 `application/admin/errors.py`의 필요 부분을 admin 의존 없이 이식한다. 원본 파일은 수정하지 않는다.

- [ ] **Step 1: 에러 모듈을 작성한다**

`src/relationship_quest_chat/application/content_control/__init__.py`는 빈 파일로 만든다. `errors.py`:

```python
"""Bounded failures for the internal content-control API."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

SafeMetadataValue = str | int | bool | None

_MACHINE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_BOUNDED_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

_METADATA_KEYS_BY_CODE: dict[str, frozenset[str]] = {
    "CONTENT_RELEASE_HEAD_CONFLICT": frozenset({"expectedReleaseId", "currentReleaseId"}),
    "ARTIFACT_DIGEST_MISMATCH": frozenset({"expectedArtifactSha256", "currentArtifactSha256"}),
    "CHARACTER_PACK_INVALID": frozenset({"contract", "revision"}),
}


def _validate_metadata_value(key: str, value: SafeMetadataValue) -> None:
    if value is not None and type(value) not in (str, int, bool):
        raise TypeError("content-control error metadata values must be scalar")
    if key in {"expectedReleaseId", "currentReleaseId"}:
        if value is None and key == "currentReleaseId":
            return
        if not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None:
            raise ValueError(f"invalid content-control error metadata: {key}")
        return
    if key in {"expectedArtifactSha256", "currentArtifactSha256"}:
        if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
            raise ValueError(f"invalid content-control error metadata: {key}")
        return
    if key in {"contract", "revision"} and (
        not isinstance(value, str) or _BOUNDED_IDENTIFIER.fullmatch(value) is None
    ):
        raise ValueError(f"invalid content-control error metadata: {key}")


def _validated_metadata(
    code: str,
    metadata: Mapping[str, SafeMetadataValue] | None,
) -> Mapping[str, SafeMetadataValue]:
    copied = dict(metadata or {})
    allowed = _METADATA_KEYS_BY_CODE.get(code, frozenset())
    if copied.keys() - allowed:
        raise ValueError(f"content-control error metadata keys are not allowed for {code}")
    for key, value in copied.items():
        _validate_metadata_value(key, value)
    return MappingProxyType(copied)


class ContentControlError(Exception):
    safe_summary = "content control operation failed"

    def __init__(
        self,
        *,
        code: str,
        metadata: Mapping[str, SafeMetadataValue] | None = None,
    ) -> None:
        if _MACHINE_CODE.fullmatch(code) is None:
            raise ValueError("content-control error code must be a valid machine code")
        self.code = code
        self.metadata = _validated_metadata(code, metadata)
        super().__init__(f"{code}: {self.safe_summary}")


class ContentControlAuthFailed(ContentControlError):
    safe_summary = "content control authentication failed"


class ContentControlConflict(ContentControlError):
    safe_summary = "content control conflict"


class ContentControlInputInvalid(ContentControlError):
    safe_summary = "content control input invalid"


class ContentPackInvalid(ContentControlError):
    safe_summary = "character pack invalid"


class ContentControlDependencyUnavailable(ContentControlError):
    safe_summary = "content control dependency unavailable"


__all__ = [
    "ContentControlAuthFailed",
    "ContentControlConflict",
    "ContentControlDependencyUnavailable",
    "ContentControlError",
    "ContentControlInputInvalid",
    "ContentPackInvalid",
    "SafeMetadataValue",
]
```

- [ ] **Step 2: 실패하는 검증 시퀀스 테스트를 작성한다**

`tests/test_content_control_service.py` 시작부:

```python
from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.content_control.errors import (
    ContentControlConflict,
    ContentPackInvalid,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from tests.support.content_artifacts import write_complete_character_artifact


def test_validator_yields_closure_for_a_complete_artifact(tmp_path: Path) -> None:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )

    with validator.validate(
        reference=f"artifact://{artifact.archive_path.name}",
        expected_sha256=artifact.artifact_sha256,
        quest_revision=artifact.ids.quest_revision,
    ) as validated:
        assert validated.artifact_sha256 == artifact.artifact_sha256
        assert validated.closure.quest_revision == artifact.ids.quest_revision
        assert validated.data_dir.is_dir()


def test_validator_rejects_a_digest_mismatch_as_conflict(tmp_path: Path) -> None:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )

    with pytest.raises(ContentControlConflict) as raised:
        with validator.validate(
            reference=f"artifact://{artifact.archive_path.name}",
            expected_sha256="0" * 64,
            quest_revision=artifact.ids.quest_revision,
        ):
            raise AssertionError("digest mismatch must not yield")
    assert raised.value.code == "ARTIFACT_DIGEST_MISMATCH"
    assert raised.value.metadata["expectedArtifactSha256"] == "0" * 64


def test_validator_rejects_an_unknown_quest_revision_as_pack_invalid(tmp_path: Path) -> None:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )

    with pytest.raises(ContentPackInvalid) as raised:
        with validator.validate(
            reference=f"artifact://{artifact.archive_path.name}",
            expected_sha256=artifact.artifact_sha256,
            quest_revision="missing-quest-r1",
        ):
            raise AssertionError("invalid pack must not yield")
    assert raised.value.code == "CHARACTER_PACK_INVALID"
    assert raised.value.metadata["revision"] == "missing-quest-r1"
```

- [ ] **Step 3: 테스트가 실패하는 것을 확인한다**

Run: `uv run pytest tests/test_content_control_service.py -v`
Expected: FAIL — `ModuleNotFoundError: ... application.content_control.validation`

- [ ] **Step 4: validation.py를 작성한다**

`application/admin/artifacts.py`의 시퀀스를 이식하되 에러 타입만 content_control의 것으로 바꾼다:

```python
"""Deterministic validation of one immutable Character Pack artifact."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore

from relationship_quest_chat.application.content_control.errors import (
    ContentControlConflict,
    ContentControlDependencyUnavailable,
    ContentControlError,
    ContentControlInputInvalid,
    ContentPackInvalid,
)
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    LoadedTree,
    load_data_tree,
    validate_tree,
)
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackClosure,
    CharacterPackValidationError,
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)
from relationship_quest_chat.ports.content_artifact import ContentArtifactStore
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)

ContentSourceFactory = Callable[[Path], ContentDefinitionSource]


@dataclass(frozen=True, slots=True)
class ArtifactValidation:
    data_dir: Path
    artifact_sha256: str
    loaded_tree: LoadedTree
    closure: CharacterPackClosure


class ArtifactValidator:
    """Run the existing content-tree and Character Pack sequence exactly once."""

    def __init__(
        self,
        artifact_store: ContentArtifactStore,
        *,
        source_factory: ContentSourceFactory,
        materialization_gate: BoundedSemaphore | None = None,
    ) -> None:
        self._artifact_store = artifact_store
        self._source_factory = source_factory
        self._materialization_gate = materialization_gate or BoundedSemaphore(1)

    @contextmanager
    def validate(
        self,
        *,
        reference: str,
        expected_sha256: str,
        quest_revision: str,
    ) -> Iterator[ArtifactValidation]:
        with self._materialization_gate, ExitStack() as stack:
            try:
                artifact = stack.enter_context(
                    self._artifact_store.materialize(
                        reference,
                        expected_sha256=expected_sha256,
                    )
                )
            except ContentControlError:
                raise
            except ValueError as exc:
                expected = getattr(exc, "expected_sha256", None)
                current = getattr(exc, "current_sha256", None)
                if isinstance(expected, str) and isinstance(current, str):
                    raise ContentControlConflict(
                        code="ARTIFACT_DIGEST_MISMATCH",
                        metadata={
                            "expectedArtifactSha256": expected,
                            "currentArtifactSha256": current,
                        },
                    ) from None
                raise ContentControlInputInvalid(code="CONTENT_INPUT_INVALID") from None
            except OSError:
                raise ContentControlDependencyUnavailable(
                    code="CONTENT_DEPENDENCY_UNAVAILABLE"
                ) from None

            try:
                tree = load_data_tree(artifact.data_dir)
                validate_tree(tree)
            except (ContentLoadError, ValueError):
                raise ContentPackInvalid(
                    code="CHARACTER_PACK_INVALID",
                    metadata={"contract": "content-tree", "revision": quest_revision},
                ) from None
            except OSError:
                raise ContentControlDependencyUnavailable(
                    code="CONTENT_DEPENDENCY_UNAVAILABLE"
                ) from None

            try:
                source = self._source_factory(artifact.data_dir)
                frame = active_shared_prompt_frame_revision(source)
                closure = resolve_character_pack(source, quest_revision, frame)
            except (ContentSourceError, CharacterPackValidationError, ValueError):
                raise ContentPackInvalid(
                    code="CHARACTER_PACK_INVALID",
                    metadata={
                        "contract": "character-pack-closure-v1",
                        "revision": quest_revision,
                    },
                ) from None
            except OSError:
                raise ContentControlDependencyUnavailable(
                    code="CONTENT_DEPENDENCY_UNAVAILABLE"
                ) from None

            yield ArtifactValidation(
                data_dir=artifact.data_dir,
                artifact_sha256=artifact.artifact_sha256,
                loaded_tree=tree,
                closure=closure,
            )


__all__ = ["ArtifactValidation", "ArtifactValidator", "ContentSourceFactory"]
```

- [ ] **Step 5: 테스트가 통과하는 것을 확인한다**

Run: `uv run pytest tests/test_content_control_service.py -v`
Expected: PASS (3 tests)

- [ ] **Step 6: 커밋한다**

```bash
git add src/relationship_quest_chat/application/content_control tests/test_content_control_service.py
git commit -m "feat(content-control): add artifact validation sequence without admin dependency"
```
git add src/relationship_quest_chat/application/content_control tests/test_content_control_service.py
git commit -m "feat(content-control): add artifact validation sequence without admin dependency"
```

### Task 2: content_control 유스케이스 서비스

**Files:**
- Create: `src/relationship_quest_chat/application/content_control/service.py`
- Test: `tests/test_content_control_service.py` (추가)

**Interfaces:**
- Consumes: Task 1의 `ArtifactValidator`·`ArtifactValidation`·에러 타입; `ContentPublicationGateway`(ports/content_publication.py: `current_head() -> str | None`, `publish(*, data_dir, expected_release_id) -> PublicationResult`, `verify(*, data_dir) -> tuple[VerificationFinding, ...]`, `reconcile_successor(*, loaded_tree, expected_release_id) -> ReconciledRelease | None`, `PublicationHeadConflict`)
- Produces: `ContentControlService`와 결과 dataclass들. Task 3의 라우터가 이 시그니처를 그대로 쓴다:
  - `ContentControlService(validator: ArtifactValidator, gateway: ContentPublicationGateway)`
  - `head() -> str | None`
  - `validate(*, artifact_uri: str, artifact_sha256: str, quest_revision: str) -> ValidateResult` — `ValidateResult(closure_digest: str, closure_report: dict[str, object])`
  - `publish(*, artifact_uri: str, artifact_sha256: str, quest_revision: str, expected_release_id: str) -> PublishResult` — `PublishResult(target_release_id: str, verify_status: str, error_code: str | None)`; `verify_status`는 `"PASSED"` 또는 `"FAILED"`, 실패 시 `error_code="CONTENT_VERIFY_FAILED"`
  - `reconcile(*, artifact_uri: str, artifact_sha256: str, quest_revision: str, expected_release_id: str) -> ReconcileResult` — `ReconcileResult(outcome: str, target_release_id: str | None, verify_status: str | None, current_release_id: str | None)`; `outcome`은 spec §5.3의 5종

- [ ] **Step 1: 실패하는 서비스 테스트를 작성한다**

`tests/test_content_control_service.py`에 추가한다. 원격 판정 5종을 fake gateway로 고정한다:

```python
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
    PublishResult,
    ReconcileResult,
    ValidateResult,
)
from relationship_quest_chat.ports.content_publication import (
    PublicationHeadConflict,
    PublicationResult,
    ReconciledRelease,
    VerificationFinding,
)

RELEASE_A = f"release-{'a' * 32}"
RELEASE_B = f"release-{'b' * 32}"


class FakeGateway:
    def __init__(self) -> None:
        self.head_value: str | None = RELEASE_A
        self.publish_result: PublicationResult | Exception = PublicationResult(
            release_id=RELEASE_B
        )
        self.verify_findings: tuple[VerificationFinding, ...] = ()
        self.reconciled: ReconciledRelease | None = None
        self.publish_calls: list[dict[str, object]] = []

    def current_head(self) -> str | None:
        return self.head_value

    def publish(self, *, data_dir, expected_release_id):
        self.publish_calls.append(
            {"data_dir": data_dir, "expected_release_id": expected_release_id}
        )
        if isinstance(self.publish_result, Exception):
            raise self.publish_result
        return self.publish_result

    def verify(self, *, data_dir):
        return self.verify_findings

    def reconcile_successor(self, *, loaded_tree, expected_release_id):
        return self.reconciled


def _service(tmp_path: Path, gateway: FakeGateway) -> tuple[ContentControlService, object]:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )
    return ContentControlService(validator, gateway), artifact


def _args(artifact) -> dict[str, str]:
    return {
        "artifact_uri": f"artifact://{artifact.archive_path.name}",
        "artifact_sha256": artifact.artifact_sha256,
        "quest_revision": artifact.ids.quest_revision,
    }


def test_validate_returns_the_closure_report(tmp_path: Path) -> None:
    service, artifact = _service(tmp_path, FakeGateway())

    result = service.validate(**_args(artifact))

    assert isinstance(result, ValidateResult)
    assert result.closure_report["closureDigest"] == result.closure_digest
    assert result.closure_report["questRevision"] == artifact.ids.quest_revision


def test_publish_passes_the_exact_expected_release_id(tmp_path: Path) -> None:
    gateway = FakeGateway()
    service, artifact = _service(tmp_path, gateway)

    result = service.publish(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == PublishResult(
        target_release_id=RELEASE_B, verify_status="PASSED", error_code=None
    )
    assert gateway.publish_calls[0]["expected_release_id"] == RELEASE_A


def test_publish_reports_verify_failure_without_hiding_the_release(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.verify_findings = (
        VerificationFinding(kind="quest", key="k1", reason="hash_mismatch"),
    )
    service, artifact = _service(tmp_path, gateway)

    result = service.publish(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == PublishResult(
        target_release_id=RELEASE_B,
        verify_status="FAILED",
        error_code="CONTENT_VERIFY_FAILED",
    )


def test_publish_translates_a_head_conflict(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.publish_result = PublicationHeadConflict(
        expected_release_id=RELEASE_A, current_release_id=RELEASE_B
    )
    service, artifact = _service(tmp_path, gateway)

    with pytest.raises(ContentControlConflict) as raised:
        service.publish(**_args(artifact), expected_release_id=RELEASE_A)
    assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert raised.value.metadata["expectedReleaseId"] == RELEASE_A
    assert raised.value.metadata["currentReleaseId"] == RELEASE_B


def test_reconcile_head_unchanged(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = RELEASE_A
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="HEAD_UNCHANGED",
        target_release_id=None,
        verify_status=None,
        current_release_id=RELEASE_A,
    )


def test_reconcile_successor_current_runs_verify(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = RELEASE_B
    gateway.reconciled = ReconciledRelease(release_id=RELEASE_B, is_current=True)
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="SUCCESSOR_CURRENT",
        target_release_id=RELEASE_B,
        verify_status="PASSED",
        current_release_id=RELEASE_B,
    )


def test_reconcile_successor_superseded_does_not_verify(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = f"release-{'c' * 32}"
    gateway.reconciled = ReconciledRelease(release_id=RELEASE_B, is_current=False)
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="SUCCESSOR_SUPERSEDED",
        target_release_id=RELEASE_B,
        verify_status=None,
        current_release_id=f"release-{'c' * 32}",
    )


def test_reconcile_no_safe_successor(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = f"release-{'c' * 32}"
    gateway.reconciled = None
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="NO_SAFE_SUCCESSOR",
        target_release_id=None,
        verify_status=None,
        current_release_id=f"release-{'c' * 32}",
    )
```

주의: `SUCCESSOR_MISMATCH`와 `NO_SAFE_SUCCESSOR`는 게이트웨이 반환값만으로는 구별할 수 없다(`reconcile_successor`가 둘 다 `None`을 돌려준다). 서비스는 이 경우 `NO_SAFE_SUCCESSOR`로 판정하고, admin 쪽 처리(§5.3)는 두 판정 모두 `CONFLICT` 확정이므로 구별 상실이 동작 차이를 만들지 않는다. spec §5.3의 `SUCCESSOR_MISMATCH` 행은 이 판정에 흡수된다.

- [ ] **Step 2: 테스트가 실패하는 것을 확인한다**

Run: `uv run pytest tests/test_content_control_service.py -v`
Expected: FAIL — `ImportError: cannot import name 'ContentControlService'`

- [ ] **Step 3: service.py를 작성한다**

```python
"""Use cases behind the internal content-control API."""

from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.application.content_control.errors import (
    ContentControlConflict,
)
from relationship_quest_chat.application.content_control.validation import (
    ArtifactValidator,
)
from relationship_quest_chat.ports.content_publication import (
    ContentPublicationGateway,
    PublicationHeadConflict,
)

OUTCOME_HEAD_UNCHANGED = "HEAD_UNCHANGED"
OUTCOME_SUCCESSOR_CURRENT = "SUCCESSOR_CURRENT"
OUTCOME_SUCCESSOR_SUPERSEDED = "SUCCESSOR_SUPERSEDED"
OUTCOME_NO_SAFE_SUCCESSOR = "NO_SAFE_SUCCESSOR"

VERIFY_PASSED = "PASSED"
VERIFY_FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class ValidateResult:
    closure_digest: str
    closure_report: dict[str, object]


@dataclass(frozen=True, slots=True)
class PublishResult:
    target_release_id: str
    verify_status: str
    error_code: str | None


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    outcome: str
    target_release_id: str | None
    verify_status: str | None
    current_release_id: str | None


class ContentControlService:
    def __init__(
        self,
        validator: ArtifactValidator,
        gateway: ContentPublicationGateway,
    ) -> None:
        self._validator = validator
        self._gateway = gateway

    def head(self) -> str | None:
        return self._gateway.current_head()

    def validate(
        self,
        *,
        artifact_uri: str,
        artifact_sha256: str,
        quest_revision: str,
    ) -> ValidateResult:
        with self._validator.validate(
            reference=artifact_uri,
            expected_sha256=artifact_sha256,
            quest_revision=quest_revision,
        ) as validated:
            return ValidateResult(
                closure_digest=validated.closure.closure_digest,
                closure_report=validated.closure.as_dict(),
            )

    def publish(
        self,
        *,
        artifact_uri: str,
        artifact_sha256: str,
        quest_revision: str,
        expected_release_id: str,
    ) -> PublishResult:
        with self._validator.validate(
            reference=artifact_uri,
            expected_sha256=artifact_sha256,
            quest_revision=quest_revision,
        ) as validated:
            try:
                published = self._gateway.publish(
                    data_dir=validated.data_dir,
                    expected_release_id=expected_release_id,
                )
            except PublicationHeadConflict as conflict:
                raise ContentControlConflict(
                    code="CONTENT_RELEASE_HEAD_CONFLICT",
                    metadata={
                        "expectedReleaseId": conflict.expected_release_id,
                        "currentReleaseId": conflict.current_release_id,
                    },
                ) from None
            findings = self._gateway.verify(data_dir=validated.data_dir)
            return PublishResult(
                target_release_id=published.release_id,
                verify_status=VERIFY_FAILED if findings else VERIFY_PASSED,
                error_code="CONTENT_VERIFY_FAILED" if findings else None,
            )

    def reconcile(
        self,
        *,
        artifact_uri: str,
        artifact_sha256: str,
        quest_revision: str,
        expected_release_id: str,
    ) -> ReconcileResult:
        with self._validator.validate(
            reference=artifact_uri,
            expected_sha256=artifact_sha256,
            quest_revision=quest_revision,
        ) as validated:
            head = self._gateway.current_head()
            if head == expected_release_id:
                return ReconcileResult(
                    outcome=OUTCOME_HEAD_UNCHANGED,
                    target_release_id=None,
                    verify_status=None,
                    current_release_id=head,
                )
            reconciled = self._gateway.reconcile_successor(
                loaded_tree=validated.loaded_tree,
                expected_release_id=expected_release_id,
            )
            if reconciled is None:
                return ReconcileResult(
                    outcome=OUTCOME_NO_SAFE_SUCCESSOR,
                    target_release_id=None,
                    verify_status=None,
                    current_release_id=head,
                )
            if not reconciled.is_current:
                return ReconcileResult(
                    outcome=OUTCOME_SUCCESSOR_SUPERSEDED,
                    target_release_id=reconciled.release_id,
                    verify_status=None,
                    current_release_id=head,
                )
            findings = self._gateway.verify(data_dir=validated.data_dir)
            return ReconcileResult(
                outcome=OUTCOME_SUCCESSOR_CURRENT,
                target_release_id=reconciled.release_id,
                verify_status=VERIFY_FAILED if findings else VERIFY_PASSED,
                current_release_id=head,
            )


__all__ = [
    "ContentControlService",
    "OUTCOME_HEAD_UNCHANGED",
    "OUTCOME_NO_SAFE_SUCCESSOR",
    "OUTCOME_SUCCESSOR_CURRENT",
    "OUTCOME_SUCCESSOR_SUPERSEDED",
    "PublishResult",
    "ReconcileResult",
    "ValidateResult",
    "VERIFY_FAILED",
    "VERIFY_PASSED",
]
```

- [ ] **Step 4: 테스트가 통과하는 것을 확인한다**

Run: `uv run pytest tests/test_content_control_service.py -v`
Expected: PASS (11 tests)

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/application/content_control/service.py tests/test_content_control_service.py
git commit -m "feat(content-control): add head/validate/publish/reconcile use cases"
```
git add src/relationship_quest_chat/application/content_control/service.py tests/test_content_control_service.py
git commit -m "feat(content-control): add head/validate/publish/reconcile use cases"
```

### Task 3: HTTP 라우터, 토큰 인증, config

**Files:**
- Create: `src/relationship_quest_chat/adapters/http/content_control_app.py`
- Modify: `src/relationship_quest_chat/config.py` (RuntimeSettings에 `content_control_token` 추가)
- Modify: `src/relationship_quest_chat/adapters/http/app.py` (라우터 조건부 마운트)
- Test: `tests/test_content_control_api.py`

**Interfaces:**
- Consumes: Task 2의 `ContentControlService`·결과 dataclass·에러 타입
- Produces: `create_content_control_router(service: ContentControlService, auth_token: str) -> APIRouter` (prefix `/internal/content/v1`); `RuntimeSettings.content_control_token: str | None` (환경 변수 `RQC_CONTENT_CONTROL_TOKEN`)

주의: 공개 앱의 미들웨어(`_platform_identity_and_request_id`)는 `/internal/operations` 외 경로에 사용자 인증을 걸므로, `/internal/content/` 경로는 미들웨어의 인증 대상에서 제외하고 라우터 자체 의존성이 전담하게 한다.

- [ ] **Step 1: config에 실패하는 테스트를 추가한다**

`tests/test_runtime_config.py`에 추가:

```python
def test_content_control_token_must_differ_from_internal_token() -> None:
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env(
            {
                "RQC_INTERNAL_AUTH_TOKEN": "same-token",
                "RQC_CONTENT_CONTROL_TOKEN": "same-token",
            }
        )


def test_content_control_token_is_optional_and_parsed() -> None:
    settings = RuntimeSettings.from_env({"RQC_CONTENT_CONTROL_TOKEN": "cc-token"})
    assert settings.content_control_token == "cc-token"
    assert RuntimeSettings.from_env({}).content_control_token is None
```

(기존 파일의 import 형태를 따른다. `RuntimeSettings`·`SettingsError`·`pytest`가 이미 import되어 있으면 그대로 쓴다.)

- [ ] **Step 2: 테스트가 실패하는 것을 확인한다**

Run: `uv run pytest tests/test_runtime_config.py -k content_control -v`
Expected: FAIL — `content_control_token` 속성 없음 (frozen dataclass라 AttributeError 또는 TypeError)

- [ ] **Step 3: config.py를 수정한다**

`RuntimeSettings` dataclass 필드 목록에서 `internal_auth_token: str | None` 다음 줄에 추가:

```python
    content_control_token: str | None
```

`from_env`의 `internal_auth_token=...` 다음에 추가:

```python
            content_control_token=_optional(env, "RQC_CONTENT_CONTROL_TOKEN"),
```

`from_env` 말미의 검증 블록(`if settings.inline_db_max_concurrency ...` 앞)에 추가:

```python
        if (
            settings.content_control_token is not None
            and settings.content_control_token == settings.internal_auth_token
        ):
            raise SettingsError(
                "RQC_CONTENT_CONTROL_TOKEN and RQC_INTERNAL_AUTH_TOKEN must differ"
            )
```

- [ ] **Step 4: config 테스트가 통과하는 것을 확인한다**

Run: `uv run pytest tests/test_runtime_config.py -v`
Expected: PASS (기존 테스트 포함 전체)

- [ ] **Step 5: 실패하는 HTTP 계약 테스트를 작성한다**

`tests/test_content_control_api.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.content_control_app import (
    create_content_control_router,
)
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from relationship_quest_chat.ports.content_publication import (
    PublicationHeadConflict,
    PublicationResult,
)
from tests.support.content_artifacts import write_complete_character_artifact

TOKEN = "content-control-test-token"
RELEASE_A = f"release-{'a' * 32}"
RELEASE_B = f"release-{'b' * 32}"


class FakeGateway:
    def __init__(self) -> None:
        self.head_value: str | None = RELEASE_A
        self.publish_result: PublicationResult | Exception = PublicationResult(
            release_id=RELEASE_B
        )

    def current_head(self):
        return self.head_value

    def publish(self, *, data_dir, expected_release_id):
        if isinstance(self.publish_result, Exception):
            raise self.publish_result
        return self.publish_result

    def verify(self, *, data_dir):
        return ()

    def reconcile_successor(self, *, loaded_tree, expected_release_id):
        return None


@pytest.fixture()
def harness(tmp_path: Path):
    artifact = write_complete_character_artifact(tmp_path)
    gateway = FakeGateway()
    service = ContentControlService(
        ArtifactValidator(
            FileContentArtifactStore(artifact.archive_path.parent),
            source_factory=FileContentSource,
        ),
        gateway,
    )
    app = FastAPI()
    app.include_router(create_content_control_router(service, TOKEN))
    return TestClient(app), artifact, gateway


def _body(artifact) -> dict[str, str]:
    return {
        "artifactUri": f"artifact://{artifact.archive_path.name}",
        "artifactSha256": artifact.artifact_sha256,
        "questRevision": artifact.ids.quest_revision,
    }


def test_missing_token_is_401_with_the_error_envelope(harness) -> None:
    client, _artifact, _gateway = harness
    response = client.get("/internal/content/v1/head")
    assert response.status_code == 401
    payload = response.json()
    assert payload["error"]["code"] == "CONTENT_CONTROL_AUTHENTICATION_FAILED"
    assert "metadata" not in payload["error"]


def test_wrong_token_is_401(harness) -> None:
    client, _artifact, _gateway = harness
    response = client.get(
        "/internal/content/v1/head",
        headers={"X-RQC-Content-Control-Token": "wrong"},
    )
    assert response.status_code == 401


def test_head_returns_the_current_release(harness) -> None:
    client, _artifact, _gateway = harness
    response = client.get(
        "/internal/content/v1/head",
        headers={"X-RQC-Content-Control-Token": TOKEN},
    )
    assert response.status_code == 200
    assert response.json() == {"releaseId": RELEASE_A}


def test_validate_returns_the_closure_report(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/validate",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["closureDigest"] == payload["closureReport"]["closureDigest"]
    assert payload["closureReport"]["questRevision"] == artifact.ids.quest_revision


def test_validate_rejects_unknown_fields(harness) -> None:
    client, artifact, _gateway = harness
    body = _body(artifact) | {"unexpected": "x"}
    response = client.post(
        "/internal/content/v1/validate",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=body,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONTENT_INPUT_INVALID"


def test_publish_succeeds_and_reports_verify(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/publish",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": RELEASE_A},
    )
    assert response.status_code == 200
    assert response.json() == {
        "targetReleaseId": RELEASE_B,
        "verifyStatus": "PASSED",
        "errorCode": None,
    }


def test_publish_head_conflict_is_409_with_bounded_metadata(harness) -> None:
    client, artifact, gateway = harness
    gateway.publish_result = PublicationHeadConflict(
        expected_release_id=RELEASE_A, current_release_id=RELEASE_B
    )
    response = client.post(
        "/internal/content/v1/publish",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": RELEASE_A},
    )
    assert response.status_code == 409
    payload = response.json()
    assert payload["error"]["code"] == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert payload["error"]["metadata"] == {
        "expectedReleaseId": RELEASE_A,
        "currentReleaseId": RELEASE_B,
    }


def test_publish_requires_a_release_id_pattern(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/publish",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": "not-a-release"},
    )
    assert response.status_code == 422


def test_reconcile_reports_head_unchanged(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/reconcile",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": RELEASE_A},
    )
    assert response.status_code == 200
    assert response.json() == {
        "outcome": "HEAD_UNCHANGED",
        "targetReleaseId": None,
        "verifyStatus": None,
        "currentReleaseId": RELEASE_A,
    }


def test_digest_mismatch_is_409(harness) -> None:
    client, artifact, _gateway = harness
    body = _body(artifact) | {"artifactSha256": "0" * 64}
    response = client.post(
        "/internal/content/v1/validate",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=body,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ARTIFACT_DIGEST_MISMATCH"
```

- [ ] **Step 6: 테스트가 실패하는 것을 확인한다**

Run: `uv run pytest tests/test_content_control_api.py -v`
Expected: FAIL — `ModuleNotFoundError: ... adapters.http.content_control_app`

- [ ] **Step 7: content_control_app.py를 작성한다**

```python
"""Private content-control router mounted by the chat-svc HTTP app."""

from __future__ import annotations

import hmac
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from relationship_quest_chat.application.content_control.errors import (
    ContentControlAuthFailed,
    ContentControlConflict,
    ContentControlError,
    ContentControlInputInvalid,
    ContentPackInvalid,
)
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
)

_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def _status_for(error: ContentControlError) -> int:
    if isinstance(error, ContentControlAuthFailed):
        return 401
    if isinstance(error, ContentControlConflict):
        return 409
    if isinstance(error, ContentControlInputInvalid | ContentPackInvalid):
        return 422
    return 503


def error_response(error: ContentControlError) -> JSONResponse:
    body: dict[str, object] = {"code": error.code, "message": error.safe_summary}
    if error.metadata:
        body["metadata"] = dict(error.metadata)
    return JSONResponse(status_code=_status_for(error), content={"error": body})


class ArtifactBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifactUri: str = Field(min_length=1, max_length=512)
    artifactSha256: str
    questRevision: str

    @field_validator("artifactSha256")
    @classmethod
    def _sha(cls, value: str) -> str:
        if _SHA256.fullmatch(value) is None:
            raise ValueError("artifactSha256 must be a lowercase sha-256 hex digest")
        return value

    @field_validator("questRevision")
    @classmethod
    def _revision(cls, value: str) -> str:
        if _IDENTIFIER.fullmatch(value) is None:
            raise ValueError("questRevision must be a bounded identifier")
        return value


class PublishBody(ArtifactBody):
    expectedReleaseId: str

    @field_validator("expectedReleaseId")
    @classmethod
    def _release(cls, value: str) -> str:
        if _RELEASE_ID.fullmatch(value) is None:
            raise ValueError("expectedReleaseId must match release-<32 hex>")
        return value


def create_content_control_router(
    service: ContentControlService,
    auth_token: str,
) -> APIRouter:
    def _authenticate(request: Request) -> None:
        supplied = request.headers.get("X-RQC-Content-Control-Token")
        if supplied is None or not hmac.compare_digest(
            supplied.encode("utf-8"), auth_token.encode("utf-8")
        ):
            raise ContentControlAuthFailed(code="CONTENT_CONTROL_AUTHENTICATION_FAILED")

    router = APIRouter(
        prefix="/internal/content/v1",
        dependencies=[Depends(_authenticate)],
    )

    @router.get("/head")
    def head() -> dict[str, str | None]:
        return {"releaseId": service.head()}

    @router.post("/validate")
    def validate(body: ArtifactBody) -> dict[str, object]:
        result = service.validate(
            artifact_uri=body.artifactUri,
            artifact_sha256=body.artifactSha256,
            quest_revision=body.questRevision,
        )
        return {
            "closureDigest": result.closure_digest,
            "closureReport": result.closure_report,
        }

    @router.post("/publish")
    def publish(body: PublishBody) -> dict[str, object]:
        result = service.publish(
            artifact_uri=body.artifactUri,
            artifact_sha256=body.artifactSha256,
            quest_revision=body.questRevision,
            expected_release_id=body.expectedReleaseId,
        )
        return {
            "targetReleaseId": result.target_release_id,
            "verifyStatus": result.verify_status,
            "errorCode": result.error_code,
        }

    @router.post("/reconcile")
    def reconcile(body: PublishBody) -> dict[str, object]:
        result = service.reconcile(
            artifact_uri=body.artifactUri,
            artifact_sha256=body.artifactSha256,
            quest_revision=body.questRevision,
            expected_release_id=body.expectedReleaseId,
        )
        return {
            "outcome": result.outcome,
            "targetReleaseId": result.target_release_id,
            "verifyStatus": result.verify_status,
            "currentReleaseId": result.current_release_id,
        }

    return router


__all__ = ["create_content_control_router", "error_response"]
```

테스트 harness가 만드는 단독 `FastAPI()` 앱에는 핸들러 등록이 필요하므로, router를 include한 직후 다음 두 핸들러를 함께 등록하는 헬퍼가 필요하다. `create_content_control_router` 아래에 추가하고 테스트 harness와 Step 9의 app.py 마운트가 함께 쓴다:

```python
def register_content_control(app, service: ContentControlService, auth_token: str) -> None:
    """Mount the router and its error handlers on a FastAPI app."""
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError

    assert isinstance(app, FastAPI)
    app.include_router(create_content_control_router(service, auth_token))

    @app.exception_handler(ContentControlError)
    async def _handle(_request: Request, error: ContentControlError) -> JSONResponse:
        return error_response(error)
```

422 unknown-field의 `CONTENT_INPUT_INVALID` 봉투는 RequestValidationError 핸들러가 필요하다. 그러나 공개 앱에는 이미 전역 RequestValidationError 처리가 없고 FastAPI 기본 422가 나가므로, 라우터 경로에 한정해 봉투를 강제한다. `register_content_control` 안에 다음을 추가한다:

```python
    previous = app.exception_handlers.get(RequestValidationError)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, error: RequestValidationError):
        if request.url.path.startswith("/internal/content/v1"):
            return error_response(
                ContentControlInputInvalid(code="CONTENT_INPUT_INVALID")
            )
        if previous is not None:
            return await previous(request, error)
        from fastapi.exception_handlers import request_validation_exception_handler

        return await request_validation_exception_handler(request, error)
```

harness의 `app.include_router(...)` 호출은 `register_content_control(app, service, TOKEN)`으로 바꾼다(테스트 코드의 해당 줄만 수정).

- [ ] **Step 8: HTTP 계약 테스트가 통과하는 것을 확인한다**

Run: `uv run pytest tests/test_content_control_api.py -v`
Expected: PASS (10 tests)

- [ ] **Step 9: 공개 앱에 조건부 마운트를 추가한다**

`adapters/http/app.py`에서 `register_exception_handlers(app)` 호출(140행 부근) 뒤에 추가한다:

```python
def _mount_content_control(target: FastAPI) -> None:
    """Mount the private content-control API only when its token is configured."""
    settings = RuntimeSettings.from_env()
    token = settings.content_control_token
    if token is None:
        return
    if settings.content_database_url is None or settings.content_artifact_root is None:
        raise RuntimeError(
            "RQC_CONTENT_DATABASE_URL and RQC_CONTENT_ARTIFACT_ROOT are required "
            "when RQC_CONTENT_CONTROL_TOKEN is set"
        )
    from relationship_quest_chat.adapters.content.admin_publication import (
        PostgresContentPublicationGateway,
    )
    from relationship_quest_chat.adapters.content.artifact_store import (
        FileContentArtifactStore,
    )
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.adapters.http.content_control_app import (
        register_content_control,
    )
    from relationship_quest_chat.adapters.storage.postgres.engine import (
        build_postgres_engine,
    )
    from relationship_quest_chat.application.content_control.service import (
        ContentControlService,
    )
    from relationship_quest_chat.application.content_control.validation import (
        ArtifactValidator,
    )

    engine = build_postgres_engine(settings, role="content")
    service = ContentControlService(
        ArtifactValidator(
            FileContentArtifactStore(settings.content_artifact_root),
            source_factory=FileContentSource,
        ),
        PostgresContentPublicationGateway(engine),
    )
    register_content_control(target, service, token)


_mount_content_control(app)
```

미들웨어 `_platform_identity_and_request_id`의 인증 분기도 수정한다. `elif request.url.path not in {...}` 조건에 `/internal/content/` prefix 제외를 추가한다:

```python
    elif not request.url.path.startswith("/internal/content/") and request.url.path not in {
        "/live",
        "/ready",
        "/health",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }:
```

- [ ] **Step 10: fail-closed 마운트 테스트를 추가한다**

`tests/test_content_control_api.py`에 추가:

```python
def test_public_app_does_not_mount_content_control_without_the_token(monkeypatch) -> None:
    monkeypatch.delenv("RQC_CONTENT_CONTROL_TOKEN", raising=False)
    import importlib

    from relationship_quest_chat.adapters.http import app as app_module

    importlib.reload(app_module)
    paths = {route.path for route in app_module.app.routes}
    assert not any(path.startswith("/internal/content/") for path in paths)
```

(reload는 모듈 전역 `app`을 재구성한다. 이 테스트를 파일 마지막에 두어 다른 테스트의 fixture와 간섭하지 않게 한다.)

- [ ] **Step 11: 전체 비-pg 테스트와 lint를 확인한다**

Run: `uv run pytest tests/test_content_control_api.py tests/test_content_control_service.py tests/test_runtime_config.py -v && uv run ruff check .`
Expected: PASS / no lint errors

- [ ] **Step 12: 커밋한다**

```bash
git add src/relationship_quest_chat/adapters/http/content_control_app.py src/relationship_quest_chat/adapters/http/app.py src/relationship_quest_chat/config.py tests/test_content_control_api.py tests/test_runtime_config.py
git commit -m "feat(content-control): expose the private content-control API behind a dedicated token"
```

### Task 4: PostgreSQL 통합 테스트와 배포 배선

**Files:**
- Test: `tests/test_content_control_pg.py` (신규)
- Modify: `compose.yaml` (chat-api 서비스에 아티팩트 마운트·토큰 환경 변수)
- Modify: `docs/deployment/chat-svc-docker.md` (내부 API 절 추가)

**Interfaces:**
- Consumes: Task 3까지의 전체; `pg_content_clean` fixture(tests/conftest.py); `materialize_character_pack_template`·`TemplateCharacterIds`(tests/support/character_pack_template.py); `content_state`(tests/test_content_publish_expected_head.py); `write_data_archive`(tests/support/content_artifacts.py)
- Produces: 실 DB 위에서 publish 직렬화·reconcile 판정이 보존됨을 증명하는 테스트. Plan 2의 admin 리허설이 이 배선(compose 환경 변수)을 전제한다.

- [ ] **Step 1: 실패하는 PostgreSQL 통합 테스트를 작성한다**

`tests/test_content_control_pg.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.admin_publication import (
    PostgresContentPublicationGateway,
)
from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.content_control_app import (
    register_content_control,
)
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from relationship_quest_chat.content_cli.publish import publish
from tests.support.character_pack_template import (
    DATA,
    TemplateCharacterIds,
    materialize_character_pack_template,
)
from tests.support.content_artifacts import write_data_archive
from tests.test_content_publish_expected_head import content_state

pytestmark = pytest.mark.pg

TOKEN = "content-control-pg-token"

CC_CHARACTER_IDS = TemplateCharacterIds(
    character_id="fixture-cc-api-character",
    persona_revision="fixture-cc-api-persona-r1",
    quest_revision="fixture-cc-api-quest-r1",
    chapter_ids=(
        "FIXTURE_CC_FIRST_MEETING",
        "FIXTURE_CC_FIRST_DATE",
        "FIXTURE_CC_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-cc-first-meeting-profile-r1",
        "fixture-cc-first-date-profile-r1",
        "fixture-cc-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-cc-first-meeting-definition-r1",
        "fixture-cc-first-date-definition-r1",
        "fixture-cc-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-cc-first-meeting-asset-r1",
        "fixture-cc-first-date-asset-r1",
        "fixture-cc-some-date-asset-r1",
    ),
)


@pytest.fixture()
def cc(pg_content_clean, tmp_path: Path):
    data_dir = materialize_character_pack_template(tmp_path / "authored", ids=CC_CHARACTER_IDS)
    archive_path = tmp_path / "artifacts" / "cc-pack.tar"
    digest = write_data_archive(archive_path, data_dir)
    service = ContentControlService(
        ArtifactValidator(
            FileContentArtifactStore(archive_path.parent),
            source_factory=FileContentSource,
        ),
        PostgresContentPublicationGateway(pg_content_clean),
    )
    app = FastAPI()
    register_content_control(app, service, TOKEN)
    body = {
        "artifactUri": f"artifact://{archive_path.name}",
        "artifactSha256": digest,
        "questRevision": CC_CHARACTER_IDS.quest_revision,
    }
    return TestClient(app), body, pg_content_clean


def _headers() -> dict[str, str]:
    return {"X-RQC-Content-Control-Token": TOKEN}


def test_head_publish_and_reconcile_round_trip(cc) -> None:
    client, body, engine = cc
    genesis = publish(data_dir=DATA, engine=engine)

    head = client.get("/internal/content/v1/head", headers=_headers())
    assert head.json() == {"releaseId": genesis.release_id}

    published = client.post(
        "/internal/content/v1/publish",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )
    assert published.status_code == 200, published.text
    payload = published.json()
    assert payload["verifyStatus"] == "PASSED"
    target = payload["targetReleaseId"]

    reconciled = client.post(
        "/internal/content/v1/reconcile",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )
    assert reconciled.status_code == 200
    assert reconciled.json() == {
        "outcome": "SUCCESSOR_CURRENT",
        "targetReleaseId": target,
        "verifyStatus": "PASSED",
        "currentReleaseId": target,
    }


def test_stale_expected_head_conflicts_and_changes_nothing(cc) -> None:
    client, body, engine = cc
    genesis = publish(data_dir=DATA, engine=engine)
    first = client.post(
        "/internal/content/v1/publish",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )
    assert first.status_code == 200
    before = content_state(engine)

    stale = client.post(
        "/internal/content/v1/publish",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert content_state(engine) == before


def test_reconcile_head_unchanged_when_no_publication_committed(cc) -> None:
    client, body, engine = cc
    genesis = publish(data_dir=DATA, engine=engine)

    reconciled = client.post(
        "/internal/content/v1/reconcile",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )

    assert reconciled.json()["outcome"] == "HEAD_UNCHANGED"
    assert reconciled.json()["currentReleaseId"] == genesis.release_id
```

- [ ] **Step 2: pg 테스트를 실행한다**

Run: `uv run pytest tests/test_content_control_pg.py -v`
Expected: PASS (compose postgres 기동 상태에서 3 tests; 미기동이면 skip — 그 경우 postgres를 기동해 실제 PASS를 확인한 뒤 진행한다)

- [ ] **Step 3: compose에 chat-api 배선을 추가한다**

`compose.yaml`의 `chat-api` 서비스에서 `environment: *runtime-environment`를 병합 형태로 바꾸고 아티팩트 마운트를 추가한다:

```yaml
  chat-api:
    <<: [*chat-image, *chat-hardening, *runtime-box]
    command: ["relationship-quest-chat-api"]
    environment:
      <<: *runtime-environment
      RQC_CONTENT_CONTROL_TOKEN: ${RQC_CONTENT_CONTROL_TOKEN:-}
      RQC_CONTENT_DATABASE_URL: ${RQC_CONTENT_DATABASE_URL:-}
      RQC_CONTENT_ARTIFACT_ROOT: /srv/relationship-quest/artifacts
    volumes:
      - type: bind
        source: ${RQC_CONTENT_ARTIFACT_HOST_PATH:-./_workspace/artifacts}
        target: /srv/relationship-quest/artifacts
        read_only: true
```

(기존 `expose`·`restart`·`depends_on`·`healthcheck`·`networks` 키는 그대로 둔다. 토큰이 빈 문자열이면 `_optional`이 None으로 취급해 라우터가 마운트되지 않으므로 기존 기동과 호환된다.)

- [ ] **Step 4: 배포 계약 테스트 회귀를 확인한다**

Run: `uv run pytest tests/test_admin_deployment_contract.py tests/test_chat_svc_contract_docs.py -v`
Expected: PASS. compose 구조 검증 테스트가 chat-api의 environment 병합 형태 변화로 실패하면, 해당 assert를 새 구조(매핑 병합)에 맞게 갱신한다.

- [ ] **Step 5: 배포 문서에 내부 API 절을 추가한다**

`docs/deployment/chat-svc-docker.md`에 다음 절을 추가한다:

```markdown
## 내부 콘텐츠 제어 API

`RQC_CONTENT_CONTROL_TOKEN`이 설정된 chat-api 프로세스는 `/internal/content/v1`
(head·validate·publish·reconcile)을 노출한다. 이 라우트는 admin 제어 평면 전용이며
다음 요구를 지킨다.

- 토큰 미설정 시 라우트가 마운트되지 않는다(fail-closed).
- 토큰은 `RQC_INTERNAL_AUTH_TOKEN`과 달라야 하며, 사설 네트워크 밖으로 이 경로를
  노출하지 않는다. 공개 프록시에 `/internal/` 라우팅을 추가하지 않는다.
- publish는 콘텐츠 DB 쓰기 자격(`RQC_CONTENT_DATABASE_URL`)과 읽기 전용 아티팩트
  마운트(`RQC_CONTENT_ARTIFACT_ROOT`)를 요구한다.
- 발행 직렬화는 기존 발행기의 advisory lock + `expectedReleaseId` 비교 그대로다.
```

- [ ] **Step 6: 게이트를 실행한다**

Run: `bash scripts/gate_serving.sh`
Expected: PASS (ruff + 전체 serving 테스트)

- [ ] **Step 7: 커밋한다**

```bash
git add tests/test_content_control_pg.py compose.yaml docs/deployment/chat-svc-docker.md
git commit -m "test(content-control): prove publish serialization over the private api and wire compose"
```

---

## Self-Review 결과

- Spec §5.1(공통 규약): Task 3이 prefix·토큰·fail-closed·camelCase·unknown 필드 422·에러 봉투를 구현한다. `X-Request-Id` 상관관계는 공개 앱 미들웨어가 이미 모든 경로에 수행한다.
- Spec §5.2(라우트 4종): Task 2가 유스케이스, Task 3이 HTTP 표면, Task 4가 실 DB 검증을 담당한다.
- Spec §5.3(reconcile 판정): Task 2 구현·테스트가 판정을 고정한다. `SUCCESSOR_MISMATCH`는 게이트웨이 반환값의 한계로 `NO_SAFE_SUCCESSOR`에 흡수되며, 두 판정의 admin 측 처리가 동일(`CONFLICT`)하므로 의미 손실이 없다. 이 결정은 Plan 2의 클라이언트 계약에도 그대로 반영되어야 한다.
- Spec §5.4(에러 계약): 401/409/422/503 코드가 Task 1 에러 타입과 Task 3 상태 매핑으로 구현된다.
- Spec §7.1(추가 항목): 라우터 합류, 설정 추가, fail-closed, 사설 네트워크 문서 요구가 Task 3·4에 있다. "admin_publication.py의 content_control 이동"은 물리 이동 대신 재사용으로 처리했다 — 이 파일은 admin 패키지에 의존하지 않아 이동이 필수가 아니며, 파일 이름 정리는 Plan 3(admin 제거)에서 `adapters/content/publication_gateway.py`로의 rename으로 처리한다.
- 타입 일관성: `ArtifactValidator.validate`의 키워드 인자(reference/expected_sha256/quest_revision), `ContentControlService` 메서드의 키워드 인자(artifact_uri/artifact_sha256/quest_revision/expected_release_id), 라우터 필드(artifactUri/artifactSha256/questRevision/expectedReleaseId)가 Task 1→2→3에서 서로 대응한다.
