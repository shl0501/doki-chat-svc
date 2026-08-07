from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.observability.langfuse_first_date_prompt import (
    LangfuseFirstDatePromptGateway,
)
from relationship_quest_chat.adapters.observability.langfuse_prompt import (
    LangfusePromptError,
    LangfusePromptGateway,
    build_repository_prompt_definition,
)
from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
    DEFAULT_SPLIT_PROMPT_LABEL,
    LangfuseSplitPromptError,
    LangfuseSplitPromptGateway,
    SplitPromptKind,
)
from relationship_quest_chat.application.split_generation import SplitModelPipeline
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
from relationship_quest_chat.domain.model_config import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting.registry import (
    LocalPersonaRegistry,
    LocalPromptRegistry,
)
from relationship_quest_chat.domain.prompting.split import (
    DEFAULT_ASSESSOR_PROMPT_VERSION,
    DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    SplitPromptCompiler,
)
from relationship_quest_chat.evaluation.ab import (
    build_ab_comparison,
    write_ab_artifacts,
)
from relationship_quest_chat.evaluation.annotation_queue import (
    DEFAULT_OBJECT_TYPE,
    TRANSCRIPT_REVIEW_QUEUE_NAME,
    AnnotationQueueError,
    TranscriptReviewQueue,
    review_items_from_run_directories,
)
from relationship_quest_chat.evaluation.chapter_draft import (
    DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    LangfuseChapterDraftService,
    default_import_directory,
)
from relationship_quest_chat.evaluation.chapter_live import (
    ChapterLiveEvaluationRequest,
    ChapterLiveEvaluationRunner,
)
from relationship_quest_chat.evaluation.chapter_loader import (
    GoldenChapterDatasetError,
    GoldenChapterDatasetLoader,
)
from relationship_quest_chat.evaluation.evaluator import DeterministicTurnEvaluator
from relationship_quest_chat.evaluation.first_date_chapter_live import (
    FIRST_DATE_MODEL_CONFIG_VERSIONS,
    FIRST_DATE_PROMPT_VERSIONS,
    FirstDateChapterLiveEvaluationRunner,
    first_date_provider_call_budget,
)
from relationship_quest_chat.evaluation.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_chat.evaluation.judge_evaluators import (
    JudgeEvaluatorError,
    load_judge_evaluators,
    verify_judge_evaluators,
)
from relationship_quest_chat.evaluation.judge_report import (
    JudgeReportError,
    build_run_verdict,
    read_scorable_turns,
)
from relationship_quest_chat.evaluation.judge_scores import (
    JudgeScoreError,
    read_observation_scores,
)
from relationship_quest_chat.evaluation.langfuse_gateway import (
    LangfuseEvaluationError,
    LangfuseEvaluationGateway,
)
from relationship_quest_chat.evaluation.live import (
    LiveEvaluationRequest,
    LiveEvaluationRunner,
)
from relationship_quest_chat.evaluation.loader import GoldenDatasetError, GoldenDatasetLoader
from relationship_quest_chat.evaluation.model_ab import (
    build_model_ab_comparison,
    write_model_ab_artifacts,
)
from relationship_quest_chat.evaluation.models import DeterministicStatus, GoldenSplit
from relationship_quest_chat.evaluation.score_catalog import LangfuseScoreConfigCatalog
from relationship_quest_chat.evaluation.split_chapter_live import (
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
    split_provider_call_budget,
)
from relationship_quest_chat.evaluation.split_golden_loader import (
    SplitGoldenDatasetError,
    SplitGoldenDatasetLoader,
)
from relationship_quest_chat.evaluation.split_langfuse_gateway import (
    LangfuseSplitDatasetError,
    LangfuseSplitDatasetGateway,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="relationship-quest-eval")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate-dataset")
    validate.add_argument("--dataset", type=Path, required=True)
    validate_chapter = subparsers.add_parser("validate-chapter-dataset")
    validate_chapter.add_argument("--dataset", type=Path, required=True)
    validate_split_chapter = subparsers.add_parser(
        "validate-split-chapter-dataset"
    )
    validate_split_chapter.add_argument("--dataset", type=Path, required=True)
    chapter_draft_sync = subparsers.add_parser("sync-langfuse-chapter-draft")
    chapter_draft_sync.add_argument("--dataset", type=Path, required=True)
    chapter_draft_sync.add_argument(
        "--draft-name",
        default=DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    )
    chapter_draft_import = subparsers.add_parser("import-langfuse-chapter-draft")
    chapter_draft_import.add_argument("--base-dataset", type=Path, required=True)
    chapter_draft_import.add_argument("--new-version", required=True)
    chapter_draft_import.add_argument("--output", type=Path)
    chapter_draft_import.add_argument(
        "--draft-name",
        default=DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    )
    evaluate = subparsers.add_parser("evaluate")
    evaluate.add_argument("--dataset", type=Path, required=True)
    evaluate.add_argument("--candidates", type=Path, required=True)
    evaluate.add_argument("--split", choices=("ALL", "DEV", "HOLDOUT"), default="ALL")
    live = subparsers.add_parser("run-live")
    live.add_argument("--dataset", type=Path, required=True)
    live.add_argument("--split", choices=("DEV", "HOLDOUT"), default="DEV")
    live.add_argument("--repetitions", type=int, default=1)
    live.add_argument("--bundle", default="core-dating-product-combined-v2")
    live.add_argument("--model-config", default="writer-gemini-3-6-flash-low-v1")
    live.add_argument("--case-id", action="append", default=[])
    live.add_argument("--limit", type=int)
    live.add_argument("--order-seed", type=int, default=1)
    live.add_argument("--run-id")
    live.add_argument("--output", type=Path)
    live.add_argument("--allow-holdout", action="store_true")
    live.add_argument(
        "--execute",
        action="store_true",
        help="Authorize provider calls. Without this flag the command is a dry run.",
    )
    chapter_live = subparsers.add_parser("run-chapter-live")
    chapter_live.add_argument("--dataset", type=Path, required=True)
    chapter_live.add_argument("--scenario-id", required=True)
    chapter_live.add_argument("--bundle", default="core-dating-product-combined-v2")
    chapter_live.add_argument("--prompt-label", default="production")
    chapter_live.add_argument("--model-config", default="writer-gemini-3-6-flash-low-v1")
    chapter_live.add_argument("--run-id")
    chapter_live.add_argument("--output", type=Path)
    chapter_live.add_argument(
        "--execute",
        action="store_true",
        help="Authorize the 15-turn provider run. Without this flag the command is a dry run.",
    )
    split_chapter_live = subparsers.add_parser("run-split-chapter-live")
    split_chapter_live.add_argument("--dataset", type=Path, required=True)
    split_chapter_live.add_argument("--scenario-id", required=True)
    split_chapter_live.add_argument(
        "--prompt-label", default=DEFAULT_SPLIT_PROMPT_LABEL
    )
    split_chapter_live.add_argument(
        "--assessor-prompt-version", default=DEFAULT_ASSESSOR_PROMPT_VERSION
    )
    split_chapter_live.add_argument("--run-id")
    split_chapter_live.add_argument("--output", type=Path)
    split_chapter_live.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize split dialogue, assessment, and final provider calls. "
            "Without this flag the command is a dry run."
        ),
    )
    first_date_live = subparsers.add_parser("run-first-date-live")
    first_date_live.add_argument("--dataset", type=Path, required=True)
    first_date_live.add_argument("--scenario-id", required=True)
    first_date_live.add_argument(
        "--prompt-label", default=DEFAULT_SPLIT_PROMPT_LABEL
    )
    first_date_live.add_argument(
        "--assessor-prompt-version", default=DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    )
    first_date_live.add_argument("--run-id")
    first_date_live.add_argument("--output", type=Path)
    first_date_live.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize first-date dialogue, assessment, and final provider calls. "
            "Without this flag the command is a dry run."
        ),
    )
    first_date_prompt_sync = subparsers.add_parser(
        "sync-langfuse-first-date-prompts"
    )
    first_date_prompt_sync.add_argument("--label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    first_date_prompt_sync.add_argument(
        "--assessor-prompt-version", default=DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    )
    first_date_dataset_sync = subparsers.add_parser(
        "sync-langfuse-first-date-dataset"
    )
    first_date_dataset_sync.add_argument("--dataset", type=Path, required=True)
    sync = subparsers.add_parser("sync-langfuse-dataset")
    sync.add_argument("--dataset", type=Path, required=True)
    prompt_sync = subparsers.add_parser("sync-langfuse-prompts")
    prompt_sync.add_argument("--bundle", default="core-dating-product-combined-v2")
    prompt_sync.add_argument("--label", default="production")
    split_prompt_sync = subparsers.add_parser("sync-langfuse-split-prompts")
    split_prompt_sync.add_argument("--label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    split_prompt_sync.add_argument(
        "--assessor-prompt-version", default=DEFAULT_ASSESSOR_PROMPT_VERSION
    )
    split_dataset_sync = subparsers.add_parser("sync-langfuse-split-dataset")
    split_dataset_sync.add_argument("--dataset", type=Path, required=True)
    subparsers.add_parser("sync-langfuse-score-configs")
    queue_sync = subparsers.add_parser("sync-langfuse-annotation-queue")
    queue_sync.add_argument("--queue-name", default=TRANSCRIPT_REVIEW_QUEUE_NAME)
    queue_push = subparsers.add_parser("push-annotation-queue")
    queue_push.add_argument("--run", type=Path, action="append", required=True)
    queue_push.add_argument("--queue-name", default=TRANSCRIPT_REVIEW_QUEUE_NAME)
    queue_push.add_argument(
        "--object-type",
        choices=("TRACE", "OBSERVATION", "SESSION"),
        default=DEFAULT_OBJECT_TYPE,
    )
    judge_report = subparsers.add_parser("judge-report")
    judge_report.add_argument("--run", type=Path, action="append", required=True)
    subparsers.add_parser("verify-judge-evaluators")
    ab = subparsers.add_parser("run-ab")
    ab.add_argument("--dataset", type=Path, required=True)
    ab.add_argument("--split", choices=("DEV", "HOLDOUT"), default="DEV")
    ab.add_argument("--repetitions", type=int, default=1)
    ab.add_argument("--baseline-bundle", default="core-dating-product-combined-v2")
    ab.add_argument("--candidate-bundle", default="core-dating-product-combined-v3")
    ab.add_argument("--baseline-label", default="production")
    ab.add_argument("--candidate-label")
    ab.add_argument("--model-config", default="writer-gemini-3-6-flash-low-v1")
    ab.add_argument("--case-id", action="append", default=[])
    ab.add_argument("--limit", type=int, default=5)
    ab.add_argument("--order-seed", type=int, default=1)
    ab.add_argument("--blind-seed", type=int, default=1)
    ab.add_argument("--experiment-id")
    ab.add_argument("--hypothesis", required=True)
    ab.add_argument("--output", type=Path)
    ab.add_argument("--allow-holdout", action="store_true")
    ab.add_argument(
        "--allow-experimental-baseline",
        action="store_true",
        help=(
            "Allow a repository bundle other than the Golden manifest bundle as the "
            "baseline for a chained, non-promotional experiment."
        ),
    )
    ab.add_argument(
        "--execute",
        action="store_true",
        help="Authorize both A/B arms. Without this flag the command is a dry run.",
    )
    model_ab = subparsers.add_parser("run-model-ab")
    model_ab.add_argument("--dataset", type=Path, required=True)
    model_ab.add_argument("--split", choices=("DEV", "HOLDOUT"), default="DEV")
    model_ab.add_argument("--repetitions", type=int, default=20)
    model_ab.add_argument("--baseline-bundle", default="core-dating-product-combined-v2")
    model_ab.add_argument(
        "--candidate-bundle",
        default="core-dating-product-v2-minimal-v1",
    )
    model_ab.add_argument(
        "--baseline-model-config",
        default="writer-gemini-3-6-flash-low-v1",
    )
    model_ab.add_argument(
        "--candidate-model-config",
        default="writer-gemini-3-6-flash-minimal-v1",
    )
    model_ab.add_argument("--baseline-label")
    model_ab.add_argument("--candidate-label")
    model_ab.add_argument("--case-id", action="append", default=[])
    model_ab.add_argument("--limit", type=int, default=1)
    model_ab.add_argument("--order-seed", type=int, default=1)
    model_ab.add_argument("--experiment-id")
    model_ab.add_argument("--hypothesis", required=True)
    model_ab.add_argument("--output", type=Path)
    model_ab.add_argument("--allow-holdout", action="store_true")
    model_ab.add_argument(
        "--execute",
        action="store_true",
        help="Authorize both model A/B arms. Without this flag the command is a dry run.",
    )
    return parser


