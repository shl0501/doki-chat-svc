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
        ("_close", "_resume_no_proposal_settlement"),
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
