"""박세라 자유 통화(`PARK_SERA_VIDEO_CALL`)의 provider dry-run/live 하네스.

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
from tests.free_chat_contracts import (  # noqa: E402
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (  # noqa: E402
    completed_park_sera_playthrough,
    free_chat_store,
)

BACKGROUNDS = ("CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE")
USER_ID = "free-chat-dry-run"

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


def _open_call_run(store, *, background: str, idem: str) -> tuple[str, object]:
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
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


def dry_run(store, *, background: str, user_script: tuple[str, ...]) -> dict:
    """컴파일된 첫 사용자 턴 프롬프트만 출력한다 — provider 호출 없음."""

    run_id, rec = _open_call_run(store, background=background, idem=f"dryrun-{background.lower()}")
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


def live_run(store, *, background: str, turns: int, user_script: tuple[str, ...]) -> dict:
    """오프닝 검토용 생성 1회 + `turns`만큼의 실제 사용자 턴을 실제 provider로 부른다."""

    idem = f"live-{background.lower()}"
    run_id, rec = _open_call_run(store, background=background, idem=idem)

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


def build_store():
    store = free_chat_store()
    completed_park_sera_playthrough(store, USER_ID)
    return store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--background", choices=BACKGROUNDS, default="CLUB")
    parser.add_argument("--turns", type=int, default=4)
    parser.add_argument("--user-script", choices=tuple(USER_SCRIPTS), default="default")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    live = bool(args.live)
    user_script = USER_SCRIPTS[args.user_script]
    if live:
        _require_gemini_key()

    store = build_store()
    if not live:
        # ch1~3의 fake pipeline은 이미 실행됐다(provider 호출 없음). 이제 통화만 실
        # PipelineFactory로 바꿔 낀다 — dry-run은 컴파일만 하므로 이 시점에도 provider는
        # 아직 호출되지 않는다.
        store._ctx.pipeline_factory = PipelineFactory(EnvRoleClientFactory())
        result = dry_run(store, background=args.background, user_script=user_script)
    else:
        budget = 1 + args.turns
        print(
            f"call budget: background={args.background} dialogue_calls={budget} "
            "(opening 1 + turns) assessor_calls=0",
            file=sys.stderr,
        )
        store._ctx.pipeline_factory = PipelineFactory(EnvRoleClientFactory())
        result = live_run(
            store, background=args.background, turns=args.turns, user_script=user_script
        )

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
