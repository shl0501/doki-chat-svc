from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "src" / "relationship_quest_chat" / "application"


def test_context_bound_is_gone() -> None:
    text = (APP / "run_support.py").read_text()
    assert "class ContextBound" not in text


def _attribute_calls(path: Path) -> set[tuple[str, str]]:
    tree = ast.parse(path.read_text(), filename=str(path))
    found: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "self"
            and node.attr.startswith("_")
        ):
            found.add((node.value.attr, node.attr))
    return found


def test_turn_and_close_do_not_call_private_cross_methods() -> None:
    turn_calls = _attribute_calls(APP / "turn_intake.py")
    close_calls = _attribute_calls(APP / "chapter_close.py")
    forbidden = {
        ("_close", "_handle_final"),
        ("_close", "_retry_final"),
        ("_turns", "_replay"),
        ("_turns", "_retry_pending_assessment"),
    }
    assert not (turn_calls & forbidden)
    assert not (close_calls & forbidden)


def test_collaborator_protocols_exist() -> None:
    from relationship_quest_chat.application.collaborators import (
        ChapterSettlement,
        TurnRecovery,
    )
    from relationship_quest_chat.application.run_handle import RunHandle

    assert TurnRecovery
    assert ChapterSettlement
    assert RunHandle


def test_no_proposal_settlement_recovery_surface_is_gone() -> None:
    """자동 FAIL 정산으로 되돌아갈 수 있는 진입점이 코드에 남아 있으면 안 된다.

    resume_no_proposal_settlement은 "제안 없는 소진된 챕터를 그 자리에서 정산한다"는
    뜻이었다. 지금 그 결정은 오직 api-server가 부르는 /finalize의 것이고, 소진된 run은
    RESOLVING으로 남아 기다린다. 메서드가 남아 있으면 다음 작업자가 "이미 있는 복구
    헬퍼"로 오해하고 일반 턴 경로에 다시 연결하기 쉽다 — 그러면 예산 소진이 곧 FAIL이
    되는 옛 동작이 조용히 부활한다.

    pending_no_proposal_settlement 술어도 같은 이유로 제거한다: 호출자가 없는데도
    "복구해야 할 상태"라는 이름으로 남아 있으면 그 부활을 유도한다.
    """

    from relationship_quest_chat.application.chapter_close import ChapterClose
    from relationship_quest_chat.application.collaborators import ChapterSettlement
    from relationship_quest_chat.application.run_support import RunRecord

    assert not hasattr(ChapterClose, "resume_no_proposal_settlement")
    assert not hasattr(ChapterSettlement, "resume_no_proposal_settlement")
    assert not hasattr(RunRecord, "pending_no_proposal_settlement")
    for module in ("chapter_close.py", "collaborators.py", "run_support.py", "turn_intake.py"):
        text = (APP / module).read_text()
        assert "resume_no_proposal_settlement" not in text
        assert "pending_no_proposal_settlement" not in text


# 종단 생성·출력 안전·음성 — 정산 전용 finalize가 절대 도달하면 안 되는 호출들.
_TERMINAL_PROVIDER_CALLS = frozenset(
    {
        "generate_dialogue",
        "generate_final_dialogue",
        "generate_user_final_message",
        "speak",
        "speak_final_dialogue",
        "evaluate_output",
    }
)


def _reachable_from(entry: str, roots: list[Path]) -> set[str]:
    """Every function name transitively reachable from `entry` across `roots`."""

    definitions: dict[str, list[ast.AST]] = {}
    for root in roots:
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    definitions.setdefault(node.name, []).append(node)
    seen: set[str] = set()
    stack = [entry]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in definitions.get(name, []):
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                func = sub.func
                if isinstance(func, ast.Attribute):
                    stack.append(func.attr)
                elif isinstance(func, ast.Name):
                    stack.append(func.id)
    return seen


def test_finalize_reaches_no_provider_call() -> None:
    """`/finalize`에서 도달 가능한 코드에 provider 호출이 하나도 없어야 한다.

    정산 전용 finalize의 핵심 계약이다: 대사도, 그 대사의 안전 평가도, TTS도 만들지
    않는다. 스크립트된 더블의 호출 목록을 세는 테스트는 "이번 시나리오에서 안 불렸다"만
    말하지만, 이 테스트는 **구조적으로 부를 수 없다**를 말한다 — 어떤 분기로도.

    이름 기반 도달성이라 과하게 넓게 잡는 쪽으로 틀린다(같은 이름의 무관한 함수까지
    따라간다). 그 방향의 오류는 안전하다: 실제로 없는 호출을 있다고 잘못 보고할 뿐,
    있는 호출을 놓치지 않는다.

    유일하게 도달 가능한 provider 호출은 `assess_turn`이고, 그것은 의도된 것이다:
    인라인 모드에서 커밋됐지만 투영되지 않은 **일반 턴** assessment를 배리어 전에
    한 번 되살리는 경로다(`retry_pending_assessment`). 종단 생성이 아니라 이미 사용자가
    말한 턴을 반영하는 일이며, 그것 없이는 배리어가 마지막 턴을 못 본 채 판단한다.
    그래서 이 테스트는 "provider가 전무하다"가 아니라 "종단 생성·안전·음성이 전무하다"를
    고정한다 — 계약이 실제로 말하는 바가 그것이다.
    """

    reachable = _reachable_from("finalize", [APP])
    assert "resume_settlement" in reachable  # 도달성 계산 자체가 살아 있다는 확인
    assert not (reachable & _TERMINAL_PROVIDER_CALLS)
    # 되살아나면 안 되는 종단 재시도 진입점도 도달 불가여야 한다.
    assert "retry_final" not in reachable
    assert "_complete_final" not in reachable
