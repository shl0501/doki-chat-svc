#!/usr/bin/env python3
"""Assessor assessment.contextMode (character vs scene) 비교 러너.

같은 (userMessage, characterDialogue) 턴 쌍을 두 프레임 모드로 각각 컴파일해 assessor
provider를 실제 호출하고, 이유 코드 집합·극성·magnitude·topic evidence 일치 여부와 호출
지연(ms)을 기록한다.

- character: v28 이하 기존 동작(페르소나·반응 루프·이전 챕터 참조 포함).
- scene: v29 장면 사실만(ASSESSMENT_CONTEXT + scene facts + boundaries + prerequisite).

데이터는 활성 5캐릭터의 챕터 1 실제 세션 기록
(outputs/character-natural-langfuse-20260914/sessions/*-r1.json)에 저장된 사용자 발화·
캐릭터 대사 쌍만 쓴다. 챕터 2는 측정하지 않는다: 저장소에 활성 캐릭터의 실제 ch2 대화 쌍이
없고(세션 기록은 전부 ch1), 아카이브 ch2(han-seoyun first-date-musical)는 assessor 어휘
세대가 달라(turn-assessment-v1, 8코드) 같은 표에 섞으면 코드 불일치 해석이 오염된다.

자격 증명은 저장소 .env(없으면 compose.inline.env)의 apiKeyEnv 가 지목한 변수를 읽는다.
값은 절대 출력하지 않는다. 자격 증명이 없으면 컴파일·문자 수·토큰 추정까지만 한다.

사용:
    uv run --no-sync python scripts/assessor_context_mode_compare.py
    uv run --no-sync python scripts/assessor_context_mode_compare.py --turns 4,5,6,7,8,9
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "outputs" / "assessor-context-mode-compare-20260914"
SESSIONS = ROOT / "outputs" / "character-natural-langfuse-20260914" / "sessions"
DATA = ROOT / "data"

# 활성 5캐릭터의 (slug, characterUid, 챕터1 chapterUid). UID가 정체성이고 slug는 세션 파일 키다.
ACTIVE_CHARACTERS: tuple[tuple[str, UUID, UUID], ...] = (
    ("lee-seoyeon", UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"), UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")),
    ("lee-haeun", UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"), UUID("4a0d2292-c644-42ad-852f-97a892854fdd")),
    ("han-somin", UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"), UUID("495aea8d-fd46-474b-a1b3-62d718020e03")),
    ("park-sera", UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"), UUID("8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9")),
    ("seo-jian", UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"), UUID("d999f04d-58ec-47d5-863f-551d92f977b2")),
)
DEFAULT_TURNS = (4, 5, 6, 7, 8, 9)
CONTEXT_MODES = ("character", "scene")


@dataclass(frozen=True, slots=True)
class Pair:
    pair_id: str
    character: str
    turn: int
    user_message: str
    character_dialogue: str


@dataclass(frozen=True, slots=True)
class Turn:
    pair: Pair
    mode: str
    ok: bool
    latency_ms: float | None
    input_chars: int
    input_tokens: int | None
    codes: tuple[str, ...]
    polarity: tuple[str, ...]
    magnitude: tuple[str, ...]
    impacts: tuple[str, ...]
    topics: tuple[str, ...]
    flags: tuple[str, ...]
    blockers: tuple[str, ...]
    error: str | None = None


def _load_dotenv() -> None:
    """저장소 .env 가 있으면 읽는다(값은 절대 출력하지 않는다)."""

    try:
        from dotenv import load_dotenv
    except ImportError:  # 환경에 dotenv가 없으면 os.environ만 쓴다.
        return
    load_dotenv(ROOT / ".env")


def collect_pairs(turns: tuple[int, ...]) -> list[Pair]:
    """실제 세션 기록에서 (사용자 발화, 캐릭터 대사) 쌍을 뽑는다."""

    pairs: list[Pair] = []
    for slug, _character_uid, _chapter_uid in ACTIVE_CHARACTERS:
        path = SESSIONS / f"{slug}--r1.json"
        record = json.loads(path.read_text())
        for turn in record.get("turns", []):
            if turn.get("turn") not in turns:
                continue
            user = (turn.get("user") or "").strip()
            reply = (turn.get("reply") or "").strip()
            if not user or not reply:
                continue
            pairs.append(
                Pair(
                    pair_id=f"{slug}-ch1-t{turn['turn']}",
                    character=slug,
                    turn=int(turn["turn"]),
                    user_message=user,
                    character_dialogue=reply,
                )
            )
    return pairs


def _summarize(payload: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    impacts = [i for i in (payload.get("impacts") or []) if isinstance(i, dict)]

    def code(item: dict[str, Any]) -> str:
        return str(item.get("reasonCode") or "")

    return {
        "codes": tuple(sorted({code(i) for i in impacts if code(i)})),
        "polarity": tuple(sorted(f"{code(i)}:{i.get('direction')}" for i in impacts)),
        "magnitude": tuple(sorted(f"{code(i)}:{i.get('magnitude')}" for i in impacts)),
        "impacts": tuple(
            sorted(f"{code(i)}|{i.get('direction')}|{i.get('magnitude')}" for i in impacts)
        ),
        "topics": tuple(
            sorted(
                f"{t.get('activity')}:{t.get('kind')}:{t.get('actor')}"
                for t in (payload.get("topicEventCandidates") or [])
                if isinstance(t, dict)
            )
        ),
        "flags": tuple(sorted(str(x) for x in (payload.get("flagCandidates") or []))),
        "blockers": tuple(sorted(str(x) for x in (payload.get("blockerCandidates") or []))),
    }


class Comparer:
    """한 챕터의 assessor 컴파일러를 잡고 두 모드를 호출한다."""

    def __init__(self, client: Any | None, *, model_config_version: str | None = None) -> None:
        self._client = client
        # 어댑터는 request.model_config_version과 자기 config version이 다르면 거부한다.
        # 모델 후보 비교로 config를 덮어쓸 때는 요청에도 그 version을 찍는다.
        self._model_config_version = model_config_version

    def _compiler(self, content: Any, frame: Any):
        from relationship_quest_chat.domain.prompting.split import compiler_for_bundle

        return compiler_for_bundle(
            content.prompt_bundle, frame, chapter_definition=content.definition
        )

    def compile(self, *, content: Any, persona: Any, profile: Any, pair: Pair, mode: str):
        from relationship_quest_chat.domain.chapter.models import MeetingContext
        from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput

        frame = replace(
            content.prompt_frame,
            assessment=replace(content.prompt_frame.assessment, context_mode=mode),
        )
        compiler = self._compiler(content, frame)
        meeting_context = (
            MeetingContext.ARRANGED_INTRODUCTION
            if content.definition.scene.meeting_contexts
            else None
        )
        return compiler.compile_assessment(
            persona=persona,
            relationship_profile=profile,
            prompt_input=AssessmentPromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=meeting_context,
                history=(),
                current_user_message=pair.user_message,
                character_dialogue=pair.character_dialogue,
            ),
            contract=content.contract,
            assets=content.assets,
            required_predecessors=(),
        )

    def run(self, *, content: Any, persona: Any, profile: Any, pair: Pair, mode: str) -> Turn:
        compiled = self.compile(content=content, persona=persona, profile=profile, pair=pair, mode=mode)
        input_chars = sum(len(message.content) for message in compiled.messages)
        if self._client is None:
            return Turn(
                pair=pair,
                mode=mode,
                ok=False,
                latency_ms=None,
                input_chars=input_chars,
                input_tokens=None,
                codes=(),
                polarity=(),
                magnitude=(),
                impacts=(),
                topics=(),
                flags=(),
                blockers=(),
                error="provider-unconfigured",
            )

        from relationship_quest_chat.ports.author import StructuredAuthorRequest

        request = StructuredAuthorRequest(
            messages=compiled.messages,
            response_schema_version=compiled.response_schema_version,
            response_schema=compiled.response_schema,
            model_config_version=self._model_config_version or compiled.model_config_version,
            operation_name="assessment-context-mode-compare",
        )
        started = time.perf_counter()
        try:
            completion = self._client.complete_structured(request)
        except Exception as error:  # provider 실패는 표에 기록하고 계속한다.
            elapsed = (time.perf_counter() - started) * 1000
            return Turn(
                pair=pair,
                mode=mode,
                ok=False,
                latency_ms=elapsed,
                input_chars=input_chars,
                input_tokens=None,
                codes=(),
                polarity=(),
                magnitude=(),
                impacts=(),
                topics=(),
                flags=(),
                blockers=(),
                error=f"{type(error).__name__}: {error}",
            )
        elapsed = (time.perf_counter() - started) * 1000
        summary = _summarize(completion.payload if isinstance(completion.payload, dict) else {})
        usage = completion.usage or {}
        tokens = usage.get("prompt_tokens") or usage.get("input_tokens")
        return Turn(
            pair=pair,
            mode=mode,
            ok=True,
            latency_ms=elapsed,
            input_chars=input_chars,
            input_tokens=int(tokens) if isinstance(tokens, (int, float)) else None,
            codes=summary["codes"],
            polarity=summary["polarity"],
            magnitude=summary["magnitude"],
            impacts=summary["impacts"],
            topics=summary["topics"],
            flags=summary["flags"],
            blockers=summary["blockers"],
        )


def _p(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def _pct(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "n/a"
    return f"{100.0 * numerator / denominator:.1f}%"


def build_report(*, turns: list[Turn], pairs: list[Pair], live: bool, reason: str) -> str:
    by_pair: dict[str, dict[str, Turn]] = {}
    for turn in turns:
        by_pair.setdefault(turn.pair.pair_id, {})[turn.mode] = turn

    complete = [pid for pid, modes in by_pair.items() if set(modes) == set(CONTEXT_MODES)]
    usable = [pid for pid in complete if all(by_pair[pid][m].ok for m in CONTEXT_MODES)]

    code_matches = [pid for pid in usable if by_pair[pid]["character"].codes == by_pair[pid]["scene"].codes]
    pol_matches = [pid for pid in usable if by_pair[pid]["character"].polarity == by_pair[pid]["scene"].polarity]
    mag_matches = [pid for pid in usable if by_pair[pid]["character"].magnitude == by_pair[pid]["scene"].magnitude]
    impact_matches = [pid for pid in usable if by_pair[pid]["character"].impacts == by_pair[pid]["scene"].impacts]
    topic_matches = [pid for pid in usable if by_pair[pid]["character"].topics == by_pair[pid]["scene"].topics]
    flag_matches = [pid for pid in usable if by_pair[pid]["character"].flags == by_pair[pid]["scene"].flags]
    blocker_matches = [pid for pid in usable if by_pair[pid]["character"].blockers == by_pair[pid]["scene"].blockers]

    only_character: dict[str, int] = {}
    only_scene: dict[str, int] = {}
    for pid in usable:
        char_codes = set(by_pair[pid]["character"].codes)
        scene_codes = set(by_pair[pid]["scene"].codes)
        for item in char_codes - scene_codes:
            only_character[item] = only_character.get(item, 0) + 1
        for item in scene_codes - char_codes:
            only_scene[item] = only_scene.get(item, 0) + 1

    latencies = {
        mode: [t.latency_ms for t in turns if t.mode == mode and t.ok and t.latency_ms is not None]
        for mode in CONTEXT_MODES
    }
    chars = {
        mode: [t.input_chars for t in turns if t.mode == mode and t.pair.pair_id in usable]
        for mode in CONTEXT_MODES
    }
    tokens = {
        mode: [t.input_tokens for t in turns if t.mode == mode and t.input_tokens is not None]
        for mode in CONTEXT_MODES
    }

    lines: list[str] = []
    lines.append("# assessor contextMode 비교 — character(v28) vs scene(v29)")
    lines.append("")
    lines.append(f"- 생성: {time.strftime('%Y-%m-%d %H:%M:%S %z')}")
    lines.append("- 대상: 활성 5캐릭터의 **챕터 1** 실제 세션 (사용자 발화 · 캐릭터 대사 쌍)")
    lines.append(f"- 데이터 쌍 수: {len(pairs)}")
    lines.append(f"- 비교 가능 쌍: {len(usable)}")
    lines.append(f"- provider 호출: {'실제 호출' if live else '미실행 — ' + reason}")
    lines.append("- 프레임: character=v28(기본 동작), scene=v29(assessment.contextMode=scene)")
    lines.append("- 두 모드는 같은 (userMessage, characterDialogue) 입력만 다르게 감싼다. 쌍마다 character → scene 순서로 1회씩 호출한다.")
    lines.append("")

    if not usable:
        lines.append("## 결과 요약")
        lines.append("")
        lines.append(f"- 비교 가능한 쌍이 없거나 provider 호출이 불가해 일치율을 계산하지 못했다. 사유: {reason}")
        lines.append("")
    else:
        lines.append("## 결과 요약")
        lines.append("")
        lines.append("| 항목 | 값 |")
        lines.append("|---|---:|")
        lines.append(f"| 비교 쌍 수 | {len(usable)} |")
        lines.append(f"| 이유 코드 집합 완전 일치 | {_pct(len(code_matches), len(usable))} ({len(code_matches)}/{len(usable)}) |")
        lines.append(f"| 극성(direction) 일치 | {_pct(len(pol_matches), len(usable))} ({len(pol_matches)}/{len(usable)}) |")
        lines.append(f"| magnitude 일치 | {_pct(len(mag_matches), len(usable))} ({len(mag_matches)}/{len(usable)}) |")
        lines.append(f"| impact 전체(코드·극성·magnitude) 일치 | {_pct(len(impact_matches), len(usable))} ({len(impact_matches)}/{len(usable)}) |")
        lines.append(f"| topic evidence 일치 | {_pct(len(topic_matches), len(usable))} ({len(topic_matches)}/{len(usable)}) |")
        lines.append(f"| flag 후보 일치 | {_pct(len(flag_matches), len(usable))} ({len(flag_matches)}/{len(usable)}) |")
        lines.append(f"| blocker 후보 일치 | {_pct(len(blocker_matches), len(usable))} ({len(blocker_matches)}/{len(usable)}) |")
        lines.append("")

        lines.append("## 지연 · 입력 크기")
        lines.append("")
        lines.append("| 모드 | 입력 문자 평균 | 입력 문자 p50 | provider 보고 토큰 평균 | 지연 p50 (ms) | 지연 p95 (ms) |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for mode in CONTEXT_MODES:
            char_values = chars[mode]
            token_values = tokens[mode]
            lat_values = latencies[mode]
            mean_chars = f"{statistics.mean(char_values):.0f}" if char_values else "n/a"
            p50_chars = f"{statistics.median(char_values):.0f}" if char_values else "n/a"
            mean_tokens = f"{statistics.mean(token_values):.0f}" if token_values else "n/a"
            p50_lat = f"{_p(lat_values, 0.50):.0f}" if lat_values else "n/a"
            p95_lat = f"{_p(lat_values, 0.95):.0f}" if lat_values else "n/a"
            lines.append(f"| {mode} | {mean_chars} | {p50_chars} | {mean_tokens} | {p50_lat} | {p95_lat} |")
        lines.append("")
        lines.append("- provider 보고 토큰은 두 모드가 사실상 같다. 엔드포인트가 SYSTEM 블록 중 마지막 하나만 전달하기 때문이다(아래 '결정적 제약' 참고). 입력 크기는 문자 수로 읽어야 한다.")
        lines.append("")
        if chars["character"] and chars["scene"]:
            reduction = 100.0 * (1 - statistics.mean(chars["scene"]) / statistics.mean(chars["character"]))
            lines.append(f"- scene 모드 입력 문자 수는 character 대비 평균 {reduction:.1f}% 작다.")
            lines.append("")

        lines.append("## 불일치 쌍 목록")
        lines.append("")
        lines.append("이유 코드 집합이 갈린 쌍만 적는다. character만 / scene만 열이 그 모드에서만 나온 코드다.")
        lines.append("")
        lines.append("| 쌍 | character 코드 | scene 코드 | character만 | scene만 |")
        lines.append("|---|---|---|---|---|")
        mismatched = [pid for pid in usable if pid not in code_matches]
        if mismatched:
            for pid in mismatched:
                char_codes = set(by_pair[pid]["character"].codes)
                scene_codes = set(by_pair[pid]["scene"].codes)
                lines.append(
                    "| {pid} | {c} | {s} | {co} | {so} |".format(
                        pid=pid,
                        c=", ".join(sorted(char_codes)) or "-",
                        s=", ".join(sorted(scene_codes)) or "-",
                        co=", ".join(sorted(char_codes - scene_codes)) or "-",
                        so=", ".join(sorted(scene_codes - char_codes)) or "-",
                    )
                )
        else:
            lines.append("| (없음) | | | | |")
        lines.append("")

        lines.append("## 코드별 불일치 빈도")
        lines.append("")
        lines.append("| 코드 | character에만 | scene에만 |")
        lines.append("|---|---:|---:|")
        for code in sorted(set(only_character) | set(only_scene)):
            lines.append(f"| {code} | {only_character.get(code, 0)} | {only_scene.get(code, 0)} |")
        if not (only_character or only_scene):
            lines.append("| (없음) | 0 | 0 |")
        lines.append("")

    failures = [t for t in turns if not t.ok and t.error != "provider-unconfigured"]
    if failures:
        lines.append("## provider 오류")
        lines.append("")
        for turn in failures:
            lines.append(f"- {turn.pair.pair_id} [{turn.mode}]: {turn.error}")
        lines.append("")

    lines.append("## 방법 · 한계")
    lines.append("")
    lines.append("- 데이터: outputs/character-natural-langfuse-20260914/sessions/*-r1.json 의 실제 세션 턴. 사용자 발화와 그에 대한 캐릭터 대사가 그대로 쌍이 된다.")
    lines.append("- 두 모드 입력은 완전히 같고 contextMode 블록만 다르다. 코드·극성·magnitude·topic evidence·flag/blocker를 모두 비교한다.")
    lines.append("- **챕터 2 미측정.** 저장소에 활성 캐릭터의 실제 ch2 대화 쌍이 없고, 아카이브 ch2(han-seoyun first-date-musical)는 assessor 어휘 세대가 달라(turn-assessment-v1, 8코드) 같은 표에 넣으면 코드 불일치 해석이 오염된다.")
    lines.append("- 모델·설정은 활성 번들의 assessor model config(assessor-gemini-3-6-flash-low-v1)를 그대로 쓴다. temperature는 명시하지 않으므로 같은 입력에도 실행 간 변동이 있을 수 있다 — 이 변동은 두 모드에 동일하게 적용된다.")
    lines.append("- 프롬프트 문자 수는 컴파일된 메시지 전체(모든 SYSTEM/USER 블록)의 합이다.")
    lines.append("")
    return "\n".join(lines)


def _results_path(suffix: str) -> Path:
    return OUT_DIR / ("results.jsonl" if not suffix else f"results-{suffix}.jsonl")


def _report_path(suffix: str) -> Path:
    return OUT_DIR / ("report.md" if not suffix else f"report-{suffix}.md")


def _load_results(path: Path) -> tuple[list[Turn], list[Pair]]:
    """저장된 results.jsonl 을 Turn 목록으로 되돌린다(provider 호출 없이 표만 재생성)."""

    turns: list[Turn] = []
    pairs: dict[str, Pair] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        pair = Pair(
            pair_id=row["pairId"],
            character=row["character"],
            turn=int(row["turn"]),
            user_message="",
            character_dialogue="",
        )
        pairs.setdefault(pair.pair_id, pair)
        turns.append(
            Turn(
                pair=pair,
                mode=row["mode"],
                ok=bool(row["ok"]),
                latency_ms=row["latencyMs"],
                input_chars=int(row["inputChars"]),
                input_tokens=row["inputTokens"],
                codes=tuple(row["codes"]),
                polarity=tuple(row["polarity"]),
                magnitude=tuple(row["magnitude"]),
                impacts=tuple(row["impacts"]),
                topics=tuple(row["topics"]),
                flags=tuple(row["flags"]),
                blockers=tuple(row["blockers"]),
                error=row.get("error"),
            )
        )
    return turns, list(pairs.values())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--turns", default=",".join(str(t) for t in DEFAULT_TURNS))
    parser.add_argument("--limit", type=int, default=None, help="쌍 수 상한(모드당 호출 수)")
    parser.add_argument("--pairs", default=None, help="쉼표로 구분한 pairId 화이트리스트(대조 재현용)")
    parser.add_argument("--out-suffix", default="", help="출력 접미사(report-<x>.md / results-<x>.jsonl)")
    parser.add_argument("--from-jsonl", action="store_true", help="provider 호출 없이 기존 results로 표만 재생성")
    parser.add_argument("--analysis-file", default=None, help="있으면 report 끝에 그대로 덧붙일 분석/결론 파일")
    parser.add_argument(
        "--assessor-config",
        default=None,
        help="번들이 고정한 assessor model config 대신 쓸 data/models revision(모델 후보 비교용)",
    )
    args = parser.parse_args()

    report_path = _report_path(args.out_suffix)
    results_path = _results_path(args.out_suffix)
    analysis_path = Path(args.analysis_file) if args.analysis_file else OUT_DIR / "analysis.md"

    _load_dotenv()

    if args.from_jsonl:
        results, pairs = _load_results(results_path)
        live = any(turn.ok for turn in results)
        reason = ""
    else:
        from relationship_quest_chat.adapters.content.file_source import FileContentSource
        from relationship_quest_chat.adapters.llm.factory import build_author_client
        from relationship_quest_chat.domain.content.resolvers import (
            quest_for_character_uid,
            resolve_model_config,
            resolve_persona_v5,
            resolve_quest_chapter,
            resolve_relationship_profile,
        )

        turns_wanted = tuple(int(x) for x in args.turns.split(",") if x.strip())
        source = FileContentSource(DATA)
        pairs = collect_pairs(turns_wanted)
        if args.pairs:
            wanted = {item.strip() for item in args.pairs.split(",") if item.strip()}
            pairs = [pair for pair in pairs if pair.pair_id in wanted]
        if args.limit is not None:
            pairs = pairs[: args.limit]

        contexts: dict[str, Any] = {}
        for slug, character_uid, chapter_uid in ACTIVE_CHARACTERS:
            quest = quest_for_character_uid(source, character_uid)
            content = resolve_quest_chapter(source, quest, chapter_uid)
            contexts[slug] = {
                "content": content,
                "persona": resolve_persona_v5(source, quest.persona_revision),
                "profile": resolve_relationship_profile(source, content.binding.profile_revision),
            }

        first_slug = ACTIVE_CHARACTERS[0][0]
        revision = contexts[first_slug]["content"].prompt_bundle.assessment.model_config_revision
        config = resolve_model_config(source, revision)
        api_key = os.environ.get(config.api_key_env)

        clients: dict[str, Any] = {}
        live = False
        reason = ""
        if not api_key:
            reason = (
                f"환경 변수 {config.api_key_env} 미설정(.env / compose.inline.env에 없음). "
                "컴파일·문자 수·토큰 추정만 수행한다."
            )
            print(f"[warn] {reason}")
        else:
            live = True
            for slug, _cuid, _chuid in ACTIVE_CHARACTERS:
                bundle = contexts[slug]["content"].prompt_bundle
                rev = args.assessor_config or bundle.assessment.model_config_revision
                clients.setdefault(
                    rev,
                    build_author_client(config=resolve_model_config(source, rev), api_key=api_key),
                )
            if args.assessor_config:
                print(f"[info] assessor config override: {args.assessor_config}")
            print(f"[info] assessor provider 준비 완료 ({len(clients)}개 config, env={config.api_key_env})")

        results = []
        total = len(pairs)
        for index, pair in enumerate(pairs, start=1):
            context = contexts[pair.character]
            bundle = context["content"].prompt_bundle
            client_rev = args.assessor_config or bundle.assessment.model_config_revision
            client = clients.get(client_rev) if live else None
            comparer = Comparer(client, model_config_version=args.assessor_config)
            for mode in CONTEXT_MODES:
                turn = comparer.run(
                    content=context["content"],
                    persona=context["persona"],
                    profile=context["profile"],
                    pair=pair,
                    mode=mode,
                )
                results.append(turn)
                status = "ok" if turn.ok else turn.error
                latency = f"{turn.latency_ms:.0f}" if turn.latency_ms is not None else "n/a"
                print(
                    f"[{index}/{total}] {pair.pair_id} {mode:9s} chars={turn.input_chars:5d} "
                    f"ms={latency:>6} codes={','.join(turn.codes) or '-'} ({status})",
                    flush=True,
                )

    report = build_report(turns=results, pairs=pairs, live=live, reason=reason)
    if analysis_path.exists():
        report = report + "\n" + analysis_path.read_text().rstrip("\n") + "\n"

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report)
    if not args.from_jsonl:
        with results_path.open("w") as handle:
            for turn in results:
                handle.write(
                    json.dumps(
                        {
                            "pairId": turn.pair.pair_id,
                            "character": turn.pair.character,
                            "turn": turn.pair.turn,
                            "mode": turn.mode,
                            "ok": turn.ok,
                            "latencyMs": turn.latency_ms,
                            "inputChars": turn.input_chars,
                            "inputTokens": turn.input_tokens,
                            "codes": list(turn.codes),
                            "polarity": list(turn.polarity),
                            "magnitude": list(turn.magnitude),
                            "impacts": list(turn.impacts),
                            "topics": list(turn.topics),
                            "flags": list(turn.flags),
                            "blockers": list(turn.blockers),
                            "error": turn.error,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
    print(f"[done] {report_path} · {results_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
