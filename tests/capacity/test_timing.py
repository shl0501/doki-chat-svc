from scripts.capacity.timing import correlate


def test_per_request_intervals_do_not_subtract_unrelated_percentiles():
    requests = [{"api_turn_id": "turn-a", "ok": True, "operation": "message"}]
    expected = [{"api_turn_id": "turn-a", "generation_job_id": "job-a", "generation_attempt": 2}]
    api = [{"turnId": "turn-a", "started": 10.0, "completed": 11.0}]
    provider = [
        {
            "jobId": "job-a",
            "attempt": 2,
            "providerStartedAtMonotonicMs": 10200,
            "providerCompletedAtMonotonicMs": 10900,
        },
        {
            "jobId": "unrelated",
            "attempt": 1,
            "providerStartedAtMonotonicMs": 0,
            "providerCompletedAtMonotonicMs": 100000,
        },
    ]
    result = correlate(requests, expected, api, provider)
    assert result["missing"] == []
    assert result["server_added"]["p95_ms"] == 300


def test_missing_and_invalid_intervals_are_failures_not_zero_filled():
    requests = [{"api_turn_id": "t", "ok": True, "operation": "message"}]
    expected = [{"api_turn_id": "t", "generation_job_id": "j", "generation_attempt": 1}]
    api = [{"turnId": "t", "started": 3, "completed": 2}]
    assert correlate(requests, expected, api, [])["missing"]
    provider = [
        {
            "jobId": "j",
            "attempt": 1,
            "providerStartedAtMonotonicMs": 3000,
            "providerCompletedAtMonotonicMs": 1000,
        }
    ]
    assert correlate(requests, expected, api, provider)["invalid"]


def test_provider_retries_and_overlapping_intervals_count_only_union():
    requests = [{"api_turn_id": "t", "ok": True, "operation": "message"}]
    expected = [{"api_turn_id": "t", "generation_job_id": "j", "generation_attempt": 1}]
    api = [{"turnId": "t", "started": 0, "completed": 2}]
    provider = [
        {
            "jobId": "j",
            "attempt": 1,
            "providerStartedAtMonotonicMs": 100,
            "providerCompletedAtMonotonicMs": 900,
        },
        {
            "jobId": "j",
            "attempt": 1,
            "providerStartedAtMonotonicMs": 800,
            "providerCompletedAtMonotonicMs": 1500,
        },
    ]
    result = correlate(requests, expected, api, provider)
    assert result["missing"] == []
    assert result["server_added"]["p95_ms"] == 600


def test_start_finish_events_pair_without_using_another_attempt():
    from scripts.capacity.timing import pair_provider_intervals

    rows = [
        {
            "event": "provider.call_started",
            "jobId": "j",
            "attempt": 1,
            "providerStartedAtMonotonicMs": 20,
        },
        {
            "event": "provider.call_started",
            "jobId": "j",
            "attempt": 2,
            "providerStartedAtMonotonicMs": 30,
        },
        {
            "event": "provider.call_finished",
            "jobId": "j",
            "attempt": 2,
            "providerCompletedAtMonotonicMs": 40,
        },
        {
            "event": "provider.call_finished",
            "jobId": "j",
            "attempt": 1,
            "providerCompletedAtMonotonicMs": 50,
        },
    ]
    paired = pair_provider_intervals(rows)
    assert [(r["attempt"], r["providerStartedAtMonotonicMs"]) for r in paired] == [(2, 30), (1, 20)]


def test_event_window_uses_byte_offsets_and_excludes_old_and_later_rows(tmp_path):
    from scripts.capacity.timing import read_events

    path = tmp_path / "service.log"
    before = '{"event":"stale","label":"이전"}\n'.encode()
    current = b'INFO {"event":"current","capacityAtMonotonicSeconds":123}\n'
    after = b'{"event":"later"}\n'
    path.write_bytes(before + current + after)
    assert read_events(path, start_byte=len(before), end_byte=len(before + current)) == [
        {"event": "current", "capacityAtMonotonicSeconds": 123}
    ]
