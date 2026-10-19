from __future__ import annotations

import pytest

from relationship_quest_chat.assessment_worker.jev_affinity import points_from_probabilities


@pytest.mark.parametrize(
    ("index", "expected"),
    [(0, -10), (2, 0), (3, 5), (5, 7), (9, 20)],
)
def test_score_rubric_points(index: int, expected: int) -> None:
    assert points_from_probabilities({str(index): 1.0}) == expected


def test_fractional_points_are_rounded_up_and_small_noise_is_zero() -> None:
    assert points_from_probabilities({"3": 0.5, "4": 0.5}) == 6
    assert points_from_probabilities({"2": 0.8, "3": 0.2}) == 0


def test_invalid_probabilities_are_rejected() -> None:
    with pytest.raises(ValueError):
        points_from_probabilities({"3": 0.4})
