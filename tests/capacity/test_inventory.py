from scripts.capacity.audit import evaluate_call_inventory


def test_extra_consistently_bound_call_is_still_unexpected():
    expected = [{"call_id": 1, "member_id": 7}]
    runs = [{"id": "a", "user_id": "7"}, {"id": "b", "user_id": "7"}]
    calls = [
        {"call_id": 1, "member_id": 7, "run_id": "a"},
        {"call_id": 2, "member_id": 7, "run_id": "b"},
    ]
    assert not evaluate_call_inventory(expected, runs, calls)["ok"]
    assert evaluate_call_inventory(expected, runs[:1], calls[:1])["ok"]


def test_unbound_or_missing_call_cannot_disappear_from_inventory():
    expected = [{"call_id": 1, "member_id": 7}]
    calls = [{"call_id": 1, "member_id": 7, "run_id": None}]
    assert not evaluate_call_inventory(expected, [], calls)["ok"]
    assert not evaluate_call_inventory(expected, [], [])["ok"]
