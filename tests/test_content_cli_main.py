from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from relationship_quest_chat.content_cli.__main__ import EXIT_MISCONFIGURED, main
from tests.content_fixtures import FIXTURE_DEFINITION_COUNT, build_fixture_data_tree

REPO_ROOT = Path(__file__).parents[1]
DATA = REPO_ROOT / "data"


def test_console_script_is_registered() -> None:
    scripts = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]["scripts"]

    assert scripts["relationship-quest-content"] == (
        "relationship_quest_chat.content_cli.__main__:main"
    )


def test_missing_database_url_exits_misconfigured(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    assert main(["publish", "--data-dir", str(tmp_path)]) == EXIT_MISCONFIGURED
    assert "RQC_DATABASE_URL" in capsys.readouterr().err


def test_pack_validate_needs_no_database_and_prints_bounded_closure(monkeypatch, capsys) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    assert main([
        "pack-validate",
        "--data-dir", str(DATA),
        "--quest", "han-seoyun-quest-v7",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schemaVersion"] == "character-pack-closure-v1"
    assert payload["characterId"] == "han-seoyun"
    assert payload["promptFrameRevision"] == "split-frame-r5-v7"
    assert "personaId" not in json.dumps(payload, ensure_ascii=False)


def test_pack_validate_rejects_unknown_quest_without_traceback(capsys) -> None:
    assert main([
        "pack-validate", "--data-dir", str(DATA), "--quest", "missing-v1"
    ]) == 1
    assert "Traceback" not in capsys.readouterr().err


def test_bump_with_nothing_to_bump_does_not_need_a_database(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))

    assert main(["bump", "--data-dir", str(root)]) == 0
    assert "nothing to bump" in capsys.readouterr().out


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
    data_dir = build_fixture_data_tree(tmp_path)

    assert main(["publish", "--database-url", url, "--data-dir", str(data_dir)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["releaseId"].startswith("release-")
    assert report | {"releaseId": None} == {
        "releaseId": None,
        "created": FIXTURE_DEFINITION_COUNT,
        "unchanged": 0,
        "pointersUpdated": 4,
    }

    assert main(["verify", "--database-url", url, "--data-dir", str(data_dir)]) == 0
    assert json.loads(capsys.readouterr().out) == {"driftCount": 0, "drift": []}


@pytest.mark.pg
def test_verify_exits_one_when_nothing_is_published(
    pg_content_clean, capsys, tmp_path: Path
) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)

    assert main(["verify", "--database-url", url, "--data-dir", str(data_dir)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["driftCount"] == FIXTURE_DEFINITION_COUNT
    assert {item["reason"] for item in payload["drift"]} == {"missing_in_db"}


@pytest.mark.pg
def test_publish_reports_no_content_bodies(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)

    main(["publish", "--database-url", url, "--data-dir", str(data_dir)])

    # §14-12: 보고에 콘텐츠 본문을 덤프하지 않는다.
    assert "personaId" not in capsys.readouterr().out


@pytest.mark.pg
def test_in_place_change_exits_one_with_a_message(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)
    main(["publish", "--database-url", url, "--data-dir", str(data_dir)])
    capsys.readouterr()
    path = data_dir / "relationship_profiles" / "han-seoyun-first-meeting-r1.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["disclosureCeiling"] = "changed in place"
    from tests.content_fixtures import write_json

    write_json(path, payload)

    assert main(["publish", "--database-url", url, "--data-dir", str(data_dir)]) == 1
    assert "changed in place" in capsys.readouterr().err
