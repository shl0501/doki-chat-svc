from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from relationship_quest_chat.content_cli import __main__ as content_main
from relationship_quest_chat.content_cli.__main__ import EXIT_MISCONFIGURED, main
from relationship_quest_chat.content_cli.publish import PublishReport
from tests.content_fixtures import (
    write_json,
)
from tests.test_content_bump import (
    ACTIVE_CHARACTER_UIDS,
    LEGACY_ACTIVE_QUESTS,
    materialize_legacy_slug_release,
)

REPO_ROOT = Path(__file__).parents[1]
DATA = REPO_ROOT / "data"


def test_console_script_is_registered() -> None:
    scripts = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]["scripts"]

    assert scripts["relationship-quest-content"] == (
        "relationship_quest_chat.content_cli.__main__:main"
    )


def test_missing_database_url_exits_misconfigured(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    monkeypatch.delenv("RQC_CONTENT_DATABASE_URL", raising=False)

    assert main(["publish", "--data-dir", str(tmp_path)]) == EXIT_MISCONFIGURED
    assert "RQC_DATABASE_URL" in capsys.readouterr().err


def test_publish_uses_the_application_generation_policy_not_environment_overrides(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    captured: dict[str, object] = {}

    class Engine:
        def dispose(self) -> None:
            pass

    def record(**kwargs: object) -> PublishReport:
        captured.update(kwargs)
        return PublishReport("release-" + "a" * 32, True, 1, 0, 1, 1)

    monkeypatch.setenv("RQC_CONTENT_DATABASE_URL", "postgresql+psycopg://content:secret@db/content")
    monkeypatch.setenv("RQC_DIALOGUE_MODEL_CONFIG_VERSION", "dialogue-r1")
    monkeypatch.setenv("RQC_ASSESSOR_MODEL_CONFIG_VERSION", "assessor-r1")
    monkeypatch.setenv("RQC_FINAL_DIALOGUE_MODEL_CONFIG_VERSION", "final-r1")
    monkeypatch.setenv("RQC_USER_FINAL_MODEL_CONFIG_VERSION", "user-final-r1")
    monkeypatch.setattr(content_main, "build_postgres_engine", lambda *_args, **_kwargs: Engine())
    monkeypatch.setattr(content_main, "publish", record)

    assert main(["publish", "--data-dir", str(tmp_path), "--allow-placeholder-uids"]) == 0
    assert capsys.readouterr().err == ""
    selection = captured["model_configs"]
    assert selection.by_role() == (
        ("dialogue", "dialogue-gemini-3-6-flash-native-minimal-v1"),
        ("assessor", "assessor-gemini-3-6-flash-low-v1"),
        ("final", "final-dialogue-gemini-3-6-flash-minimal-v1"),
        ("user_final", "dialogue-gemini-3-6-flash-minimal-v1"),
    )


def test_pack_validate_needs_no_database_and_prints_bounded_closure(monkeypatch, capsys) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    assert (
        main(
            [
                "pack-validate",
                "--data-dir",
                str(DATA),
                "--quest",
                "lee-seoyeon-quest-v10",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["schemaVersion"] == "character-pack-closure-v1"
    assert payload["characterUid"] == "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
    assert payload["promptFrameRevision"] == "split-frame-r5-v12"
    assert "personaId" not in json.dumps(payload, ensure_ascii=False)


def test_pack_validate_rejects_unknown_quest_without_traceback(capsys) -> None:
    assert main(["pack-validate", "--data-dir", str(DATA), "--quest", "missing-v1"]) == 1
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("definition_kind", "relative_path"),
    [
        (
            "chapter",
            "chapter_definitions/first-meeting-cafe-han-musical-v6.json",
        ),
        ("persona", "personas/han-seoyun-musical-r5.json"),
        (
            "bundle",
            "split_prompt_bundles/first-meeting-generic-r5-v7.json",
        ),
    ],
)
def test_pack_validate_bounds_malformed_definition_value_errors(
    capsys,
    tmp_path: Path,
    definition_kind: str,
    relative_path: str,
) -> None:
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    path = root / relative_path
    payload = json.loads(path.read_text(encoding="utf-8"))
    candidate_body = f"candidate-{definition_kind}-body-must-not-escape"
    if definition_kind == "chapter":
        payload["display"]["title"] = candidate_body
        # 턴 예산은 더 이상 문서가 소유하지 않으므로 오염 대상이 될 수 없다.
        # 여전히 문서가 소유하는 값으로 형식 위반을 만든다.
        payload["runtime"]["initialState"]["familiarity"] = -1
    elif definition_kind == "persona":
        payload["displayName"] = candidate_body
        payload["qualityScenarioIds"] = None
    else:
        payload["dialogue"]["contract"] = candidate_body
        payload["dialogue"]["responseSchemaVersion"] = None
    write_json(path, payload)

    assert (
        main(
            [
                "pack-validate",
                "--data-dir",
                str(root),
                "--quest",
                "han-seoyun-quest-v7",
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "pack validation failed: malformed content definition\n"
    assert "Traceback" not in captured.err
    assert candidate_body not in captured.err


@pytest.mark.parametrize(
    ("candidate_revision", "donor_revision"),
    [
        ("lee-seoyeon-first-meeting-cafe-v7", "lee-seoyeon-first-date-exhibition-v7"),
        ("lee-seoyeon-first-date-exhibition-v7", "lee-seoyeon-some-date-yajang-v7"),
        ("lee-seoyeon-some-date-yajang-v7", "lee-seoyeon-first-meeting-cafe-v7"),
    ],
)
def test_pack_validate_rejects_valid_terminal_blocks_in_the_wrong_fixed_slot(
    capsys,
    tmp_path: Path,
    candidate_revision: str,
    donor_revision: str,
) -> None:
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    candidate_path = root / "chapter_definitions" / f"{candidate_revision}.json"
    donor_path = root / "chapter_definitions" / f"{donor_revision}.json"
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    donor = json.loads(donor_path.read_text(encoding="utf-8"))
    candidate_body = f"candidate-{candidate_revision}-body-must-not-escape"
    candidate["display"]["title"] = candidate_body
    candidate["runtime"]["terminalAction"] = donor["runtime"]["terminalAction"]
    write_json(candidate_path, candidate)

    assert (
        main(
            [
                "pack-validate",
                "--data-dir",
                str(root),
                "--quest",
                "lee-seoyeon-quest-v10",
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "terminal action" in captured.err
    assert "Traceback" not in captured.err
    assert candidate_body not in captured.err


def test_pack_validate_never_builds_a_provider_client(monkeypatch, capsys) -> None:
    from relationship_quest_chat.adapters.llm import role_clients

    def fail_on_provider_access(*args: object, **kwargs: object) -> None:
        raise AssertionError("pack validation reached the provider-client seam")

    # This is the real runtime seam immediately before all three author clients are
    # constructed. A provider access would reach the sentinel because the configured
    # API-key lookup is made satisfiable here.
    monkeypatch.setenv("GEMINI_API_KEY", "provider-access-sentinel")
    monkeypatch.setattr(role_clients, "build_author_client", fail_on_provider_access)

    assert (
        main(
            [
                "pack-validate",
                "--data-dir",
                str(DATA),
                "--quest",
                "lee-seoyeon-quest-v10",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["characterUid"] == (
        "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
    )


def test_bump_with_nothing_to_bump_does_not_need_a_database(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))

    assert main(["bump", "--data-dir", str(root)]) == 0
    assert "nothing to bump" in capsys.readouterr().out


def test_uid_canonical_bump_cli_preserves_retired_slug_history(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    root = materialize_legacy_slug_release(tmp_path)

    assert main(["bump", "--data-dir", str(root), "--uid-canonical", "--write"]) == 0
    capsys.readouterr()
    manifest = json.loads(
        (root / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    active = {
        item["key"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    }
    retired = {
        item["key"]: item["revision"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "RETIRED"
    }
    assert active == ACTIVE_CHARACTER_UIDS
    assert all(retired[slug] is None for slug in LEGACY_ACTIVE_QUESTS)


def test_bump_rejects_a_malformed_bundle_argument_without_a_traceback(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))

    assert main(["bump", "--data-dir", str(root), "--bundle", "foo"]) == 1
    err = capsys.readouterr().err
    assert "--bundle" in err
    assert "CHAPTER_ID=REVISION" in err
    assert "Traceback" not in err


def test_bump_rejects_a_malformed_name_argument_without_a_traceback(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))

    assert main(["bump", "--data-dir", str(root), "--name", "garbage"]) == 1
    err = capsys.readouterr().err
    assert "--name" in err
    assert "KIND:CURRENT=NEW" in err
    assert "Traceback" not in err


@pytest.mark.pg
def test_publish_then_verify_round_trip(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = DATA

    assert main(
        ["publish", "--database-url", url, "--data-dir", str(data_dir), "--allow-placeholder-uids"]
    ) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["releaseId"].startswith("release-")
    assert set(report) == {
        "releaseId",
        "releaseCreated",
        "versionsCreated",
        "versionsReused",
        "characters",
        "chapters",
    }
    assert report["releaseCreated"] is True
    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 version 35→37이다.
    assert report["versionsCreated"] == 37
    assert report["versionsReused"] == 0
    assert (report["characters"], report["chapters"]) == (5, 16)

    assert main(["verify", "--database-url", url, "--data-dir", str(data_dir)]) == 0
    assert json.loads(capsys.readouterr().out) == {"driftCount": 0, "drift": []}


@pytest.mark.pg
def test_verify_exits_one_when_nothing_is_published(
    pg_content_clean, capsys, tmp_path: Path
) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = DATA

    assert main(["verify", "--database-url", url, "--data-dir", str(data_dir)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["driftCount"] == 1
    assert payload["drift"] == [{"aggregate": "release", "owner": "head", "reason": "head_missing"}]


@pytest.mark.pg
def test_publish_reports_no_content_bodies(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = DATA

    main(
        ["publish", "--database-url", url, "--data-dir", str(data_dir), "--allow-placeholder-uids"]
    )

    # §14-12: 보고에 콘텐츠 본문을 덤프하지 않는다.
    assert "personaId" not in capsys.readouterr().out


@pytest.mark.pg
def test_in_place_change_exits_one_with_a_message(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = tmp_path / "data"
    shutil.copytree(DATA, data_dir, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    main(
        ["publish", "--database-url", url, "--data-dir", str(data_dir), "--allow-placeholder-uids"]
    )
    capsys.readouterr()
    path = data_dir / "personas" / "lee-seoyeon-r6.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["displayName"] = "changed in place"
    from tests.content_fixtures import write_json

    write_json(path, payload)

    assert main(
        ["publish", "--database-url", url, "--data-dir", str(data_dir), "--allow-placeholder-uids"]
    ) == 1
    error = capsys.readouterr().err
    assert "immutable character_versions changed" in error
    assert "changed in place" not in error


def test_publish_without_the_flag_refuses_the_placeholder_uid(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    """CLI 기본값은 거절이다 — 원장이 발급하지 않은 chapterUid는 발행되지 않는다."""

    class CompileOnlyEngine:
        def dispose(self) -> None:
            pass

    monkeypatch.setattr(
        "relationship_quest_chat.content_cli.__main__.build_postgres_engine",
        lambda *_args, **_kwargs: CompileOnlyEngine(),
    )
    monkeypatch.setenv(
        "RQC_CONTENT_DATABASE_URL",
        "postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
    )

    assert main(["publish", "--data-dir", str(DATA)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "placeholder chapterUid(s) not issued by the api-svc ledger" in captured.err
    assert "--allow-placeholder-uids" in captured.err


def test_aggregate_compile_failure_is_bounded_and_hides_authored_body(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    shutil.copytree(DATA, data_dir, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    quest_path = data_dir / "quests" / "lee-seoyeon-quest-v10.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    secret_body = "must-not-escape-aggregate-compile-secret"
    quest["display"]["name"] = secret_body
    del quest["display"]["order"]
    write_json(quest_path, quest)

    class CompileOnlyEngine:
        def dispose(self) -> None:
            pass

    monkeypatch.setattr(
        "relationship_quest_chat.content_cli.__main__.build_postgres_engine",
        lambda *_args, **_kwargs: CompileOnlyEngine(),
    )
    monkeypatch.setenv(
        "RQC_CONTENT_DATABASE_URL",
        "postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
    )

    assert main(["publish", "--data-dir", str(data_dir)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "aggregate compile failed" in captured.err
    assert secret_body not in captured.err
    assert "Traceback" not in captured.err
