from scripts.probe_inline_process_loss import evaluate


def test_process_loss_requires_sigkill_and_durable_attempt_sequence():
    evidence = dict(
        accepted_database=dict(
            status="GENERATING_TEXT",
            attempts=1,
            credit="RESERVED",
            dialogues=0,
            lease_released=False,
        ),
        killed_returncode=-9,
        wire_failure=True,
        recovered=1,
        recovered_again=0,
        failed=dict(
            status="FAILED",
            attempts=1,
            last_error_code="INLINE_LEASE_EXPIRED",
            credit="RELEASED",
            credit_attempt=1,
            lease_released=True,
            terminals=[("failed", 1)],
        ),
        final=dict(
            status="READY",
            attempts=2,
            credit="ASSESSMENT",
            credit_attempt=2,
            lease_released=True,
            terminals=[("failed", 1), ("output_ready", 2)],
            dialogues=1,
            dialogue_rows=[
                dict(turn_no=1, user_message="hello", character_dialogue="Recovered response.")
            ],
        ),
        active_before_stale=dict(
            status="GENERATING_TEXT", attempts=2, credit="RESERVED", credit_attempt=2
        ),
        active_after_stale=dict(
            status="GENERATING_TEXT", attempts=2, credit="RESERVED", credit_attempt=2
        ),
        wire_terminal_matches_database=True,
        same_job=True,
        stale_commit_rejected=True,
        retry_ready=True,
        released=True,
    )
    assert all(evaluate(evidence).values())
    evidence["killed_returncode"] = 0
    assert not evaluate(evidence)["actual_sigkill"]
    evidence["killed_returncode"] = -9
    evidence["final"]["terminals"].append(("output_ready", 1))
    assert not evaluate(evidence)["exact_terminal_attempts"]

    evidence["final"]["dialogue_rows"][0]["character_dialogue"] = "wrong"
    assert not evaluate(evidence)["one_canonical_dialogue"]
    evidence["active_after_stale"]["credit"] = "RELEASED"
    assert not evaluate(evidence)["stale_attempt_fenced"]
    evidence["final"]["terminals"] = [("output_ready", 2)]
    assert not evaluate(evidence)["exact_terminal_attempts"]
    evidence["final"]["terminals"] = [("failed", 1), ("output_ready", 1)]
    assert not evaluate(evidence)["exact_terminal_attempts"]