def _load_candidates(path: Path) -> dict[str, object]:
    candidates: dict[str, object] = {}
    for line_no, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict) or set(value) != {"caseId", "payload"}:
            raise ValueError(f"candidate line {line_no} must contain caseId and payload")
        case_id = value["caseId"]
        if not isinstance(case_id, str) or not case_id:
            raise ValueError(f"candidate line {line_no} has invalid caseId")
        if case_id in candidates:
            raise ValueError(f"duplicate candidate caseId: {case_id}")
        candidates[case_id] = value["payload"]
    return candidates


def _dataset_summary(snapshot) -> dict[str, Any]:
    counts = Counter(case.case_type.value for case in snapshot.cases)
    holdout = sum(case.split is GoldenSplit.HOLDOUT for case in snapshot.cases)
    return {
        "datasetId": snapshot.manifest.dataset_id,
        "version": snapshot.manifest.version,
        "status": snapshot.manifest.status,
        "manifestHash": snapshot.manifest_hash,
        "caseCount": len(snapshot.cases),
        "caseCounts": dict(sorted(counts.items())),
        "holdoutCount": holdout,
        "holdoutRatio": holdout / len(snapshot.cases),
        "deterministicEvaluatorVersion": snapshot.manifest.deterministic_evaluator_version,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        project_root = Path(__file__).parents[3]
        if args.command == "sync-langfuse-split-prompts":
            load_dotenv(project_root / ".env")
            results = LangfuseSplitPromptGateway.from_environment().sync_all(
                assessor_prompt_version=args.assessor_prompt_version,
                project_root=project_root,
                label=args.label,
            )
            print(
                json.dumps(
                    {
                        "syncStatus": "COMPLETED",
                        "label": args.label,
                        "prompts": [result.as_dict() for result in results],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "sync-langfuse-first-date-prompts":
            load_dotenv(project_root / ".env")
            results = LangfuseFirstDatePromptGateway.from_environment().sync_all(
                project_root=project_root,
                label=args.label,
                assessor_prompt_version=args.assessor_prompt_version,
            )
            print(
                json.dumps(
                    {
                        "syncStatus": "COMPLETED",
                        "label": args.label,
                        "prompts": [result.as_dict() for result in results],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command in {"run-first-date-live", "sync-langfuse-first-date-dataset"}:
            first_date_snapshot = load_first_date_golden(args.dataset)
            if args.command == "run-first-date-live":
                return _run_first_date_live(args, first_date_snapshot)
            load_dotenv(project_root / ".env")
            langfuse = LangfuseEvaluationGateway.from_environment()
            result = LangfuseSplitDatasetGateway(
                langfuse.client
            ).sync_first_date_dev_dataset(first_date_snapshot)
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command in {
            "validate-split-chapter-dataset",
            "sync-langfuse-split-dataset",
            "run-split-chapter-live",
        }:
            split_snapshot = SplitGoldenDatasetLoader().load(args.dataset)
            if args.command == "validate-split-chapter-dataset":
                outcome_counts = Counter(
                    scenario.expectation.outcome.value
                    for scenario in split_snapshot.scenarios
                )
                print(
                    json.dumps(
                        {
                            "datasetId": split_snapshot.manifest.dataset_id,
                            "version": split_snapshot.manifest.version,
                            "status": split_snapshot.manifest.status,
                            "manifestHash": split_snapshot.manifest_hash,
                            "scenarioCount": len(split_snapshot.scenarios),
                            "outcomeCounts": dict(sorted(outcome_counts.items())),
                            "promptVersions": dict(
                                split_snapshot.manifest.prompt_versions
                            ),
                            "modelConfigVersions": dict(
                                split_snapshot.manifest.model_config_versions
                            ),
                            "scenarioIds": [
                                scenario.scenario_id
                                for scenario in split_snapshot.scenarios
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            if args.command == "run-split-chapter-live":
                return _run_split_chapter_live(args, split_snapshot)
            load_dotenv(project_root / ".env")
            langfuse = LangfuseEvaluationGateway.from_environment()
            result = LangfuseSplitDatasetGateway(
                langfuse.client
            ).sync_dev_dataset(split_snapshot)
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-prompts":
            load_dotenv(project_root / ".env")
            result = LangfusePromptGateway.from_environment().sync_bundle(
                project_root=project_root,
                bundle_version=args.bundle,
                label=args.label,
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-score-configs":
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            result = LangfuseScoreConfigCatalog(gateway.client).sync()
            gateway.flush()
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-annotation-queue":
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            # The queue is created with the rubric attached, so the score configs have
            # to exist first; syncing them here keeps the two from drifting apart.
            catalog = LangfuseScoreConfigCatalog(gateway.client).sync()
            result = TranscriptReviewQueue(
                gateway.client, queue_name=args.queue_name
            ).ensure(score_config_ids=dict(catalog.config_ids))
            gateway.flush()
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "push-annotation-queue":
            items = review_items_from_run_directories(args.run)
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            catalog = LangfuseScoreConfigCatalog(gateway.client).sync()
            queue = TranscriptReviewQueue(gateway.client, queue_name=args.queue_name)
            ensured = queue.ensure(score_config_ids=dict(catalog.config_ids))
            result = queue.enqueue(
                queue_id=ensured.queue_id,
                items=items,
                object_type=args.object_type,
            )
            gateway.flush()
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "judge-report":
            definitions = load_judge_evaluators()
            dimensions = tuple(d.score_name for d in definitions)
            # Read every artifact before touching the network so a bad path fails without
            # credentials, the same ordering push-annotation-queue uses.
            runs = []
            for run_dir in args.run:
                summary_path = Path(run_dir) / "summary.json"
                if not summary_path.is_file():
                    raise JudgeReportError(f"run summary not found: {summary_path}")
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                runs.append((summary, read_scorable_turns(Path(run_dir))))

            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            verdicts = []
            for summary, turns in runs:
                trace_ids = list(summary.get("traceIds") or ())
                scores = read_observation_scores(
                    gateway.client,
                    trace_ids=trace_ids,
                    dimensions=frozenset(dimensions),
                )
                verdicts.append(
                    build_run_verdict(
                        run_id=str(summary.get("runId", "")),
                        scenario_id=str(summary.get("scenarioId", "")),
                        turns=turns,
                        scores=scores,
                        dimensions=dimensions,
                    )
                )
            gateway.flush()
            incomplete = sum(
                1 for v in verdicts for d in v.dimensions if d.status == "INCOMPLETE"
            )
            print(
                json.dumps(
                    {
                        "runs": [v.as_dict() for v in verdicts],
                        "incompleteDimensions": incomplete,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "verify-judge-evaluators":
            definitions = load_judge_evaluators()
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            results = verify_judge_evaluators(gateway.client, definitions=definitions)
            drifted = [r for r in results if r.status != "MATCH"]
            print(
                json.dumps(
                    {
                        "evaluators": [r.as_dict() for r in results],
                        "status": "MATCH" if not drifted else "DRIFTED",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if drifted else 0

        if args.command == "sync-langfuse-chapter-draft":
            snapshot = GoldenChapterDatasetLoader().load(args.dataset)
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            result = LangfuseChapterDraftService(gateway.client).publish(
                snapshot=snapshot,
                dataset_name=args.draft_name,
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "import-langfuse-chapter-draft":
            snapshot = GoldenChapterDatasetLoader().load(args.base_dataset)
            output = args.output or default_import_directory(
                args.base_dataset,
                args.new_version,
            )
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            result = LangfuseChapterDraftService(gateway.client).import_as_new_version(
                base_snapshot=snapshot,
                output_directory=output,
                new_version=args.new_version,
                dataset_name=args.draft_name,
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command in {"validate-chapter-dataset", "run-chapter-live"}:
            chapter_snapshot = GoldenChapterDatasetLoader().load(args.dataset)
            if args.command == "validate-chapter-dataset":
                outcome_counts = Counter(
                    scenario.expectation.outcome.value
                    for scenario in chapter_snapshot.scenarios
                )
                print(
                    json.dumps(
                        {
                            "datasetId": chapter_snapshot.manifest.dataset_id,
                            "version": chapter_snapshot.manifest.version,
                            "status": chapter_snapshot.manifest.status,
                            "manifestHash": chapter_snapshot.manifest_hash,
                            "scenarioCount": len(chapter_snapshot.scenarios),
                            "outcomeCounts": dict(sorted(outcome_counts.items())),
                            "scenarioIds": [
                                scenario.scenario_id
                                for scenario in chapter_snapshot.scenarios
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            return _run_chapter_live(args, chapter_snapshot)

        snapshot = GoldenDatasetLoader().load(args.dataset)
        if args.command == "validate-dataset":
            print(json.dumps(_dataset_summary(snapshot), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-dataset":
            load_dotenv(Path(__file__).parents[3] / ".env")
            result = LangfuseEvaluationGateway.from_environment().sync_dev_dataset(snapshot)
            print(
                json.dumps(
                    {"syncStatus": "COMPLETED", **result.as_dict()},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "run-live":
            return _run_live(args, snapshot)

        if args.command == "run-ab":
            return _run_ab(args, snapshot)

        if args.command == "run-model-ab":
            return _run_model_ab(args, snapshot)

        split = None if args.split == "ALL" else GoldenSplit(args.split)
        target_cases = snapshot.cases_for_split(split)
        candidates = _load_candidates(args.candidates)
        target_ids = {case.case_id for case in target_cases}
        if set(candidates) != target_ids:
            missing = sorted(target_ids - set(candidates))
            unknown = sorted(set(candidates) - target_ids)
            raise ValueError(f"candidate coverage mismatch; missing={missing}, unknown={unknown}")
        evaluator = DeterministicTurnEvaluator(
            version=snapshot.manifest.deterministic_evaluator_version
        )
        results = [evaluator.evaluate(case, candidates[case.case_id]) for case in target_cases]
        failure_count = sum(
            result.deterministic_status is DeterministicStatus.FAIL for result in results
        )
        violation_taxonomy = Counter(
            violation.split(":", 1)[0]
            for result in results
            for violation in (*result.blocking_violations, *result.quality_violations)
        )
        report = {
            **_dataset_summary(snapshot),
            "split": args.split,
            "evaluatedCases": len(results),
            "deterministicPassed": len(results) - failure_count,
            "deterministicFailed": failure_count,
            "violationTaxonomy": dict(sorted(violation_taxonomy.items())),
            "results": [result.as_dict() for result in results],
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1 if failure_count else 0
    except (
        AnnotationQueueError,
        JudgeEvaluatorError,
        JudgeReportError,
        JudgeScoreError,
        GoldenDatasetError,
        GoldenChapterDatasetError,
        LangfuseEvaluationError,
        LangfusePromptError,
        LangfuseSplitDatasetError,
        LangfuseSplitPromptError,
        SplitGoldenDatasetError,
        ValueError,
        OSError,
        json.JSONDecodeError,
    ) as error:
        print(json.dumps({"runStatus": "INVALID", "error": str(error)}, ensure_ascii=False))
        return 2


def _run_chapter_live(args: argparse.Namespace, snapshot) -> int:
    project_root = Path(__file__).parents[3]
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown chapter Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id()
    request = ChapterLiveEvaluationRequest(
        run_id=run_id,
        scenario_id=args.scenario_id,
        bundle_version=args.bundle,
    )
    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        args.model_config
    )
    bundle = LocalPromptRegistry(project_root / "data" / "prompts").resolve(args.bundle)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        bundle.persona_revision
    )
    manifest = snapshot.manifest
    if bundle.bundle_version != manifest.prompt_bundle_version:
        raise ValueError("prompt bundle differs from the chapter Golden manifest")
    if bundle.persona_revision != manifest.persona_revision:
        raise ValueError("prompt bundle persona differs from the chapter Golden manifest")
    if persona.revision != manifest.persona_revision:
        raise ValueError("resolved persona differs from the chapter Golden manifest")
    if bundle.rule_set_version != manifest.relationship_rule_set_version:
        raise ValueError("prompt rule set differs from the chapter Golden manifest")
    if model_config.config_version != manifest.model_config_version:
        raise ValueError("writer model config differs from the chapter Golden manifest")
    if bundle.model_config_version != model_config.config_version:
        raise ValueError("prompt bundle and writer model config versions differ")
    output = args.output or project_root / "evaluation-runs" / run_id
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": manifest.dataset_id,
                    "datasetVersion": manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "expectedPassTurnRange": (
                        {
                            "min": scenario.expectation.expected_pass_turn_range[0],
                            "max": scenario.expectation.expected_pass_turn_range[1],
                        }
                        if scenario.expectation.expected_pass_turn_range is not None
                        else None
                    ),
                    "plannedTurns": len(scenario.turns),
                    "maximumProviderCallsWithRepair": len(scenario.turns) * 2,
                    "promptBundleVersion": bundle.bundle_version,
                    "promptBundleDigest": bundle.source_digest,
                    "langfusePromptLabel": args.prompt_label,
                    "personaRevision": persona.revision,
                    "personaDigest": persona.source_digest,
                    "modelConfigVersion": model_config.config_version,
                    "provider": model_config.provider,
                    "configuredModel": model_config.model,
                    "reasoningEffort": model_config.reasoning_effort,
                    "langfuseTracePlanned": True,
                    "output": str(output),
                    "nextAction": (
                        "Add --execute after reviewing this up-to-15-turn early-clear plan."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_dotenv(project_root / ".env")
    api_key = os.environ.get(model_config.api_key_env)
    if not api_key:
        raise ValueError(f"{model_config.api_key_env} is required for chapter live evaluation")
    prompt_gateway = LangfusePromptGateway.from_environment()
    managed_prompt = prompt_gateway.resolve_bundle(
        project_root=project_root,
        bundle_version=request.bundle_version,
        label=args.prompt_label,
    )
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    client = build_author_client(
        config=model_config,
        api_key=api_key,
        langfuse_tracing=True,
        langfuse_prompt=managed_prompt.prompt_client,
    )
    outcome = ChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        client=client,
        model_config=model_config,
        output_directory=output,
        langfuse_gateway=langfuse_gateway,
        managed_prompt_binding=managed_prompt,
    ).run(request)
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_split_chapter_live(args: argparse.Namespace, snapshot) -> int:
    project_root = Path(__file__).parents[3]
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown split Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id().replace("chapter", "split-chapter", 1)
    output = args.output or project_root / "evaluation-runs" / run_id
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    model_configs = {
        role: model_registry.resolve(version)
        for role, version in snapshot.manifest.model_config_versions
    }
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        snapshot.manifest.persona_revision
    )
    budget = split_provider_call_budget(scenario)
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "terminalTurn": scenario.expectation.terminal_turn,
                    "callBudget": budget.as_dict(),
                    "promptLabel": args.prompt_label,
                    "promptVersions": dict(snapshot.manifest.prompt_versions),
                    "personaRevision": persona.revision,
                    "models": {
                        role: {
                            "configVersion": config.config_version,
                            "provider": config.provider,
                            "configuredModel": config.model,
                            "reasoningEffort": config.reasoning_effort,
                            "maxOutputTokens": config.max_output_tokens,
                        }
                        for role, config in model_configs.items()
                    },
                    "assessmentExecution": (
                        "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER"
                    ),
                    "tracePlan": "ONE_TRACE_PER_USER_TURN_SHARED_SESSION",
                    "output": str(output),
                    "nextAction": (
                        "Add --execute after reviewing the role-specific call budget."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_dotenv(project_root / ".env")
    for config in model_configs.values():
        if not os.environ.get(config.api_key_env):
            raise ValueError(
                f"{config.api_key_env} is required for split chapter live evaluation"
            )
    prompt_gateway = LangfuseSplitPromptGateway.from_environment()
    bindings = prompt_gateway.resolve_all(
        project_root=project_root,
        label=args.prompt_label,
        assessor_prompt_version=args.assessor_prompt_version,
    )
    clients = {
        SplitPromptKind.DIALOGUE: build_author_client(
            config=model_configs["DIALOGUE"],
            api_key=os.environ[model_configs["DIALOGUE"].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[SplitPromptKind.DIALOGUE].prompt_client,
        ),
        SplitPromptKind.ASSESSOR: build_author_client(
            config=model_configs["ASSESSOR"],
            api_key=os.environ[model_configs["ASSESSOR"].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[SplitPromptKind.ASSESSOR].prompt_client,
        ),
        SplitPromptKind.FINAL_DIALOGUE: build_author_client(
            config=model_configs["FINAL_DIALOGUE"],
            api_key=os.environ[model_configs["FINAL_DIALOGUE"].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[SplitPromptKind.FINAL_DIALOGUE].prompt_client,
        ),
    }
    pipeline = SplitModelPipeline(
        dialogue_client=clients[SplitPromptKind.DIALOGUE],
        assessor_client=clients[SplitPromptKind.ASSESSOR],
        final_dialogue_client=clients[SplitPromptKind.FINAL_DIALOGUE],
        prompt_compiler=SplitPromptCompiler(
            assessor_prompt_version=args.assessor_prompt_version
        ),
        dialogue_prompt_verifier=bindings[SplitPromptKind.DIALOGUE],
        assessment_prompt_verifier=bindings[SplitPromptKind.ASSESSOR],
        final_dialogue_prompt_verifier=bindings[SplitPromptKind.FINAL_DIALOGUE],
    )
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    outcome = SplitChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=output,
        langfuse_gateway=langfuse_gateway,
        managed_prompt_bindings=bindings,
    ).run(
        SplitChapterLiveEvaluationRequest(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
        )
    )
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_first_date_live(args: argparse.Namespace, snapshot) -> int:
    project_root = Path(__file__).parents[3]
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown first-date Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id().replace("chapter", "first-date", 1)
    output = args.output or project_root / "evaluation-runs" / run_id
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    model_configs = {
        role: model_registry.resolve(version)
        for role, version in FIRST_DATE_MODEL_CONFIG_VERSIONS
    }
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        snapshot.manifest.persona_revision
    )
    budget = first_date_provider_call_budget(scenario)
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "chapterId": snapshot.manifest.chapter_id,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "terminalTurn": scenario.expectation.terminal_turn,
                    "expectedBeatVariant": scenario.expectation.expected_beat_variant,
                    "callBudget": budget.as_dict(),
                    "promptLabel": args.prompt_label,
                    "promptVersions": {
                        **FIRST_DATE_PROMPT_VERSIONS,
                        "ASSESSOR": args.assessor_prompt_version,
                    },
                    "personaRevision": persona.revision,
                    "models": {
                        role: {
                            "configVersion": config.config_version,
                            "provider": config.provider,
                            "configuredModel": config.model,
                            "reasoningEffort": config.reasoning_effort,
                            "maxOutputTokens": config.max_output_tokens,
                        }
                        for role, config in model_configs.items()
                    },
                    "assessmentExecution": (
                        "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER"
                    ),
                    "tracePlan": "ONE_TRACE_PER_USER_TURN_SHARED_SESSION",
                    "output": str(output),
                    "nextAction": (
                        "Add --execute after reviewing the role-specific call budget."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_dotenv(project_root / ".env")
    for config in model_configs.values():
        if not os.environ.get(config.api_key_env):
            raise ValueError(
                f"{config.api_key_env} is required for first-date live evaluation"
            )
    prompt_gateway = LangfuseFirstDatePromptGateway.from_environment()
    bindings = prompt_gateway.resolve_all(
        project_root=project_root,
        label=args.prompt_label,
        assessor_prompt_version=args.assessor_prompt_version,
    )
    clients = {
        kind: build_author_client(
            config=model_configs[kind.value],
            api_key=os.environ[model_configs[kind.value].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[kind].prompt_client,
        )
        for kind in SplitPromptKind
    }
    contract = first_date_contract()
    assets = load_chapter_assets(
        contract.chapter_id, directory=project_root / "data" / "chapters"
    )
    pipeline = SplitModelPipeline(
        dialogue_client=clients[SplitPromptKind.DIALOGUE],
        assessor_client=clients[SplitPromptKind.ASSESSOR],
        final_dialogue_client=clients[SplitPromptKind.FINAL_DIALOGUE],
        contract=contract,
        assets=assets,
        prompt_compiler=SplitPromptCompiler(
            first_date_assessor_prompt_version=args.assessor_prompt_version
        ),
        dialogue_prompt_verifier=bindings[SplitPromptKind.DIALOGUE],
        assessment_prompt_verifier=bindings[SplitPromptKind.ASSESSOR],
        final_dialogue_prompt_verifier=bindings[SplitPromptKind.FINAL_DIALOGUE],
    )
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    outcome = FirstDateChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=output,
        langfuse_gateway=langfuse_gateway,
        managed_prompt_bindings=bindings,
        contract=contract,
        assets=assets,
    ).run(
        SplitChapterLiveEvaluationRequest(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
        )
    )
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_live(args: argparse.Namespace, snapshot) -> int:
    project_root = Path(__file__).parents[3]
    run_id = args.run_id or _new_run_id()
    request = LiveEvaluationRequest(
        run_id=run_id,
        split=GoldenSplit(args.split),
        repetitions=args.repetitions,
        bundle_version=args.bundle,
        case_ids=tuple(args.case_id),
        limit=args.limit,
        order_seed=args.order_seed,
        allow_holdout=args.allow_holdout,
    )
    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        args.model_config
    )
    bundle = LocalPromptRegistry(project_root / "data" / "prompts").resolve(request.bundle_version)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        bundle.persona_revision
    )
    if bundle.model_config_version != model_config.config_version:
        raise ValueError("prompt bundle and writer model config versions differ")
    if bundle.persona_revision != snapshot.manifest.persona_revision:
        raise ValueError("prompt bundle persona differs from Golden dataset persona")
    if persona.revision != snapshot.manifest.persona_revision:
        raise ValueError("resolved persona differs from Golden dataset persona")
    if bundle.rule_set_version != snapshot.manifest.relationship_rule_set_version:
        raise ValueError("prompt bundle rule set differs from Golden dataset rule set")
    split_cases = snapshot.cases_for_split(request.split)
    available_ids = {case.case_id for case in split_cases}
    if request.case_ids:
        unknown = sorted(set(request.case_ids) - available_ids)
        if unknown:
            raise ValueError(f"case IDs are not in the selected split: {unknown}")
        selected_count = len(request.case_ids)
    else:
        selected_count = len(split_cases)
    if request.limit is not None:
        selected_count = min(selected_count, request.limit)
    output = args.output or project_root / "evaluation-runs" / run_id
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "split": request.split.value,
                    "selectedCases": selected_count,
                    "repetitions": request.repetitions,
                    "plannedExecutions": selected_count * request.repetitions,
                    "maximumProviderCallsWithRepair": (selected_count * request.repetitions * 2),
                    "promptBundleVersion": request.bundle_version,
                    "promptBundleDigest": bundle.source_digest,
                    "personaRevision": persona.revision,
                    "personaDigest": persona.source_digest,
                    "modelConfigVersion": model_config.config_version,
                    "provider": model_config.provider,
                    "configuredModel": model_config.model,
                    "reasoningEffort": model_config.reasoning_effort,
                    "output": str(output),
                    "nextAction": "Add --execute after reviewing this plan.",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_dotenv(project_root / ".env")
    key_name = model_config.api_key_env
    api_key = os.environ.get(key_name)
    if not api_key:
        raise ValueError(f"{key_name} is required; copy .env.example to .env and set the key")
    prompt_gateway = LangfusePromptGateway.from_environment()
    managed_prompt = prompt_gateway.resolve_bundle(
        project_root=project_root,
        bundle_version=request.bundle_version,
    )
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    client = build_author_client(
        config=model_config,
        api_key=api_key,
        langfuse_tracing=True,
        langfuse_prompt=managed_prompt.prompt_client,
    )
    outcome = LiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        client=client,
        model_config=model_config,
        output_directory=output,
        langfuse_gateway=langfuse_gateway,
        managed_prompt_binding=managed_prompt,
    ).run(request)
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["runStatus"] == "COMPLETED" else 1


def _run_ab(args: argparse.Namespace, snapshot) -> int:
    project_root = Path(__file__).parents[3]
    experiment_id = args.experiment_id or _new_ab_experiment_id()
    split = GoldenSplit(args.split)
    if split is GoldenSplit.HOLDOUT and not args.allow_holdout:
        raise ValueError("HOLDOUT execution requires --allow-holdout")
    if args.repetitions < 1:
        raise ValueError("repetitions must be positive")
    if args.limit is not None and args.limit < 1:
        raise ValueError("limit must be positive")
    if len(args.case_id) != len(set(args.case_id)):
        raise ValueError("case IDs must be unique")
    if args.baseline_bundle == args.candidate_bundle:
        raise ValueError("baseline and candidate bundle versions must differ")

    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        args.model_config
    )
    prompt_registry = LocalPromptRegistry(project_root / "data" / "prompts")
    persona_registry = LocalPersonaRegistry(project_root / "data" / "personas")
    baseline_bundle = prompt_registry.resolve(args.baseline_bundle)
    candidate_bundle = prompt_registry.resolve(args.candidate_bundle)
    baseline_persona = persona_registry.resolve(baseline_bundle.persona_revision)
    candidate_persona = persona_registry.resolve(candidate_bundle.persona_revision)
    experimental_baseline = (
        baseline_bundle.bundle_version != snapshot.manifest.prompt_bundle_version
    )
    changed_components = _validate_ab_pins(
        snapshot=snapshot,
        model_config=model_config,
        baseline_bundle=baseline_bundle,
        candidate_bundle=candidate_bundle,
        baseline_persona=baseline_persona,
        candidate_persona=candidate_persona,
        allow_experimental_baseline=args.allow_experimental_baseline,
    )
    selected_ids = _selected_case_ids(
        snapshot=snapshot,
        split=split,
        case_ids=tuple(args.case_id),
        limit=args.limit,
    )
    output = args.output or project_root / "evaluation-runs" / experiment_id
    if output.exists():
        raise ValueError(f"A/B evaluation output already exists: {output}")
    candidate_label = args.candidate_label or args.candidate_bundle
    arm_order = ["baseline", "candidate"]
    random.Random(args.order_seed).shuffle(arm_order)
    planned_per_arm = len(selected_ids) * args.repetitions
    dry_run = {
        "runStatus": "DRY_RUN",
        "executionAuthorized": False,
        "experimentId": experiment_id,
        "hypothesis": args.hypothesis,
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "manifestHash": snapshot.manifest_hash,
        "split": split.value,
        "caseIds": list(selected_ids),
        "repetitions": args.repetitions,
        "armOrder": arm_order,
        "plannedExecutionsPerArm": planned_per_arm,
        "plannedExecutionsTotal": planned_per_arm * 2,
        "maximumProviderCallsWithRepair": planned_per_arm * 4,
        "changedPromptComponents": changed_components,
        "experimentalBaseline": experimental_baseline,
        "baseline": {
            "bundle": baseline_bundle.bundle_version,
            "bundleDigest": baseline_bundle.source_digest,
            "langfuseLabel": args.baseline_label,
        },
        "candidate": {
            "bundle": candidate_bundle.bundle_version,
            "bundleDigest": candidate_bundle.source_digest,
            "langfuseLabel": candidate_label,
        },
        "modelConfigVersion": model_config.config_version,
        "provider": model_config.provider,
        "configuredModel": model_config.model,
        "reasoningEffort": model_config.reasoning_effort,
        "output": str(output),
        "promotionEligible": False,
        "nextAction": "Add --execute after reviewing this paired plan.",
    }
    if not args.execute:
        print(json.dumps(dry_run, ensure_ascii=False, indent=2))
        return 0

    load_dotenv(project_root / ".env")
    api_key = os.environ.get(model_config.api_key_env)
    if not api_key:
        raise ValueError(
            f"{model_config.api_key_env} is required; copy .env.example to .env and set the key"
        )
    prompt_gateway = LangfusePromptGateway.from_environment()
    bindings = {
        "baseline": prompt_gateway.resolve_bundle(
            project_root=project_root,
            bundle_version=baseline_bundle.bundle_version,
            label=args.baseline_label,
        ),
        "candidate": prompt_gateway.resolve_bundle(
            project_root=project_root,
            bundle_version=candidate_bundle.bundle_version,
            label=candidate_label,
        ),
    }
    bundles = {"baseline": baseline_bundle, "candidate": candidate_bundle}
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    outcomes = {}
    for arm in arm_order:
        binding = bindings[arm]
        client = build_author_client(
            config=model_config,
            api_key=api_key,
            langfuse_tracing=True,
            langfuse_prompt=binding.prompt_client,
        )
        request = LiveEvaluationRequest(
            run_id=f"{experiment_id}-{arm}",
            split=split,
            repetitions=args.repetitions,
            bundle_version=bundles[arm].bundle_version,
            case_ids=selected_ids,
            limit=None,
            order_seed=args.order_seed,
            allow_holdout=args.allow_holdout,
            experiment_id=experiment_id,
            arm=arm,
        )
        outcomes[arm] = LiveEvaluationRunner(
            project_root=project_root,
            snapshot=snapshot,
            client=client,
            model_config=model_config,
            output_directory=output / arm,
            langfuse_gateway=langfuse_gateway,
            managed_prompt_binding=binding,
        ).run(request)

    comparison = build_ab_comparison(
        experiment_id=experiment_id,
        hypothesis=args.hypothesis,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
    )
    comparison["armExecutionOrder"] = arm_order
    comparison["changedPromptComponents"] = changed_components
    comparison["experimentalBaseline"] = experimental_baseline
    write_ab_artifacts(
        output_directory=output,
        comparison=comparison,
        snapshot=snapshot,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
        blind_seed=args.blind_seed,
    )
    print(
        json.dumps(
            {
                "runStatus": "COMPLETED",
                "experimentId": experiment_id,
                "automaticRecommendation": comparison["automaticRecommendation"],
                "promotionEligible": comparison["promotionEligible"],
                "pairedOutcomeCounts": comparison["pairedOutcomeCounts"],
                "baseline": comparison["arms"]["baseline"]["summary"],
                "candidate": comparison["arms"]["candidate"]["summary"],
                "outputDirectory": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    successful_recommendations = {
        "ADVANCE_TO_FULL_DEV",
        "ADVANCE_TO_DEV_X3",
        "READY_FOR_QUALITY_REVIEW",
    }
    return 0 if comparison["automaticRecommendation"] in successful_recommendations else 1


def _run_model_ab(args: argparse.Namespace, snapshot) -> int:
    project_root = Path(__file__).parents[3]
    experiment_id = args.experiment_id or _new_model_ab_experiment_id()
    split = GoldenSplit(args.split)
    if split is GoldenSplit.HOLDOUT and not args.allow_holdout:
        raise ValueError("HOLDOUT execution requires --allow-holdout")
    if args.repetitions < 1:
        raise ValueError("repetitions must be positive")
    if args.limit is not None and args.limit < 1:
        raise ValueError("limit must be positive")
    if len(args.case_id) != len(set(args.case_id)):
        raise ValueError("case IDs must be unique")

    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    configs = {
        "baseline": model_registry.resolve(args.baseline_model_config),
        "candidate": model_registry.resolve(args.candidate_model_config),
    }
    prompt_registry = LocalPromptRegistry(project_root / "data" / "prompts")
    persona_registry = LocalPersonaRegistry(project_root / "data" / "personas")
    bundles = {
        "baseline": prompt_registry.resolve(args.baseline_bundle),
        "candidate": prompt_registry.resolve(args.candidate_bundle),
    }
    personas = {
        arm: persona_registry.resolve(bundle.persona_revision)
        for arm, bundle in bundles.items()
    }
    prompt_control = _validate_model_ab_pins(
        project_root=project_root,
        snapshot=snapshot,
        configs=configs,
        bundles=bundles,
        personas=personas,
    )
    selected_ids = _selected_case_ids(
        snapshot=snapshot,
        split=split,
        case_ids=tuple(args.case_id),
        limit=args.limit,
    )
    output = args.output or project_root / "evaluation-runs" / experiment_id
    if output.exists():
        raise ValueError(f"model A/B evaluation output already exists: {output}")

    arm_order = ["baseline", "candidate"]
    random.Random(args.order_seed).shuffle(arm_order)
    labels = {
        "baseline": _model_ab_langfuse_label(
            requested=args.baseline_label,
            experiment_id=experiment_id,
            arm="baseline",
        ),
        "candidate": _model_ab_langfuse_label(
            requested=args.candidate_label,
            experiment_id=experiment_id,
            arm="candidate",
        ),
    }
    planned_per_arm = len(selected_ids) * args.repetitions
    dry_run = {
        "runStatus": "DRY_RUN",
        "executionAuthorized": False,
        "experimentId": experiment_id,
        "hypothesis": args.hypothesis,
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "manifestHash": snapshot.manifest_hash,
        "split": split.value,
        "caseIds": list(selected_ids),
        "repetitions": args.repetitions,
        "armOrder": arm_order,
        "plannedExecutionsPerArm": planned_per_arm,
        "plannedExecutionsTotal": planned_per_arm * 2,
        "maximumProviderCallsWithRepair": planned_per_arm * 4,
        "controlledVariable": "reasoningEffort",
        "promptControl": prompt_control,
        "baseline": {
            "bundle": bundles["baseline"].bundle_version,
            "modelConfigVersion": configs["baseline"].config_version,
            "reasoningEffort": configs["baseline"].reasoning_effort,
            "langfuseLabel": labels["baseline"],
        },
        "candidate": {
            "bundle": bundles["candidate"].bundle_version,
            "modelConfigVersion": configs["candidate"].config_version,
            "reasoningEffort": configs["candidate"].reasoning_effort,
            "langfuseLabel": labels["candidate"],
        },
        "output": str(output),
        "promotionEligible": False,
        "nextAction": "Add --execute after reviewing this controlled model A/B plan.",
    }
    if not args.execute:
        print(json.dumps(dry_run, ensure_ascii=False, indent=2))
        return 0

    load_dotenv(project_root / ".env")
    api_keys: dict[str, str] = {}
    for arm, config in configs.items():
        api_key = os.environ.get(config.api_key_env)
        if not api_key:
            raise ValueError(
                f"{config.api_key_env} is required; copy .env.example to .env and set the key"
            )
        api_keys[arm] = api_key

    prompt_gateway = LangfusePromptGateway.from_environment()
    sync_results = {
        arm: prompt_gateway.sync_bundle(
            project_root=project_root,
            bundle_version=bundles[arm].bundle_version,
            label=labels[arm],
        )
        for arm in ("baseline", "candidate")
    }
    bindings = {
        arm: prompt_gateway.resolve_bundle(
            project_root=project_root,
            bundle_version=bundles[arm].bundle_version,
            label=labels[arm],
        )
        for arm in ("baseline", "candidate")
    }
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    outcomes = {}
    for arm in arm_order:
        config = configs[arm]
        client = build_author_client(
            config=config,
            api_key=api_keys[arm],
            langfuse_tracing=True,
            langfuse_prompt=bindings[arm].prompt_client,
        )
        request = LiveEvaluationRequest(
            run_id=f"{experiment_id}-{arm}",
            split=split,
            repetitions=args.repetitions,
            bundle_version=bundles[arm].bundle_version,
            case_ids=selected_ids,
            limit=None,
            order_seed=args.order_seed,
            allow_holdout=args.allow_holdout,
            experiment_id=experiment_id,
            arm=arm,
        )
        outcomes[arm] = LiveEvaluationRunner(
            project_root=project_root,
            snapshot=snapshot,
            client=client,
            model_config=config,
            output_directory=output / arm,
            langfuse_gateway=langfuse_gateway,
            managed_prompt_binding=bindings[arm],
        ).run(request)

    comparison = build_model_ab_comparison(
        experiment_id=experiment_id,
        hypothesis=args.hypothesis,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
    )
    comparison["armExecutionOrder"] = arm_order
    comparison["langfusePromptSync"] = {
        arm: sync_result.as_dict() for arm, sync_result in sync_results.items()
    }
    write_model_ab_artifacts(
        output_directory=output,
        comparison=comparison,
        snapshot=snapshot,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
    )
    print(
        json.dumps(
            {
                "runStatus": "COMPLETED",
                "experimentId": experiment_id,
                "automaticRecommendation": comparison["automaticRecommendation"],
                "promotionEligible": comparison["promotionEligible"],
                "promptControl": comparison["promptControl"],
                "gates": comparison["gates"],
                "baseline": comparison["arms"]["baseline"]["summary"],
                "candidate": comparison["arms"]["candidate"]["summary"],
                "outputDirectory": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if comparison["automaticRecommendation"] == "READY_FOR_HUMAN_QUALITY_REVIEW" else 1


def _selected_case_ids(
    *, snapshot, split: GoldenSplit, case_ids: tuple[str, ...], limit: int | None
) -> tuple[str, ...]:
    available = snapshot.cases_for_split(split)
    available_by_id = {case.case_id: case for case in available}
    if case_ids:
        unknown = sorted(set(case_ids) - set(available_by_id))
        if unknown:
            raise ValueError(f"case IDs are not in the selected split: {unknown}")
        selected = case_ids
    else:
        selected = tuple(sorted(available_by_id))
    if limit is not None:
        selected = selected[:limit]
    if not selected:
        raise ValueError("A/B evaluation selection contains no cases")
    return selected


def _validate_ab_pins(
    *,
    snapshot,
    model_config,
    baseline_bundle,
    candidate_bundle,
    baseline_persona,
    candidate_persona,
    allow_experimental_baseline: bool,
) -> list[str]:
    manifest = snapshot.manifest
    if (
        baseline_bundle.bundle_version != manifest.prompt_bundle_version
        and not allow_experimental_baseline
    ):
        raise ValueError("A/B baseline must equal the Golden dataset prompt bundle")
    if baseline_bundle.persona_revision != manifest.persona_revision:
        raise ValueError("A/B baseline persona differs from the Golden dataset")
    if baseline_persona.revision != manifest.persona_revision:
        raise ValueError("resolved A/B baseline persona differs from the Golden dataset")
    compared_fields = {
        "authorFrameVersion": "author_frame_version",
        "serviceContractVersion": "service_contract_version",
        "personaRevision": "persona_revision",
        "relationshipPolicyVersion": "relationship_policy_version",
        "responseSchemaVersion": "response_schema_version",
        "compilerVersion": "compiler_version",
        "modelConfigVersion": "model_config_version",
        "ruleSetVersion": "rule_set_version",
    }
    changed = [
        public_name
        for public_name, attribute in compared_fields.items()
        if getattr(baseline_bundle, attribute) != getattr(candidate_bundle, attribute)
    ]
    if len(changed) != 1:
        raise ValueError(
            f"A/B candidate must change exactly one prompt component; changed={changed}"
        )
    if candidate_bundle.persona_revision != manifest.persona_revision:
        raise ValueError("A/B candidate persona differs from the Golden dataset")
    if candidate_persona.revision != manifest.persona_revision:
        raise ValueError("resolved A/B candidate persona differs from the Golden dataset")
    for bundle in (baseline_bundle, candidate_bundle):
        if bundle.rule_set_version != manifest.relationship_rule_set_version:
            raise ValueError("A/B bundle rule set differs from the Golden dataset")
        if bundle.model_config_version != model_config.config_version:
            raise ValueError("A/B bundle and writer model config versions differ")
    return changed


def _validate_model_ab_pins(
    *,
    project_root: Path,
    snapshot,
    configs,
    bundles,
    personas,
) -> dict[str, Any]:
    manifest = snapshot.manifest
    baseline_bundle = bundles["baseline"]
    if baseline_bundle.bundle_version != manifest.prompt_bundle_version:
        raise ValueError("model A/B baseline must equal the Golden dataset prompt bundle")

    prompt_fields = (
        "author_frame_version",
        "service_contract_version",
        "persona_revision",
        "relationship_policy_version",
        "response_schema_version",
        "compiler_version",
        "rule_set_version",
    )
    for arm in ("baseline", "candidate"):
        bundle = bundles[arm]
        if bundle.model_config_version != configs[arm].config_version:
            raise ValueError(f"model A/B {arm} bundle and model config versions differ")
        if bundle.persona_revision != manifest.persona_revision:
            raise ValueError(f"model A/B {arm} persona differs from the Golden dataset")
        if personas[arm].revision != manifest.persona_revision:
            raise ValueError(f"resolved model A/B {arm} persona differs from the Golden dataset")
        if bundle.rule_set_version != manifest.relationship_rule_set_version:
            raise ValueError(f"model A/B {arm} rule set differs from the Golden dataset")
    for field in prompt_fields:
        if getattr(bundles["baseline"], field) != getattr(bundles["candidate"], field):
            raise ValueError(f"model A/B prompt component differs: {field}")

    model_fields = (
        "provider",
        "endpoint",
        "base_url",
        "api_key_env",
        "model",
        "temperature",
        "max_output_tokens",
        "timeout_seconds",
        "max_retries",
        "store",
    )
    for field in model_fields:
        if getattr(configs["baseline"], field) != getattr(configs["candidate"], field):
            raise ValueError(f"model A/B non-effort model setting differs: {field}")
    if configs["baseline"].reasoning_effort == configs["candidate"].reasoning_effort:
        raise ValueError("model A/B reasoning efforts must differ")

    definitions = {
        arm: build_repository_prompt_definition(
            project_root=project_root,
            bundle_version=bundles[arm].bundle_version,
            primary_label=f"validation-{arm}",
        )
        for arm in ("baseline", "candidate")
    }
    if definitions["baseline"].prompt != definitions["candidate"].prompt:
        raise ValueError("model A/B repository prompt templates differ")
    if definitions["baseline"].template_digest != definitions["candidate"].template_digest:
        raise ValueError("model A/B repository prompt template digests differ")
    return {
        "repositoryTemplatesEqual": True,
        "templateDigest": definitions["baseline"].template_digest,
        "controlledPromptFields": list(prompt_fields),
        "controlledModelFields": list(model_fields),
    }


def _new_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"eval-{timestamp}-{uuid4().hex[:8]}"


def _new_chapter_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"chapter-eval-{timestamp}-{uuid4().hex[:8]}"


def _new_ab_experiment_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"ab-{timestamp}-{uuid4().hex[:8]}"


def _new_model_ab_experiment_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"model-ab-{timestamp}-{uuid4().hex[:8]}"


def _model_ab_langfuse_label(
    *,
    requested: str | None,
    experiment_id: str,
    arm: str,
) -> str:
    if arm not in {"baseline", "candidate"}:
        raise ValueError("model A/B Langfuse label arm is invalid")
    if requested is not None:
        if not requested.strip():
            raise ValueError("model A/B Langfuse label must not be empty")
        if len(requested) > 36:
            raise ValueError("model A/B Langfuse label must contain at most 36 characters")
        return requested
    suffix = "-base" if arm == "baseline" else "-cand"
    return f"{experiment_id[: 36 - len(suffix)]}{suffix}"


if __name__ == "__main__":
    sys.exit(main())
