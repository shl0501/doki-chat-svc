"""Repository-only content validation and release operations.

```bash
export RQC_DATABASE_URL=postgresql+psycopg://dokilabs:dokilabs-local@localhost:54329/chat_svc
uv run python -m scripts.db_ops.content_release publish  # data/ → DB (멱등)
uv run python -m scripts.db_ops.content_release verify   # 드리프트 검사, 무기록
```

Disposable PostgreSQL gates and explicit local repository operations run
`alembic upgrade head` before `publish`; deployed runtime roles do not invoke this module.
기존 `relationship-quest-eval`에 붙이지 않는다 — 그 CLI는 DB 의존이 전혀 없고 평가 경로에
DB를 들이지 않기로 했다(D6).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.content_cli.compiler import AggregateCompileError
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    load_data_tree,
    validate_tree,
)
from relationship_quest_chat.content_cli.publish import ContentPublishError, publish, verify
from relationship_quest_chat.domain.content.aggregates import (
    SUPPORTED_CONTENT_LOCALES,
    GenerationModelConfigSelection,
)
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackValidationError,
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)
from relationship_quest_chat.ports.content_registry import ContentSourceError

EXIT_MISCONFIGURED = 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.db_ops.content_release",
        description="Publish versioned content definitions from data/ into PostgreSQL.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("publish", "publish data/ definitions and move pointers (idempotent)"),
        ("verify", "report drift between data/ and the database (writes nothing)"),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("--database-url", default=None, help="defaults to RQC_DATABASE_URL")
        sub.add_argument("--data-dir", default="data", help="content tree root (default: data)")
        if name != "verify":
            continue
        # 발행 단위는 매니페스트 전체다 — publish 에는 언어를 고르는 자리가 없다.
        # verify 의 --locale 은 대조 범위를 좁히는 필터고, 생략하면 전 언어를 본다.
        # choices를 SUPPORTED_CONTENT_LOCALES에 붙인다 — 새 언어는 코드 상수 확장
        # 하나로 CLI에도 그대로 들어온다.
        sub.add_argument(
            "--locale",
            default=None,
            choices=SUPPORTED_CONTENT_LOCALES,
            help="restrict drift comparison to one content locale (default: every locale)",
        )
    bump = subparsers.add_parser(
        "bump",
        help="reissue the split_prompt_bundle -> chapter_definition -> quest -> pointer chain",
    )
    bump.add_argument(
        "--localized-pack",
        type=Path,
        help="import a new locale pack JSON through staged revision issuance",
    )
    bump.add_argument(
        "--neutralize-speech-level",
        action="store_true",
        help="reissue selected locale with neutral speech level slots",
    )
    bump.add_argument("--locale", choices=SUPPORTED_CONTENT_LOCALES, default="ko")
    bump.add_argument("--data-dir", default="data", help="content tree root (default: data)")
    bump.add_argument(
        "--bundle",
        action="append",
        metavar="CHAPTER_ID=REVISION",
        help="link an authored split_prompt_bundle revision to a chapter (repeatable)",
    )
    bump.add_argument(
        "--persona",
        action="append",
        metavar="CHARACTER_SLUG=REVISION",
        help="link an authored persona revision to a character's active quest (repeatable)",
    )
    bump.add_argument(
        "--profile",
        action="append",
        metavar="CHAPTER_ID=REVISION",
        help="link an authored relationship_profile revision to a chapter (repeatable)",
    )
    bump.add_argument(
        "--asset",
        action="append",
        metavar="CHAPTER_ID=REVISION",
        help="link an authored chapter_asset revision to a chapter (repeatable)",
    )
    bump.add_argument(
        "--meeting-contexts",
        action="append",
        metavar="CHAPTER_ID=FILE",
        help="replace a chapter's scene.meetingContexts from a JSON object file (repeatable)",
    )
    bump.add_argument(
        "--background",
        action="append",
        metavar="CHAPTER_ID:KEY=REVISION",
        help="relink one free-chat background key to an authored chapter_asset (repeatable)",
    )
    bump.add_argument(
        "--frame",
        default=None,
        metavar="REVISION",
        help="reissue every served bundle not yet on this prompt_frame revision",
    )
    bump.add_argument(
        "--opening",
        action="append",
        metavar="CHAPTER_ID=FILE",
        help=(
            "set a chapter's authored opening from a JSON file {text, openingAssetId} and "
            "reissue its chain (repeatable)"
        ),
    )
    bump.add_argument(
        "--name",
        action="append",
        metavar="KIND:CURRENT=NEW",
        help="override a computed next revision name (repeatable)",
    )
    bump.add_argument(
        "--settlement-versions",
        default=None,
        metavar="RULE_SET,METRIC_CATALOG",
        help=(
            "reissue every affinity-gated chapter not yet on this "
            "settlementRuleSetVersion/metricCatalogVersion pair"
        ),
    )
    bump.add_argument(
        "--keep-prompt-versions",
        action="store_true",
        help=(
            "on --frame, keep every role's promptVersion unchanged (only when the frame "
            "change is provably byte-identical)"
        ),
    )
    bump.add_argument(
        "--drop-initial-state-axes",
        action="store_true",
        help=(
            "reissue every active chapter definition with runtime.initialState emptied of "
            "the retired familiarity/trust/comfort/attraction axes"
        ),
    )
    bump.add_argument(
        "--write", action="store_true", help="apply the plan (default: dry-run, plan only)"
    )
    bump.add_argument(
        "--uid-canonical",
        action="store_true",
        help="reissue active quests as v4 and rekey pointers by characterUid",
    )
    pack_validate = subparsers.add_parser(
        "pack-validate",
        help="validate one quest-v2 character pack closure (writes nothing)",
    )
    pack_validate.add_argument("--data-dir", default="data")
    pack_validate.add_argument("--quest", required=True)
    return parser


def _parse_bundle_args(items: list[str]) -> dict[str, str]:
    return _parse_link_args(items, "--bundle", "CHAPTER_ID")


def _parse_link_args(items: list[str], flag: str, key_name: str) -> dict[str, str]:
    from relationship_quest_chat.content_cli.bump import ContentBumpError

    links: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ContentBumpError(
                f"malformed {flag} value {item!r}; expected {flag} {key_name}=REVISION"
            )
        key, revision = item.split("=", 1)
        links[key] = revision
    return links


def _parse_background_args(items: list[str]) -> dict[str, dict[str, str]]:
    from relationship_quest_chat.content_cli.bump import ContentBumpError

    parsed: dict[str, dict[str, str]] = {}
    for item in items:
        target, sep, revision = item.partition("=")
        chapter_id, colon, key = target.partition(":")
        if not sep or not colon or not chapter_id or not key or not revision:
            raise ContentBumpError(
                f"malformed --background value {item!r}; expected CHAPTER_ID:KEY=REVISION"
            )
        parsed.setdefault(chapter_id, {})[key] = revision
    return parsed


def _parse_json_file_args(items: list[str], flag: str) -> dict[str, dict]:
    from relationship_quest_chat.content_cli.bump import ContentBumpError

    parsed: dict[str, dict] = {}
    for item in items:
        if "=" not in item:
            raise ContentBumpError(
                f"malformed {flag} value {item!r}; expected {flag} CHAPTER_ID=FILE"
            )
        chapter_id, file_name = item.split("=", 1)
        path = Path(file_name)
        if not path.is_file():
            raise ContentBumpError(f"{flag} file not found: {file_name}")
        try:
            parsed[chapter_id] = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ContentBumpError(f"{flag} file is not valid JSON: {file_name}") from exc
    return parsed


def _parse_opening_args(items: list[str]) -> dict[str, dict]:
    from relationship_quest_chat.content_cli.bump import ContentBumpError

    openings: dict[str, dict] = {}
    for item in items:
        if "=" not in item:
            raise ContentBumpError(
                f"malformed --opening value {item!r}; expected --opening CHAPTER_ID=FILE"
            )
        chapter_id, file_name = item.split("=", 1)
        path = Path(file_name)
        if not path.is_file():
            raise ContentBumpError(f"--opening file not found: {file_name}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ContentBumpError(f"--opening file is not valid JSON: {file_name}") from exc
        openings[chapter_id] = payload
    return openings


def _parse_name_args(items: list[str]) -> dict[tuple[str, str], str]:
    from relationship_quest_chat.content_cli.bump import ContentBumpError

    names: dict[tuple[str, str], str] = {}
    for item in items:
        kind_current, sep, new = item.partition("=")
        kind, colon, current = kind_current.partition(":")
        if not sep or not colon:
            raise ContentBumpError(
                f"malformed --name value {item!r}; expected --name KIND:CURRENT=NEW"
            )
        names[(kind, current)] = new
    return names


def _parse_settlement_versions(value: str | None) -> tuple[str, str] | None:
    from relationship_quest_chat.content_cli.bump import ContentBumpError

    if value is None:
        return None
    rule_set, separator, metric_catalog = value.partition(",")
    if not separator or not rule_set or not metric_catalog:
        raise ContentBumpError(
            f"malformed --settlement-versions value {value!r}; "
            "expected --settlement-versions RULE_SET,METRIC_CATALOG"
        )
    return rule_set, metric_catalog


def _bump(args: argparse.Namespace) -> int:
    from relationship_quest_chat.content_cli.bump import (
        ContentBumpError,
        apply_bump,
        describe,
        plan_bump,
        plan_localized_pack,
    )

    data_dir = Path(args.data_dir)
    try:
        bundles = _parse_bundle_args(args.bundle or [])
        personas = _parse_link_args(args.persona or [], "--persona", "CHARACTER_SLUG")
        profiles = _parse_link_args(args.profile or [], "--profile", "CHAPTER_ID")
        assets = _parse_link_args(args.asset or [], "--asset", "CHAPTER_ID")
        meeting_contexts = _parse_json_file_args(args.meeting_contexts or [], "--meeting-contexts")
        backgrounds = _parse_background_args(args.background or [])
        openings = _parse_opening_args(args.opening or [])
        names = _parse_name_args(args.name or [])
        settlement_versions = _parse_settlement_versions(args.settlement_versions)
        if args.localized_pack is not None:
            if (
                bundles
                or personas
                or profiles
                or assets
                or meeting_contexts
                or backgrounds
                or args.frame
                or openings
                or names
                or settlement_versions
                or args.drop_initial_state_axes
                or args.keep_prompt_versions
                or args.uid_canonical
                or args.neutralize_speech_level
            ):
                raise ContentBumpError(
                    "--localized-pack cannot be combined with other bump actions"
                )
            try:
                pack = json.loads(args.localized_pack.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ContentBumpError("cannot read localized pack JSON") from exc
            plan = plan_localized_pack(data_dir, pack, locale=args.locale)
        else:
            plan = plan_bump(
                data_dir,
                bundles=bundles,
                frame=args.frame,
                openings=openings,
                names=names,
                settlement_versions=settlement_versions,
                drop_initial_state_axes=args.drop_initial_state_axes,
                keep_prompt_versions=args.keep_prompt_versions,
                uid_canonical=args.uid_canonical,
                locale=args.locale,
                neutralize_speech_level=args.neutralize_speech_level,
                personas=personas,
                profiles=profiles,
                assets=assets,
                meeting_contexts=meeting_contexts,
                backgrounds=backgrounds,
            )
        print(describe(plan, data_dir))
        if args.write:
            apply_bump(plan, data_dir)
            pointer_changes = (
                len(plan.pointer_updates) + len(plan.pointer_rekeys) + len(plan.pointer_retirements)
            )
            print(f"wrote {len(plan.writes)} file(s), {pointer_changes} pointer change(s)")
        else:
            print("dry-run; pass --write to apply")
        return 0
    except (ContentBumpError, ContentLoadError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _pack_validate(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    try:
        tree = load_data_tree(data_dir)
        validate_tree(tree)
        source = FileContentSource(data_dir)
        frame = active_shared_prompt_frame_revision(source)
        closure = resolve_character_pack(source, args.quest, frame)
        print(json.dumps(closure.as_dict(), ensure_ascii=False))
        return 0
    except (ContentLoadError, ContentSourceError, CharacterPackValidationError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError:
        print("pack validation failed: malformed content definition", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "bump":
        return _bump(args)
    if args.command == "pack-validate":
        return _pack_validate(args)
    env = dict(os.environ)
    if args.database_url:
        env["RQC_CONTENT_DATABASE_URL"] = args.database_url
    try:
        settings = RuntimeSettings.from_env(env)
        settings.validate_job("content")
        engine = build_postgres_engine(settings, role="content")
    except SettingsError as exc:
        print(
            f"{exc}; set RQC_CONTENT_DATABASE_URL (or RQC_DATABASE_URL under RQC_ENV=local)",
            file=sys.stderr,
        )
        return EXIT_MISCONFIGURED
    data_dir = Path(args.data_dir)
    model_configs = GenerationModelConfigSelection.application_policy()
    try:
        if args.command == "publish":
            report = publish(
                data_dir=data_dir,
                engine=engine,
                model_configs=model_configs,
            )
            print(
                json.dumps(
                    {
                        "releaseId": report.release_id,
                        "releaseCreated": report.release_created,
                        "versionsCreated": report.versions_created,
                        "versionsReused": report.versions_reused,
                        "characters": report.characters,
                        "chapters": report.chapters,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        findings = verify(
            data_dir=data_dir,
            engine=engine,
            model_configs=model_configs,
            locale=args.locale,
        )
        print(
            json.dumps(
                {
                    "driftCount": len(findings),
                    "drift": [
                        {"aggregate": f.aggregate, "owner": f.owner, "reason": f.reason}
                        for f in findings
                    ],
                },
                ensure_ascii=False,
            )
        )
        return 1 if findings else 0
    except AggregateCompileError:
        print("aggregate compile failed: invalid authored aggregate", file=sys.stderr)
        return 1
    except (ContentLoadError, ContentPublishError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover - 콘솔 스크립트 경로
    raise SystemExit(main())
