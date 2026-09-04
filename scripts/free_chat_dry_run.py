"""활성 캐릭터 자유 통화의 provider dry-run/live 하네스.

통화는 완주(COMPLETED)한 playthrough에서만 열린다. 이 스크립트는
`tests/support/free_chat_journey.py`가 테스트에서 쓰는 것과 같은 순서로 — 스크립트된
가짜 assessment로 ch1~3을 PASS시켜(실 provider 호출 없음) 그 playthrough를 만든 뒤,
통화 챕터에서만 pipeline factory를 실제 `PipelineFactory(EnvRoleClientFactory())`로
바꿔 낀다. 통화 챕터의 번들은 `assessment: null`이라 대사 생성 말고는 아무 provider도
부르지 않는다(assessor 호출 0회 — CLAUDE.md §5 참고).

`--dry-run`(기본값)은 컴파일된 첫 사용자 턴의 대사 프롬프트만 출력하고 provider를
부르지 않는다. `--live`는 오프닝 검토용 생성 1회 + `--turns`만큼의 실제 사용자 턴을
실제 provider로 부른다(오프닝 검토용 생성은 실제 run의 turn-0 문구로 반영되지 않는다 —
`RunStore`는 기본값 `generated_session_opening_enabled=False`라서 실제 run은 고정
인사말로 시작한다; 아래 참고).

절대 API 키를 로그·표준출력에 찍지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory  # noqa: E402
from relationship_quest_chat.application.pipeline import PipelineFactory  # noqa: E402
from relationship_quest_chat.application.run_support import history_with_opening  # noqa: E402
from relationship_quest_chat.domain.prompting.split_inputs import (  # noqa: E402
    DialoguePromptInput,
    OpeningPromptInput,
)
from tests.support.free_chat_journey import (  # noqa: E402
    PASS_TURNS,
    _pass_pipeline,
    free_chat_store,
)

USER_ID = "free-chat-dry-run"

CHARACTERS = {
    "lee-seoyeon": {
        "character_uid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
        "chapter_uids": (
            "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
            "4b0be885-922a-406c-9f66-31a048155c93",
            "d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5",
        ),
        "free_chat_uid": "0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa",
        "backgrounds": ("CAFE", "EXHIBITION", "YAJANG"),
    },
    "lee-haeun": {
        "character_uid": "481c1c0e-d1c8-46c1-bd9c-823660c1e39a",
        "chapter_uids": (
            "4a0d2292-c644-42ad-852f-97a892854fdd",
            "6eb9ae63-edb9-474f-98ce-53157c52098c",
            "d6d0bf24-001e-4b74-9990-a1307f684c57",
        ),
        "free_chat_uid": "ca9ccf9d-bdf1-428c-b010-9bf2728c06ba",
        "backgrounds": ("CAFE", "BOOKSTORE", "HOME"),
    },
    "han-somin": {
        "character_uid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
        "chapter_uids": (
            "495aea8d-fd46-474b-a1b3-62d718020e03",
            "e9558ae6-4120-4e5c-a683-9d578d428cf6",
            "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
        ),
        "free_chat_uid": "754c4f04-d557-4b10-a025-9550766b57e7",
        "backgrounds": ("CAFE", "PARK", "REHEARSAL_ROOM"),
    },
    "park-sera": {
        "character_uid": "79a8a81a-aa02-4a97-b4de-36e37bd923ae",
        "chapter_uids": (
            "8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9",
            "e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1",
            "63d777c8-a83c-430f-b58b-8dd2911e3c4a",
        ),
        "free_chat_uid": "a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10",
        "backgrounds": ("CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"),
    },
    "seo-jian": {
        "character_uid": "d52fae6c-e439-4b47-beb7-8c00485be58f",
        "chapter_uids": (
            "d999f04d-58ec-47d5-863f-551d92f977b2",
            "a680cd90-ccf9-4e4e-9001-be0b2a9c95b3",
            "290a798c-aa11-4d8b-815f-a69594e25f01",
        ),
        "free_chat_uid": "9780c8c6-9beb-4ed8-af13-1bc067105012",
        "backgrounds": ("LIBRARY", "CAMPUS_STREET", "WALK_HOME"),
    },
}

# 두 가지 사용자 스크립트. "default"는 사용자가 먼저 약속을 신청하므로 "먼저 약속
# 제안이 자연스러운지" 체크리스트 항목은 **캐릭터의 선제안 여부**를 검증하지 못한다
# (그 항목은 이 스크립트로는 항상 "미검증"이다 — 리뷰 문서 §4 follow-up 참고). 캐릭터가
# 스스로 약속을 먼저 꺼내는지 보려면 "no-proposal"을 쓴다 — 사용자 쪽에서는 끝까지
# 신청하지 않고, 캐릭터가 자기 발화로 제안을 꺼내는지만 관찰한다.
USER_SCRIPTS = {
    "default": ("뭐 해?", "오늘 좀 피곤하다", "다음 주에 볼래?", "이제 끊을게"),
    "no-proposal": ("뭐 해?", "오늘 좀 피곤하다", "재밌는 일 있었어?", "이제 끊을게"),
}


def _require_gemini_key() -> None:
    load_dotenv(REPO / ".env")
    import os

    if not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit(
            "GEMINI_API_KEY가 .env에 없습니다 — provider 호출 전에 키를 채워 주세요."
        )


def _open_call_run(store, *, config: dict, background: str, idem: str) -> tuple[str, object]:
    from uuid import UUID

    run = store.resume_or_create_session(
        UUID(config["character_uid"]),
        UUID(config["free_chat_uid"]),
        user_id=USER_ID,
        idempotency_key=idem,
        background=background,
    )
    run_id = run["runId"]
    rec = store._ctx.runs[run_id]
    return run_id, rec


def _first_turn_dialogue_input(store, rec, user_script: tuple[str, ...]) -> DialoguePromptInput:
    return DialoguePromptInput(
        chapter_key=rec.snapshot.contract.chapter_key,
        scene_key=rec.snapshot.contract.scene_key,
        meeting_context=None,
        history=history_with_opening(rec.snapshot),
        current_user_message=user_script[0],
        prior_chapter_transcripts=rec.prior_archives,
        user_display_name=store._pipeline_factory.user_display_name,
    )


def _opening_prompt_input(store, rec) -> OpeningPromptInput:
    return OpeningPromptInput(
        chapter_key=rec.snapshot.contract.chapter_key,
        scene_key=rec.snapshot.contract.scene_key,
        meeting_context=None,
        prior_chapter_transcripts=rec.prior_archives,
        user_display_name=store._pipeline_factory.user_display_name,
    )


def dry_run(store, *, config: dict, background: str, user_script: tuple[str, ...]) -> dict:
    """컴파일된 첫 사용자 턴 프롬프트만 출력한다 — provider 호출 없음."""

    run_id, rec = _open_call_run(
        store, config=config, background=background, idem=f"dryrun-{background.lower()}"
    )
    prompt_input = _first_turn_dialogue_input(store, rec, user_script)
    _, compiled = rec.pipeline._prepare_dialogue(persona=rec.persona, prompt_input=prompt_input)
    return {
        "mode": "dry-run",
        "background": background,
        "runId": run_id,
        "promptVersion": compiled.prompt_version,
        "modelConfigVersion": compiled.model_config_version,
        "messages": [{"role": m.role.value, "content": m.content} for m in compiled.messages],
    }


def live_run(
    store, *, config: dict, background: str, turns: int, user_script: tuple[str, ...]
) -> dict:
    """오프닝 검토용 생성 1회 + `turns`만큼의 실제 사용자 턴을 실제 provider로 부른다."""

    idem = f"live-{background.lower()}"
    run_id, rec = _open_call_run(store, config=config, background=background, idem=idem)

    opening_input = _opening_prompt_input(store, rec)
    generated_opening = _retry_once(
        lambda: rec.pipeline.generate_opening(persona=rec.persona, prompt_input=opening_input)
    )
    dialogue_calls = 1

    transcript: list[dict] = [
        {
            "role": "character",
            "label": "opening(review, not persisted as run turn-0)",
            "text": generated_opening.dialogue,
        },
        {
            "role": "character",
            "label": "opening(session turn-0, fixed line — opening_enabled=False)",
            "text": rec.snapshot.opening_dialogue,
        },
    ]
    for message in user_script[:turns]:
        _retry_once(lambda m=message: store.send_message(run_id, m, user_id=USER_ID))
        dialogue_calls += 1
    store.end(run_id, user_id=USER_ID, client_action_id=f"{idem}-end")

    dto = store.get(run_id, user_id=USER_ID)
    for entry in dto["messages"]:
        if entry["turnNo"] == 0:
            continue
        transcript.append({"role": entry["role"], "label": None, "text": entry["text"]})

    return {
        "mode": "live",
        "background": background,
        "runId": run_id,
        "dialogueCalls": dialogue_calls,
        "assessorCalls": 0,
        "transcript": transcript,
        "chapterStatus": dto["chapter"]["status"],
    }


def _retry_once(call):
    """provider 호출을 실행하고, 실패하면(quota/rate limit/output validation) 1회만
    재시도한다. 두 번째도 실패하면 예외를 그대로 올려 정직하게 실패를 보고한다."""

    try:
        return call()
    except Exception as exc:  # noqa: BLE001 — provider/validation error, retried once
        print(f"provider call failed once, retrying: {exc}", file=sys.stderr)
        return call()


def build_store(config: dict):
    from uuid import UUID

    store = free_chat_store()
    factory = store._pipeline_factory
    character_uid = UUID(config["character_uid"])
    for number, chapter_uid_text in enumerate(config["chapter_uids"], start=1):
        factory.pipeline = _pass_pipeline()
        run = store.resume_or_create_session(
            character_uid,
            UUID(chapter_uid_text),
            user_id=USER_ID,
            idempotency_key=f"ch{number}",
        )
        for index in range(PASS_TURNS):
            store.send_message(run["runId"], f"말 {index}", user_id=USER_ID)
        store.drain_assessments()
        final = store.finalize(
            run["runId"], user_id=USER_ID, client_action_id=f"ch{number}-fin"
        )
        assert final["settlement"]["outcome"] == "PASS", final["settlement"]
    journey = store.character_journey(character_uid, user_id=USER_ID)
    assert journey["journeyStatus"] == "COMPLETED", journey["journeyStatus"]
    assert journey["capabilities"]["freeChat"]["unlocked"]
    return store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--character", choices=tuple(CHARACTERS), default="park-sera")
    parser.add_argument("--background")
    parser.add_argument("--list-backgrounds", action="store_true")
    parser.add_argument("--turns", type=int, default=4)
    parser.add_argument("--user-script", choices=tuple(USER_SCRIPTS), default="default")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    config = CHARACTERS[args.character]
    if args.list_backgrounds:
        print("\n".join(config["backgrounds"]))
        return 0
    background = args.background or config["backgrounds"][0]
    if background not in config["backgrounds"]:
        parser.error(
            f"--background must be one of {', '.join(config['backgrounds'])} "
            f"for {args.character}"
        )

    live = bool(args.live)
    user_script = USER_SCRIPTS[args.user_script]
    if live:
        _require_gemini_key()

    store = build_store(config)
    if not live:
        # ch1~3의 fake pipeline은 이미 실행됐다(provider 호출 없음). 이제 통화만 실
        # PipelineFactory로 바꿔 낀다 — dry-run은 컴파일만 하므로 이 시점에도 provider는
        # 아직 호출되지 않는다.
        store._ctx.pipeline_factory = PipelineFactory(EnvRoleClientFactory())
        result = dry_run(
            store, config=config, background=background, user_script=user_script
        )
    else:
        budget = 1 + args.turns
        print(
            f"call budget: character={args.character} background={background} "
            f"dialogue_calls={budget} "
            "(opening 1 + turns) assessor_calls=0",
            file=sys.stderr,
        )
        store._ctx.pipeline_factory = PipelineFactory(EnvRoleClientFactory())
        result = live_run(
            store,
            config=config,
            background=background,
            turns=args.turns,
            user_script=user_script,
        )

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
