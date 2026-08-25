from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

import pytest

import relationship_quest_chat.application.admin.artifacts as artifacts_module
from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm import factory as author_factory
from relationship_quest_chat.application.admin.artifacts import CharacterPackArtifactValidator
from relationship_quest_chat.application.admin.drafts import (
    DraftMutationResult,
    DraftService,
    UpdateDraft,
    ValidateDraft,
)
from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminDependencyUnavailable,
    AdminError,
    AdminInputInvalid,
    CharacterPackInvalid,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    DraftRecord,
    DraftState,
)
from relationship_quest_chat.domain.content.character_pack import (
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)
from tests.support.admin_fakes import FakeAdminRepository
from tests.support.content_artifacts import (
    CompleteCharacterArtifact,
    write_complete_character_artifact,
    write_data_archive,
)

NOW = datetime(2026, 8, 24, 15, 0, tzinfo=UTC)
DATA = Path(__file__).resolve().parents[1] / "data"


class SequenceIds:
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        count = self._counts.get(prefix, 0) + 1
        self._counts[prefix] = count
        return f"{prefix}_{count}"


class ProviderAuthorBomb:
    def __call__(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("validation must not construct a provider or author client")

    def complete_structured(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("validation must not call an author client")


class RecordingArtifactStore:
    def __init__(self, inner: FileContentArtifactStore, calls: list[str]) -> None:
        self._inner = inner
        self._calls = calls

    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Any:
        self._calls.append("materialize")
        with self._inner.materialize(
            reference,
            expected_sha256=expected_sha256,
        ) as artifact:
            yield artifact


class CallbackArtifactStore:
    def __init__(self, inner: FileContentArtifactStore, callback: Any) -> None:
        self._inner = inner
        self._callback = callback

    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Any:
        with self._inner.materialize(
            reference,
            expected_sha256=expected_sha256,
        ) as artifact:
            yield artifact
        self._callback()


class ArtifactStoreBomb:
    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Any:
        raise AssertionError("illegal Draft state must not materialize an artifact")
        yield


class TrackingArtifactStore:
    def __init__(self, inner: FileContentArtifactStore) -> None:
        self._inner = inner
        self._lock = Lock()
        self.active = 0
        self.max_active = 0

    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Any:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            with self._inner.materialize(
                reference,
                expected_sha256=expected_sha256,
            ) as artifact:
                yield artifact
        finally:
            with self._lock:
                self.active -= 1


def actor(*, key: str = "validate-key") -> ActorContext:
    return ActorContext(
        actor_id="author-a",
        roles=frozenset({AdminRole.AUTHOR}),
        request_id="request-validate",
        idempotency_key=key,
    )


def plain_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: plain_json(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain_json(child) for child in value]
    return value


def seed_draft(
    repository: FakeAdminRepository,
    *,
    artifact_uri: str,
    artifact_sha256: str,
    quest_revision: str,
    state: DraftState = DraftState.DRAFT,
    version: int = 1,
) -> DraftRecord:
    draft = DraftRecord(
        id="draft_validation",
        state=state,
        draft_version=version,
        artifact_uri=artifact_uri,
        artifact_sha256=artifact_sha256,
        quest_revision=quest_revision,
        created_by="author-a",
        created_at=NOW,
        updated_at=NOW,
        closure_digest="c" * 64 if state is DraftState.VALIDATED else None,
        validated_at=NOW if state is DraftState.VALIDATED else None,
    )
    repository.drafts[draft.id] = draft
    return draft


def service(
    repository: FakeAdminRepository,
    artifact_store: Any,
) -> DraftService:
    validator = CharacterPackArtifactValidator(
        artifact_store,
        source_factory=FileContentSource,
    )
    return DraftService(
        repository,
        artifact_validator=validator,
        clock=lambda: NOW,
        id_factory=SequenceIds(),
    )


@pytest.fixture
def complete_artifact(tmp_path: Path) -> CompleteCharacterArtifact:
    return write_complete_character_artifact(tmp_path)


def test_validate_command_is_frozen_and_slotted() -> None:
    command = ValidateDraft(draft_id="draft_validation", expected_draft_version=1)

    assert tuple(command.__slots__) == ("draft_id", "expected_draft_version")
    with pytest.raises(FrozenInstanceError):
        command.expected_draft_version = 2  # type: ignore[misc]


def test_validation_runs_only_the_exact_p0_sequence_and_stores_its_closure(
    complete_artifact: CompleteCharacterArtifact,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_source = FileContentSource(complete_artifact.data_dir)
    expected_closure = resolve_character_pack(
        expected_source,
        complete_artifact.ids.quest_revision,
        active_shared_prompt_frame_revision(expected_source),
    )
    calls: list[str] = []
    original_load = artifacts_module.load_data_tree
    original_validate = artifacts_module.validate_tree
    original_frame = artifacts_module.active_shared_prompt_frame_revision
    original_resolve = artifacts_module.resolve_character_pack

    def load(path: Path) -> Any:
        calls.append("load_data_tree")
        return original_load(path)

    def validate(tree: Any) -> None:
        calls.append("validate_tree")
        original_validate(tree)

    def source_factory(path: Path) -> FileContentSource:
        calls.append("FileContentSource")
        return FileContentSource(path)

    def frame(source: Any) -> str:
        calls.append("active_shared_prompt_frame_revision")
        return original_frame(source)

    def resolve(source: Any, revision: str, frame_revision: str) -> Any:
        calls.append("resolve_character_pack")
        return original_resolve(source, revision, frame_revision)

    monkeypatch.setattr(artifacts_module, "load_data_tree", load)
    monkeypatch.setattr(artifacts_module, "validate_tree", validate)
    monkeypatch.setattr(artifacts_module, "active_shared_prompt_frame_revision", frame)
    monkeypatch.setattr(artifacts_module, "resolve_character_pack", resolve)
    monkeypatch.setattr(author_factory, "build_author_client", ProviderAuthorBomb())
    monkeypatch.setattr(
        author_factory,
        "_AUTHOR_ADAPTERS",
        {key: ProviderAuthorBomb() for key in author_factory._AUTHOR_ADAPTERS},
    )
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://complete.tar",
        artifact_sha256=complete_artifact.artifact_sha256,
        quest_revision=complete_artifact.ids.quest_revision,
    )
    validator = CharacterPackArtifactValidator(
        RecordingArtifactStore(
            FileContentArtifactStore(complete_artifact.archive_path.parent),
            calls,
        ),
        source_factory=source_factory,
    )
    draft_service = DraftService(
        repository,
        artifact_validator=validator,
        clock=lambda: NOW,
        id_factory=SequenceIds(),
    )

    result = draft_service.validate(
        actor=actor(),
        command=ValidateDraft(draft.id, expected_draft_version=1),
    )

    assert calls == [
        "materialize",
        "load_data_tree",
        "validate_tree",
        "FileContentSource",
        "active_shared_prompt_frame_revision",
        "resolve_character_pack",
    ]
    assert isinstance(result, DraftMutationResult)
    assert result.state is DraftState.VALIDATED
    assert result.closure_digest == expected_closure.closure_digest
    assert result.closure_report is not None
    assert plain_json(result.closure_report) == plain_json(expected_closure.as_dict())
    stored = repository.drafts[draft.id]
    assert stored.state is DraftState.VALIDATED
    assert stored.draft_version == 1
    assert stored.closure_digest == expected_closure.closure_digest
    assert stored.closure_report is not None
    assert plain_json(stored.closure_report) == plain_json(expected_closure.as_dict())
    assert stored.validated_at == NOW
    assert repository.audit_count("DRAFT_VALIDATED") == 1
    assert dict(repository.audit_events[0].metadata) == {
        "draftId": draft.id,
        "draftVersion": 1,
        "artifactSha256": complete_artifact.artifact_sha256,
        "closureDigest": expected_closure.closure_digest,
    }
    idempotency = next(iter(repository.idempotency_records.values()))
    assert idempotency.state == "COMPLETED"
    assert idempotency.response_body is not None
    assert idempotency.response_body["closureReport"] == stored.closure_report
    assert repository.begin_count == 2


def test_validator_serializes_two_full_materialization_contexts(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    store = TrackingArtifactStore(
        FileContentArtifactStore(complete_artifact.archive_path.parent),
    )
    validator = CharacterPackArtifactValidator(store, source_factory=FileContentSource)
    first_inside = Event()
    second_inside = Event()
    release_first = Event()
    errors: list[BaseException] = []

    def validate(*, first: bool) -> None:
        try:
            with validator.validate(
                reference=f"artifact://{complete_artifact.archive_path.name}",
                expected_sha256=complete_artifact.artifact_sha256,
                quest_revision=complete_artifact.ids.quest_revision,
            ):
                if first:
                    first_inside.set()
                    assert release_first.wait(timeout=5)
                else:
                    second_inside.set()
        except BaseException as error:
            errors.append(error)

    first = Thread(target=validate, kwargs={"first": True})
    second = Thread(target=validate, kwargs={"first": False})
    try:
        first.start()
        assert first_inside.wait(timeout=5)
        second.start()
        assert not second_inside.wait(timeout=0.1)
        assert store.max_active == 1
    finally:
        release_first.set()
        first.join(timeout=5)
        second.join(timeout=5)

    assert not first.is_alive()
    assert not second.is_alive()
    assert second_inside.is_set()
    assert errors == []
    assert store.active == 0
    assert store.max_active == 1


def test_validator_releases_materialization_slot_after_caller_exception(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    store = TrackingArtifactStore(
        FileContentArtifactStore(complete_artifact.archive_path.parent),
    )
    validator = CharacterPackArtifactValidator(store, source_factory=FileContentSource)
    validate = {
        "reference": f"artifact://{complete_artifact.archive_path.name}",
        "expected_sha256": complete_artifact.artifact_sha256,
        "quest_revision": complete_artifact.ids.quest_revision,
    }

    with pytest.raises(RuntimeError, match="caller failed"):
        with validator.validate(**validate):
            raise RuntimeError("caller failed")

    with validator.validate(**validate):
        pass

    assert store.active == 0
    assert store.max_active == 1


def test_validation_replay_returns_the_original_snapshot_without_duplicate_writes(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://complete.tar",
        artifact_sha256=complete_artifact.artifact_sha256,
        quest_revision=complete_artifact.ids.quest_revision,
    )
    draft_service = service(
        repository,
        FileContentArtifactStore(complete_artifact.archive_path.parent),
    )
    command = ValidateDraft(draft.id, expected_draft_version=1)

    first = draft_service.validate(actor=actor(), command=command)
    replay = draft_service.validate(actor=actor(), command=command)

    assert replay == first
    assert repository.audit_count("DRAFT_VALIDATED") == 1
    assert len(repository.idempotency_records) == 1


def test_completed_validation_replay_is_stable_after_draft_edit_and_artifact_removal(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://complete.tar",
        artifact_sha256=complete_artifact.artifact_sha256,
        quest_revision=complete_artifact.ids.quest_revision,
    )
    draft_service = service(
        repository,
        FileContentArtifactStore(complete_artifact.archive_path.parent),
    )
    command = ValidateDraft(draft.id, expected_draft_version=1)
    first = draft_service.validate(actor=actor(), command=command)
    repository.drafts[draft.id] = replace(
        repository.drafts[draft.id],
        state=DraftState.DRAFT,
        draft_version=2,
        artifact_uri="artifact://replacement.tar",
        artifact_sha256="b" * 64,
        quest_revision="replacement-quest-r1",
        closure_digest=None,
        closure_report=None,
        validated_at=None,
    )
    complete_artifact.archive_path.unlink()

    replay = draft_service.validate(actor=actor(), command=command)

    assert replay == first
    assert replay.draft_version == 1
    assert repository.audit_count("DRAFT_VALIDATED") == 1


def test_validation_is_allowed_again_from_validated_state(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://complete.tar",
        artifact_sha256=complete_artifact.artifact_sha256,
        quest_revision=complete_artifact.ids.quest_revision,
        state=DraftState.VALIDATED,
    )

    result = service(
        repository,
        FileContentArtifactStore(complete_artifact.archive_path.parent),
    ).validate(
        actor=actor(key="revalidate-key"),
        command=ValidateDraft(draft.id, expected_draft_version=1),
    )

    assert result.state is DraftState.VALIDATED
    assert repository.audit_count("DRAFT_VALIDATED") == 1


@pytest.mark.parametrize(
    "state",
    (DraftState.SUBMITTED, DraftState.APPROVED, DraftState.REJECTED),
)
def test_validation_rejects_states_other_than_draft_or_validated_without_materializing(
    state: DraftState,
) -> None:
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://unused.tar",
        artifact_sha256="a" * 64,
        quest_revision="unused-quest-r1",
        state=state,
    )

    with pytest.raises(AdminConflict) as raised:
        service(repository, ArtifactStoreBomb()).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert raised.value.code == "DRAFT_STATE_CONFLICT"
    assert repository.idempotency_records == {}
    assert repository.audit_events == []


def test_wrong_archive_digest_maps_to_bounded_artifact_conflict(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://complete.tar",
        artifact_sha256="0" * 64,
        quest_revision=complete_artifact.ids.quest_revision,
    )

    with pytest.raises(AdminConflict) as raised:
        service(
            repository,
            FileContentArtifactStore(complete_artifact.archive_path.parent),
        ).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert raised.value.code == "ARTIFACT_DIGEST_CONFLICT"
    assert dict(raised.value.metadata) == {
        "expectedArtifactSha256": "0" * 64,
        "currentArtifactSha256": complete_artifact.artifact_sha256,
    }
    assert str(complete_artifact.archive_path) not in str(raised.value)
    assert repository.drafts[draft.id] == draft
    assert repository.idempotency_records == {}


@pytest.mark.parametrize(
    ("reference", "archive_bytes", "error_type", "code"),
    (
        (
            "https://user:credential@example.invalid/pack.tar",
            None,
            AdminInputInvalid,
            "ADMIN_INPUT_INVALID",
        ),
        ("artifact://invalid.tar", b"not a tar archive", AdminInputInvalid, "ADMIN_INPUT_INVALID"),
        (
            "artifact://missing.tar",
            None,
            AdminDependencyUnavailable,
            "ADMIN_DEPENDENCY_UNAVAILABLE",
        ),
    ),
)
def test_invalid_reference_archive_and_dependency_map_to_safe_admin_errors(
    tmp_path: Path,
    reference: str,
    archive_bytes: bytes | None,
    error_type: type[AdminError],
    code: str,
) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    digest = "a" * 64
    if archive_bytes is not None:
        path = root / "invalid.tar"
        path.write_bytes(archive_bytes)
        digest = hashlib.sha256(archive_bytes).hexdigest()
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri=reference,
        artifact_sha256=digest,
        quest_revision="safe-quest-r1",
    )

    with pytest.raises(error_type) as raised:
        service(repository, FileContentArtifactStore(root)).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert raised.value.code == code
    rendered = str(raised.value)
    assert "credential" not in rendered
    assert str(tmp_path) not in rendered
    assert repository.idempotency_records == {}


def test_unknown_quest_revision_maps_to_safe_character_pack_error(
    tmp_path: Path,
) -> None:
    root = tmp_path / "artifacts"
    digest = write_data_archive(root / "pack.tar", DATA)
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://pack.tar",
        artifact_sha256=digest,
        quest_revision="missing-quest-r1",
    )

    with pytest.raises(CharacterPackInvalid) as raised:
        service(repository, FileContentArtifactStore(root)).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert raised.value.code == "CHARACTER_PACK_INVALID"
    assert dict(raised.value.metadata) == {
        "contract": "character-pack-closure-v1",
        "revision": "missing-quest-r1",
    }
    assert "no quest definition" not in str(raised.value)
    assert repository.idempotency_records == {}


def test_loader_failure_maps_to_safe_character_pack_error(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate" / "data"
    (candidate / "personas").mkdir(parents=True)
    (candidate / "personas" / "broken-r1.json").write_text(
        "credential=secret and not json",
        encoding="utf-8",
    )
    root = tmp_path / "artifacts"
    digest = write_data_archive(root / "broken.tar", candidate)
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://broken.tar",
        artifact_sha256=digest,
        quest_revision="safe-quest-r1",
    )

    with pytest.raises(CharacterPackInvalid) as raised:
        service(repository, FileContentArtifactStore(root)).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert dict(raised.value.metadata) == {
        "contract": "content-tree",
        "revision": "safe-quest-r1",
    }
    assert "credential" not in str(raised.value)
    assert str(candidate) not in str(raised.value)


def test_placeholder_failure_does_not_expose_raw_content(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate" / "data"
    shutil.copytree(DATA, candidate)
    definition = candidate / "chapter_definitions" / "first-date-musical-v6.json"
    payload = json.loads(definition.read_text(encoding="utf-8"))
    payload["display"]["title"] = "[교체 필수] credential=secret"
    definition.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    root = tmp_path / "artifacts"
    digest = write_data_archive(root / "placeholder.tar", candidate)
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://placeholder.tar",
        artifact_sha256=digest,
        quest_revision="han-seoyun-quest-v7",
    )

    with pytest.raises(CharacterPackInvalid) as raised:
        service(repository, FileContentArtifactStore(root)).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert dict(raised.value.metadata) == {
        "contract": "character-pack-closure-v1",
        "revision": "han-seoyun-quest-v7",
    }
    assert "credential" not in str(raised.value)
    assert "교체" not in str(raised.value)
    assert repository.idempotency_records == {}


def test_edit_committed_after_external_validation_conflicts_without_stale_closure(
    complete_artifact: CompleteCharacterArtifact,
) -> None:
    repository = FakeAdminRepository()
    draft = seed_draft(
        repository,
        artifact_uri="artifact://complete.tar",
        artifact_sha256=complete_artifact.artifact_sha256,
        quest_revision=complete_artifact.ids.quest_revision,
    )

    def edit_after_validation() -> None:
        DraftService(
            repository,
            clock=lambda: NOW,
            id_factory=SequenceIds(),
        ).update(
            actor=actor(key="concurrent-edit"),
            command=UpdateDraft(
                draft_id=draft.id,
                expected_draft_version=1,
                artifact_uri="artifact://replacement.tar",
                artifact_sha256="b" * 64,
                quest_revision="replacement-quest-r1",
            ),
        )

    callback_store = CallbackArtifactStore(
        FileContentArtifactStore(complete_artifact.archive_path.parent),
        edit_after_validation,
    )

    with pytest.raises(AdminConflict) as raised:
        service(repository, callback_store).validate(
            actor=actor(),
            command=ValidateDraft(draft.id, expected_draft_version=1),
        )

    assert raised.value.code == "DRAFT_VERSION_CONFLICT"
    stored = repository.drafts[draft.id]
    assert stored.draft_version == 2
    assert stored.state is DraftState.DRAFT
    assert stored.closure_digest is None
    assert stored.closure_report is None
    assert repository.audit_count("DRAFT_VALIDATED") == 0
    assert all(
        record.operation != "VALIDATE_DRAFT" for record in repository.idempotency_records.values()
    )
