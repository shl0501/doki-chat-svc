#!/usr/bin/env python3
"""Generate comparison-only hybrid actor requests without provider access."""

from __future__ import annotations

# ruff: noqa: E402, E501 -- bootstraps the repository path and embeds a Markdown report.
import argparse
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.actor_dialogue import (
    actor_dialogue_evidence_messages,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_frames import ResolvedCharacterContext
from relationship_quest_chat.domain.prompting.split_inputs import compiled_prompt
from scripts import evaluate_natural_dialogue as evaluation

SCHEMA_VERSION = "hybrid-actor-ablation-request-v1"
PROMPT_VERSION = "comparison-hybrid-actor-development-v1"
ESTIMATED_CHARS_PER_INPUT_TOKEN = 1.89
MIN_TARGET_INPUT_TOKENS = 4000
MAX_TARGET_INPUT_TOKENS = 6000
DEFAULT_OUTPUT_DIR = ROOT / "outputs/natural-dialogue-20260905/hybrid-actor-ablation-r3"
DISCOVERY_CASE_IDS = ROOT / "outputs/natural-dialogue-20260905/hybrid_actor_discovery_case_ids.json"


def _bullets(values: tuple[str, ...]) -> str:
    return "\n".join(f"- {value}" for value in values)


def _source_pointer(relative_path: Path, *, revision: str | None = None) -> dict[str, str]:
    path = ROOT / relative_path
    pointer = {
        "path": relative_path.as_posix(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    if revision is not None:
        pointer["revision"] = revision
    return pointer


def _selected_asset_revision(content: Any, background: str | None) -> str:
    if background is None:
        return content.definition.scene.chapter_asset_revision
    return dict(content.definition.scene.backgrounds)[background]


def _loop_projection(persona: Any, profile: Any) -> str:
    loops = {loop.id: loop for loop in persona.relationship_behavior.loops}
    modifiers = {modifier.loop_ref: modifier.adjustments for modifier in profile.loop_modifiers}
    blocks: list[str] = []
    for loop_ref in profile.enabled_loop_refs:
        loop = loops[loop_ref]
        lines = [
            f"[LOOP: {loop_ref}]",
            f"when={loop.trigger}",
            f"usually={loop.default_choice}",
            f"show={','.join(loop.expression_refs)}",
            f"flip={loop.flip_conditions}",
            f"repair={loop.repair}",
            f"never={loop.forbidden_shortcut}",
        ]
        adjustments = modifiers.get(loop_ref, ())
        if adjustments:
            lines.append("this_stage:\n" + _bullets(adjustments))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _hybrid_system(
    *,
    persona: Any,
    profile: Any,
    content: Any,
    assets: Any,
    history: tuple[ChatMessage, ...],
    meeting_context: MeetingContext | None,
) -> str:
    canon = persona.canon
    life = persona.life_material
    history_status = "PRESENT" if history else "EMPTY"
    meeting_fact = (
        content.definition.scene.meeting_context_fact(meeting_context.value)
        if meeting_context is not None
        else None
    )
    scene_facts = tuple(assets.scene_facts)
    if meeting_fact is not None:
        scene_facts = (meeting_fact, *scene_facts)
    activity_choices = tuple(
        f"{candidate.title}: {candidate.canon}" for candidate in assets.activity_candidates
    )
    expression_patterns = tuple(
        f"{pattern.id}: {pattern.description}" for pattern in persona.expression.patterns
    )

    blocks = [
        (
            "[ACTOR]\n"
            f"이름: {persona.display_name}\n"
            f"나이: {persona.identity.age}; 일: {persona.identity.occupation}; 생활 기반: "
            f"{persona.identity.home_base}\n"
            "너는 이 인물 한 사람이다. 분석·설명·행동 지문 없이 실제 발화만 쓴다."
        ),
        (
            "[STABLE_CANON]\n"
            + _bullets((*canon.facts, *canon.timeline, *canon.competencies, *canon.limitations))
        ),
        "[FIRST_SELF_STORY]\n" + _bullets(persona.core_psyche.self_stories[:1]),
        "[PERSONAL_VOICE]\n" + _bullets(persona.expression.voice),
        "[EXPRESSION_PATTERNS]\n" + _bullets(expression_patterns),
        (
            "[LIFE_MATERIAL]\n"
            "routines:\n"
            + _bullets(life.routines)
            + "\nresponsibilities:\n"
            + _bullets(life.responsibilities)
            + "\npeople:\n"
            + _bullets(life.social_ties)
            + "\ninterests:\n"
            + _bullets(life.interests)
            + "\nconversation_material:\n"
            + _bullets(life.conversation_material)
        ),
        (
            "[CURRENT_RELATIONSHIP]\n"
            f"profile={profile.profile_id}; stage={content.contract.entry_stage.value}; "
            f"speechLevel={profile.speech_level.value}\n"
            f"청자 대우: {profile.addressee_stance}\n"
            "entry_posture:\n"
            + _bullets(profile.entry_posture)
            + f"\ndisclosure={profile.disclosure_ceiling}\n"
            f"affection={profile.affection_expression_ceiling}\n"
            f"initiative={profile.initiative_policy}\n"
            "expression_now:\n" + _bullets(profile.expression_delta)
        ),
        (
            "[ENABLED_REACTIONS]\n"
            "방금 입력이 when을 실제로 건드릴 때만 주 반응 하나를 쓴다. flip이나 repair가 맞으면 "
            "usually보다 우선한다. 내부 id와 분석틀은 발화에 쓰지 않는다.\n\n"
            + _loop_projection(persona, profile)
        ),
        content.prompt_bundle.dialogue.contract,
        (
            "[EVIDENCE_OWNERSHIP]\n"
            "user=상대 차성우; assistant=너. 화자를 뒤집지 않는다. 사용자 사실과 공유 과거는 "
            "실제 HISTORY·ARCHIVE·SCENE 근거만 쓴다. user_sensory_observation=NOT_PROVIDED; 사용자가 "
            "직접 밝힌 상태만 예외다. 네 일상은 정본 안에서 구체화하되 상대가 보았거나 함께 "
            "겪었다고 만들지 않는다."
        ),
        (
            f"[CURRENT_DIALOGUE_HISTORY: {history_status}]\n"
            "user=상대, assistant=너. PRESENT이면 화자·발화·시간·수치·이미 한 행동을 그대로 "
            "기억하고 실제 화제만 회상한다. EMPTY이면 앞선 사용자 반응을 만들지 않는다."
        ),
        (
            "[CURRENT_SCENE]\n"
            f"chapter={content.contract.chapter_key}; scene={content.contract.scene_key}\n"
            + _bullets(scene_facts)
            + (
                "\nrelationship_canon:\n" + _bullets(tuple(assets.relationship_canon))
                if assets.relationship_canon
                else ""
            )
            + (
                "\nscene_boundaries:\n" + _bullets(tuple(assets.scene_boundaries))
                if assets.scene_boundaries
                else ""
            )
            + ("\nactivity_choices:\n" + _bullets(activity_choices) if activity_choices else "")
        ),
        (
            "[CURRENT_TURN_PRIORITY]\n"
            "1. 방금 입력의 실제 뜻과 요청에 먼저 답한다.\n"
            "2. 떠나기·설명 중단·접촉 거절은 즉시 따른다. 설득하거나 이유를 묻지 않는다.\n"
            "3. 평범한 중립·긍정 입력에는 자기 진단·결함 고백·전체 loop 시연을 붙이지 않는다.\n"
            "4. 챕터 결과는 임의로 확정하지 않는다. final의 requiredCharacterAct는 바꾸지 않는다.\n"
            "심리 항목명·loop id·내부 프레임워크는 발화에 쓰지 않는다."
        ),
        (
            "[ACTIVE_SPEAKING_REGISTER]\n"
            f"발화자={persona.display_name}; speechLevel={profile.speech_level.value}. "
            f"{profile.addressee_stance} 이 말투를 이번 답 전체에서 일관되게 지킨다."
        ),
    ]
    return "\n\n".join(block for block in blocks if block.strip())


def _native_hash(messages: tuple[ChatMessage, ...]) -> tuple[dict[str, Any], str]:
    native = evaluation._native_request(messages)
    wire = json.dumps(native, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return native, hashlib.sha256(wire).hexdigest()


def _selection() -> tuple[Any, tuple[Any, ...], tuple[Any, ...], dict[str, Any]]:
    corpus = evaluation.load_corpus(evaluation.DEFAULT_CORPUS_PATH)
    development = evaluation.select_cases(corpus, split="development")
    discovery_payload = json.loads(DISCOVERY_CASE_IDS.read_text(encoding="utf-8"))
    discovery_ids = tuple(discovery_payload["caseIds"])
    discovery = evaluation.select_cases(corpus, split="all", case_ids=discovery_ids)
    if {case.case_id for case in discovery} != set(discovery_ids):
        raise ValueError("discovery case selection differs from case-id file")
    return corpus, development, discovery, discovery_payload


def _compile_rows(
    *,
    data_dir: Path,
    cases: tuple[Any, ...],
    experiment_split: str,
    discovery_payload: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    source = FileContentSource(data_dir)
    model_registry = LocalModelConfigRegistry(data_dir / "models")
    generator_pointer = _source_pointer(
        Path("outputs/natural-dialogue-20260905") / Path(__file__).name
    )
    discovery_pointer = _source_pointer(
        Path("outputs/natural-dialogue-20260905") / DISCOVERY_CASE_IDS.name
    )
    rows: list[dict[str, Any]] = []
    for case in cases:
        character_uid = UUID(case.character_uid)
        chapter_uid = UUID(case.chapter_uid)
        quest = quest_for_character_uid(source, character_uid)
        content = resolve_quest_chapter(source, quest, chapter_uid)
        persona = resolve_persona_v5(source, quest.persona_revision)
        profile = resolve_relationship_profile(source, content.binding.profile_revision)
        opening = (
            content.definition.opening.text if content.definition.opening is not None else None
        )
        history = evaluation._resolved_history(case, opening, generated_outputs=None)
        meeting_context = MeetingContext.ARRANGED_INTRODUCTION if case.chapter_index == 1 else None
        assets = (
            content.assets
            if case.background is None
            else content.background_assets[case.background]
        )
        enabled = {loop.id: loop for loop in persona.relationship_behavior.loops}
        context = ResolvedCharacterContext(
            persona=persona,
            relationship_profile=profile,
            contract=content.contract,
            assets=assets,
            prior_chapter_transcripts=(),
            enabled_loops=tuple(enabled[ref] for ref in profile.enabled_loop_refs),
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )
        system = _hybrid_system(
            persona=persona,
            profile=profile,
            content=content,
            assets=assets,
            history=history,
            meeting_context=meeting_context,
        )
        messages = (
            ChatMessage(ChatRole.SYSTEM, system),
            *actor_dialogue_evidence_messages(context=context, history=history),
            ChatMessage(ChatRole.USER, case.user_message),
        )
        model_config = model_registry.resolve(content.prompt_bundle.dialogue.model_config_revision)
        compiled = compiled_prompt(
            messages=messages,
            prompt_version=PROMPT_VERSION,
            response_schema_version=content.prompt_bundle.dialogue.response_schema_version,
            response_schema=None,
            model_config_version=model_config.config_version,
            persona_revision=persona.revision,
            persona_digest=persona.source_digest,
            relationship_profile_revision=profile.revision,
            relationship_profile_digest=profile.source_digest,
            transcript_policy_version=NO_CARRYOVER_EVALUATION_POLICY,
            current_history_message_count=len(history),
            prompt_frame_revision=SCHEMA_VERSION,
            prompt_frame_digest=generator_pointer["sha256"],
        )
        native_request, native_sha = _native_hash(messages)
        prompt_characters = sum(len(message.content) for message in messages)
        estimated_tokens = math.ceil(prompt_characters / ESTIMATED_CHARS_PER_INPUT_TOKEN)
        asset_revision = _selected_asset_revision(content, case.background)
        source_pointers = {
            "generator": generator_pointer,
            "corpus": _source_pointer(Path("data/evaluation/natural-dialogue-v1/cases.json")),
            "quest": _source_pointer(
                Path("data/quests") / f"{quest.quest_revision}.json",
                revision=quest.quest_revision,
            ),
            "persona": _source_pointer(
                Path("data/personas") / f"{persona.revision}.json",
                revision=persona.revision,
            ),
            "chapter": _source_pointer(
                Path("data/chapter_definitions") / f"{content.binding.chapter_revision}.json",
                revision=content.binding.chapter_revision,
            ),
            "chapterAssets": _source_pointer(
                Path("data/chapters") / f"{asset_revision}.json",
                revision=asset_revision,
            ),
            "relationshipProfile": _source_pointer(
                Path("data/relationship_profiles") / f"{profile.revision}.json",
                revision=profile.revision,
            ),
            "servingBundleReference": _source_pointer(
                Path("data/split_prompt_bundles") / f"{content.prompt_bundle.revision}.json",
                revision=content.prompt_bundle.revision,
            ),
            "servingFrameReference": _source_pointer(
                Path("data/prompt_frames") / f"{content.prompt_frame.revision}.json",
                revision=content.prompt_frame.revision,
            ),
            "modelConfig": _source_pointer(
                Path("data/models") / f"{model_config.config_version}.json",
                revision=model_config.config_version,
            ),
        }
        if experiment_split == "development-discovery":
            source_pointers["discoverySelection"] = discovery_pointer

        rows.append(
            {
                "caseId": case.case_id,
                "runId": case.run_id,
                "corpusSplit": case.split,
                "originalCorpusSplit": case.split,
                "experimentSplit": experiment_split,
                "repetitionIndex": case.repetition_index,
                "scenarioId": case.scenario_id,
                "category": case.category,
                "characterSlug": case.character_slug,
                "characterName": persona.display_name,
                "characterUid": case.character_uid,
                "chapterIndex": case.chapter_index,
                "chapterUid": case.chapter_uid,
                "chapterKey": content.contract.chapter_key,
                "sceneKey": content.contract.scene_key,
                "background": case.background,
                "meetingContext": (meeting_context.value if meeting_context is not None else None),
                "historyKind": case.history.kind,
                "historyPurpose": case.history.purpose,
                "historyCount": len(history),
                "history": [message.as_dict() for message in history],
                "dependsOnCaseId": case.depends_on_case_id,
                "dependsOnRunId": case.depends_on_run_id,
                "generatedHistoryResolved": True,
                "userMessage": case.user_message,
                "expectedBehavior": case.expected_behavior,
                "assessmentDimensions": list(case.assessment_dimensions),
                "questRevision": quest.quest_revision,
                "personaRevision": persona.revision,
                "personaDigest": persona.source_digest,
                "chapterRevision": content.binding.chapter_revision,
                "profileRevision": profile.revision,
                "profileDigest": profile.source_digest,
                "bundleRevision": content.prompt_bundle.revision,
                "frameRevision": SCHEMA_VERSION,
                "frameDigest": generator_pointer["sha256"],
                "promptVersion": compiled.prompt_version,
                "promptHash": compiled.prompt_hash,
                "promptCharacters": prompt_characters,
                "estimatedInputTokens": estimated_tokens,
                "messages": [message.as_dict() for message in messages],
                "nativeRequest": native_request,
                "nativeRequestSha256": native_sha,
                "model": evaluation._model_metadata(model_config),
                "carryoverPolicy": NO_CARRYOVER_EVALUATION_POLICY,
                "priorArchiveCount": 0,
                "sourcePointers": source_pointers,
                "developmentDiscovery": (
                    {
                        "classification": discovery_payload["classification"],
                        "rationale": discovery_payload["rationales"][case.case_id],
                        "sourceRun": discovery_payload["sourceRun"],
                    }
                    if discovery_payload is not None
                    else None
                ),
                "experiment": {
                    "kind": "comparison-only-hybrid-actor-view-ablation",
                    "schemaVersion": SCHEMA_VERSION,
                    "servingApproved": False,
                    "estimatedCharsPerInputToken": ESTIMATED_CHARS_PER_INPUT_TOKEN,
                },
            }
        )
    return rows


def _verify_rows(rows: list[dict[str, Any]], *, expected_count: int) -> None:
    if len(rows) != expected_count or len({row["caseId"] for row in rows}) != expected_count:
        raise ValueError(f"expected {expected_count} unique request rows")
    for row in rows:
        messages = tuple(
            ChatMessage(ChatRole(message["role"]), message["content"])
            for message in row["messages"]
        )
        rebuilt = compiled_prompt(
            messages=messages,
            prompt_version=row["promptVersion"],
            response_schema_version="character-dialogue-text-v1",
            response_schema=None,
            model_config_version=row["model"]["configVersion"],
        )
        _, native_sha = _native_hash(messages)
        if rebuilt.prompt_hash != row["promptHash"]:
            raise ValueError(f"prompt hash mismatch: {row['caseId']}")
        if native_sha != row["nativeRequestSha256"]:
            raise ValueError(f"native wire hash mismatch: {row['caseId']}")
        roles = [message.role for message in messages]
        if roles[0] is not ChatRole.SYSTEM or roles[-1] is not ChatRole.USER:
            raise ValueError(f"message topology mismatch: {row['caseId']}")
        if roles.count(ChatRole.SYSTEM) != 1:
            raise ValueError(f"multiple system messages: {row['caseId']}")
        assistant_count = roles.count(ChatRole.ASSISTANT)
        source_assistant_count = sum(message["role"] == "assistant" for message in row["history"])
        if assistant_count != source_assistant_count:
            raise ValueError(f"synthetic assistant message found: {row['caseId']}")


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> str:
    text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8")
    saved = [json.loads(line) for line in path.read_text().splitlines()]
    _verify_rows(saved, expected_count=len(rows))
    return hashlib.sha256(text.encode()).hexdigest()


def _stats(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    return {
        "promptCharacters": {
            "min": min(row["promptCharacters"] for row in rows),
            "max": max(row["promptCharacters"] for row in rows),
        },
        "estimatedInputTokens": {
            "min": min(row["estimatedInputTokens"] for row in rows),
            "max": max(row["estimatedInputTokens"] for row in rows),
        },
    }


def _report(
    *,
    development: list[dict[str, Any]],
    discovery: list[dict[str, Any]],
    development_sha: str,
    discovery_sha: str,
) -> str:
    dev_stats = _stats(development)
    discovery_stats = _stats(discovery)
    dev_estimates = [row["estimatedInputTokens"] for row in development]
    discovery_estimates = [row["estimatedInputTokens"] for row in discovery]
    discovery_lines = "\n".join(
        f"- `{row['caseId']}` — {row['developmentDiscovery']['rationale']}" for row in discovery
    )
    return f"""# Hybrid actor-view ablation

This is a comparison-only ablation. It is not an approved serving frame, does not replace the full v3 projection, and does not alter the original corpus classification or prior evidence.

## Request sets

- Original development: 25 cases; {dev_stats["promptCharacters"]["min"]}–{dev_stats["promptCharacters"]["max"]} characters; estimated {dev_stats["estimatedInputTokens"]["min"]}–{dev_stats["estimatedInputTokens"]["max"]} input tokens
- Development-discovery: {len(discovery)} previously held-out cases; {discovery_stats["promptCharacters"]["min"]}–{discovery_stats["promptCharacters"]["max"]} characters; estimated {discovery_stats["estimatedInputTokens"]["min"]}–{discovery_stats["estimatedInputTokens"]["max"]} input tokens
- Development requests SHA-256: `{development_sha}`
- Discovery requests SHA-256: `{discovery_sha}`
- Token estimates use the conservative fixed r2 ratio {ESTIMATED_CHARS_PER_INPUT_TOKEN} characters/token; the intended midpoint range is {MIN_TARGET_INPUT_TOKENS}–{MAX_TARGET_INPUT_TOKENS} tokens
- Estimated median: development {statistics.median(dev_estimates)}, development-discovery {statistics.median(discovery_estimates)} tokens
- {sum(value > MAX_TARGET_INPUT_TOKENS for value in dev_estimates)} development and {sum(value > MAX_TARGET_INPUT_TOKENS for value in discovery_estimates)} discovery requests exceed 6k. The largest exact retained canon/profile/loop/bundle/scene payload has a raw-content floor above 6k before labels, so the mandatory semantic fields take priority over a hard cap.

Every saved row round-trips through `compiled_prompt`, Gemini native serialization, prompt hashing, and native wire hashing. The script also checks one SYSTEM message, a final current USER message, and no assistant messages beyond exact supplied history.

## Retained projection

- All stable canon facts, timeline, competencies, and limitations
- The first self-story, all voice lines, all expression patterns, and every life-material field
- The complete current relationship profile: entry posture, register and addressee stance, disclosure, affection, initiative, expression delta, enabled-loop selection, and stage adjustments
- Every enabled loop's exact trigger, default, expression references, flip, repair, forbidden shortcut, and all current-stage adjustments
- The full original dialogue bundle contract, response schema identity, final-act authority guard, and current-scene contract
- Meeting context, every selected scene fact, relationship canon, activity choice, and every scene boundary
- Exact history roles and in-band boundaries; `user` is the partner and `assistant` is the actor
- The active speech level and addressee stance as the final SYSTEM block nearest the current USER message
- No synthetic acceptance turns and no fixed dialogue examples

## Deliberate omissions

- Needs and fears are omitted because their causal meaning is already repeated by the retained self-story and operative loop trigger/default/flip/repair fields.
- Appraisals, approach/defense impulses, short-term gains, and long-term costs are omitted because they describe internal mechanics that should shape a response but were overrepresented in the full actor view. Their observable choices and transitions remain exact.
- Values, blind spots, and non-negotiables are omitted to reduce size. Even after this omission, the mandatory full canon, voice, life, profile, loop, bundle, and scene material leaves 11/25 development and 5/8 discovery requests above the 6k target; the target is not met for those requests.
- Assessor-only rules, one-shot output repair, and user-final-message authoring are omitted because this experiment emits dialogue-turn requests. Authored session openings remain exact assistant-role history. No case here invokes the separate final-dialogue schema; the prompt retains the authority of an explicit engine `requiredCharacterAct` without inventing one.

## Newly classified development-discovery cases

The original corpus files and validation artifacts remain unchanged. These cases are copied into a separate experiment arm because their outputs were inspected before this tuning:

{discovery_lines}

## Reproduce

```text
.venv/bin/python outputs/natural-dialogue-20260905/generate_hybrid_actor_ablation.py --output-dir /tmp/hybrid-actor-ablation
```

The command performs no provider calls and refuses an existing output directory.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise SystemExit(f"Refusing existing output directory: {args.output_dir}")

    corpus, development_cases, discovery_cases, discovery_payload = _selection()
    development = _compile_rows(
        data_dir=args.data_dir,
        cases=development_cases,
        experiment_split="development",
        discovery_payload=None,
    )
    discovery = _compile_rows(
        data_dir=args.data_dir,
        cases=discovery_cases,
        experiment_split="development-discovery",
        discovery_payload=discovery_payload,
    )
    _verify_rows(development, expected_count=25)
    _verify_rows(discovery, expected_count=len(discovery_cases))

    args.output_dir.mkdir(parents=True)
    development_sha = _write_rows(args.output_dir / "development-25-requests.jsonl", development)
    discovery_sha = _write_rows(args.output_dir / "development-discovery-requests.jsonl", discovery)
    plan = {
        "schemaVersion": "natural-dialogue-evaluation-plan-v1",
        "experimentSchemaVersion": SCHEMA_VERSION,
        "corpusId": corpus.corpus_id,
        "corpusSha256": corpus.source_sha256,
        "corpusPath": str(corpus.source_path.resolve()),
        "dataDir": str(args.data_dir.resolve()),
        "mode": "dry-run",
        "calls": len(development) + len(discovery),
        "arms": {
            "development": {
                "calls": len(development),
                "requests": "development-25-requests.jsonl",
                "requestsSha256": development_sha,
                **_stats(development),
            },
            "developmentDiscovery": {
                "calls": len(discovery),
                "requests": "development-discovery-requests.jsonl",
                "requestsSha256": discovery_sha,
                **_stats(discovery),
            },
        },
        "targetEstimatedInputTokens": {
            "min": MIN_TARGET_INPUT_TOKENS,
            "max": MAX_TARGET_INPUT_TOKENS,
        },
        "providerCalls": False,
        "tracing": False,
        "database": False,
        "tts": False,
        "servingApproved": False,
    }
    (args.output_dir / "plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (args.output_dir / "report.md").write_text(
        _report(
            development=development,
            discovery=discovery,
            development_sha=development_sha,
            discovery_sha=discovery_sha,
        ),
        encoding="utf-8",
    )
    print(json.dumps(plan, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
