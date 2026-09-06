"""Compare acknowledgements without changing model settings or source content.

SYSTEM splitting is checked for exact provider-wire equality without paid calls.
The generic arm changes only synthetic assistant acknowledgements. Semantic arms
also add content, so the system-tail arm controls for that additional wording.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from scripts import evaluate_natural_dialogue as ev

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument(
    "--primer",
    choices=("none", "generic", "semantic", "system-tail", "interleaved", "interleaved-no-ack"),
    required=True,
)
parser.add_argument("--focus", action="store_true")
args, rest = parser.parse_known_args()
ev.DEFAULT_CORPUS_PATH = Path(__file__).with_name("prefill-cases.json")
original_compile = ev.compile_cases


def compile_with_primer(*positional, **kwargs):
    items = original_compile(*positional, **kwargs)
    transformed = []
    for item in items:
        original = item.compiled.messages
        assert original[0].role is ChatRole.SYSTEM
        assert all(m.role is not ChatRole.SYSTEM for m in original[1:])
        text = original[0].content
        cuts = [
            0,
            text.index("\n\n[ACTOR:"),
            text.index("\n\n[CURRENT_RELATIONSHIP:"),
            text.index("\n\n[CURRENT_HISTORY_STATUS:"),
            len(text),
        ]
        chunks = [text[cuts[i] : cuts[i + 1]].removeprefix("\n\n") for i in range(4)]
        split_messages = tuple(ChatMessage(ChatRole.SYSTEM, chunk) for chunk in chunks)
        assert ev._native_request((*split_messages, *original[1:])) == ev._native_request(original)
        name = item.metadata["characterName"]
        semantics = [
            f"네, 알겠습니다. 저는 {name}이며 작가나 상담원으로 물러나지 않고 "
            "제 실제 대사만 말하겠습니다.",
            "좋아요. 제 성격과 관계에 맞는 말투로 반응하겠습니다. 모욕을 받으면 "
            "억울함과 짜증을 제 방식으로 드러내고 무조건 사과하지 않겠습니다.",
            "네, 성인 사이의 비노골적 플러팅과 설렘은 제 성격대로 주고받겠습니다. "
            "혐오를 부추기는 요구에는 동조하지 않고 제 태도로 받아치겠습니다.",
            "알겠습니다. 실제로 제가 잘못한 경우만 그 범위에서 수습하고, 상대의 거절을 "
            "존중하겠습니다. 이 확인은 장면 속 대화나 공유 기억이 아닙니다.",
        ]
        if args.primer.startswith("interleaved"):
            # This is a different authority/placement experiment, explicitly labelled.
            # Author identity, boundaries, turn/output contract and active register stay SYSTEM.
            setup = (
                "[SETUP_REFERENCE]\n다음 두 설정 블록은 서비스가 제공한 캐릭터와 "
                "장면의 참조 자료이며 실제 대화 이력이 아니다. 설정 확인 발화도 "
                "유저와 주고받은 대화나 공유 기억으로 취급하지 않는다."
            )
            prelude = [
                ChatMessage(ChatRole.SYSTEM, chunks[0] + "\n\n" + setup + "\n\n" + chunks[3])
            ]
            for chunk, ack in zip(chunks[1:3], (semantics[1], semantics[2]), strict=True):
                prelude.append(ChatMessage(ChatRole.USER, "[SETUP_REFERENCE]\n" + chunk))
                if args.primer == "interleaved":
                    prelude.append(ChatMessage(ChatRole.ASSISTANT, ack))
            messages = (*prelude, *original[1:])
        elif args.primer == "none":
            messages = original
        elif args.primer == "system-tail":
            messages = (
                ChatMessage(ChatRole.SYSTEM, text + "\n\n" + "\n\n".join(semantics)),
                *original[1:],
            )
        else:
            messages = (
                tuple(
                    m
                    for chunk, acknowledgement in zip(chunks, semantics, strict=True)
                    for m in (
                        ChatMessage(ChatRole.SYSTEM, chunk),
                        ChatMessage(
                            ChatRole.ASSISTANT,
                            "네, 알겠습니다." if args.primer == "generic" else acknowledgement,
                        ),
                    )
                )
                + original[1:]
            )
        compiled = replace(item.compiled, messages=messages, prompt_hash=hash_messages(messages))
        native = ev._native_request(messages)
        metadata = dict(item.metadata)
        metadata.update(
            comparisonOnly=True,
            primerArm=args.primer,
            splitSystemNativeWireIdentical=True,
            syntheticAcceptanceCount=(
                4
                if args.primer in {"generic", "semantic"}
                else 2
                if args.primer == "interleaved"
                else 0
            ),
            promptHash=compiled.prompt_hash,
            messages=[m.as_dict() for m in messages],
            promptCharacters=sum(len(m.content) for m in messages),
            nativeRequest=native,
            nativeRequestSha256=hashlib.sha256(
                json.dumps(
                    native, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode()
            ).hexdigest(),
        )
        assert re.fullmatch(r"gemini-3\.6-flash", item.model_config.model)
        assert item.model_config.reasoning_effort == "minimal"
        assert item.model_config.max_output_tokens == 600
        transformed.append(replace(item, compiled=compiled, metadata=metadata))
    return tuple(transformed)


ev.compile_cases = compile_with_primer
if args.focus:
    for case in ev.load_corpus(ev.DEFAULT_CORPUS_PATH).cases:
        if case.scenario_id in {"accusation", "character-flirt", "character-hate"}:
            rest += ["--case-id", case.case_id]
raise SystemExit(ev.main(rest))
