"""Failure classification is fixed before overload, and never hides failed requests."""


def request_failures(requests, *, expected_overload):
    expected, unexpected = [], []
    pairs = {(503, "ASSESSMENT_CAPACITY_EXCEEDED"), (429, "GENERATION_CAPACITY_EXCEEDED")}
    for row in requests:
        if row["ok"]:
            continue
        retry_after = row.get("retry_after")
        bounded_retry = (
            isinstance(retry_after, str) and retry_after.isdecimal() and int(retry_after) >= 1
        )
        declared = (
            expected_overload
            and row["phase"] == "paced"
            and row["operation"] == "message"
            and (row["status"], row["code"]) in pairs
            and row.get("retryable") is True
            and bounded_retry
        )
        (expected if declared else unexpected).append(row)
    return {
        "expected_rejections": len(expected),
        "expected_rejection_rows": expected,
        "unexpected": unexpected,
    }
