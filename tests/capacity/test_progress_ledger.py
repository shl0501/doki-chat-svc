import json

from scripts.capacity.progress_ledger import ProgressLedger, reduce_progress


def test_censored_arrivals_and_private_fields(tmp_path):
    p = tmp_path / "progress.jsonl"
    log = ProgressLedger(p)
    log.emit("config", logical_calls=1000, actors=300, action_rate=15, scheduled_actions=4500)
    log.emit("phase", phase="paced")
    log.emit("arrival", phase="paced", outcome="busy", action="message")
    log.emit("arrival", phase="paced", outcome="started", action="end_retry")
    log.start("message", "paced")
    result = reduce_progress(p, termination="timeout")
    assert result["requests"]["right_censored"] == 1
    assert result["schedule"]["busy"] == 1
    assert result["schedule"]["planned_actions"]["end_retry"] == 1
    assert result["schedule"]["not_yet_observed_opportunities"] == 4498
    assert result["audit_verdict"] == "INCOMPLETE"
    assert result["overall_verdict"] == "FAIL_TIMEOUT"
    assert result["workload_semantics"] == "mixed_lifecycle"
    log.close()


def test_partial_tail_allowed_but_interior_corruption_fails_closed(tmp_path):
    p = tmp_path / "progress.jsonl"
    log = ProgressLedger(p)
    log.emit("phase", phase="cleanup")
    log.close()
    with p.open("ab") as f:
        f.write(b'{"seq":')
    result = reduce_progress(p, termination="timeout")
    assert result["truncated_tail"] and result["last_phase"] == "cleanup"
    with p.open("ab") as f:
        f.write(b"\n{}\n")
    result = reduce_progress(p, termination="timeout")
    assert not result["evidence_valid"]
    assert result["overall_verdict"] != "PASS"


def test_complete_requires_all_verdicts_and_streams_close(tmp_path):
    p = tmp_path / "progress.jsonl"
    log = ProgressLedger(p)
    log.emit("config", logical_calls=1, actors=1, action_rate=1, scheduled_actions=1)
    log.emit("arrival", phase="paced", outcome="started", action="message")
    rid = log.start("message", "paced")
    log.emit("stream_open", request_id=rid, phase="paced")
    log.emit("stream_close", request_id=rid, phase="paced")
    log.finish(rid, "paced", "completed", True)
    for phase in ("workload", "cleanup", "audit", "overall"):
        log.emit("verdict", phase=phase, verdict="PASS")
    log.close()
    r = reduce_progress(p, termination="complete")
    assert r["overall_verdict"] == "PASS"
    assert r["client_http_streams"] == {
        "live_at_last_record": 0,
        "peak": 1,
        "opened": 1,
        "closed": 1,
    }
    assert r["server_sse_established"] is None


def test_duplicate_finish_sequence_and_nonfinite_are_invalid(tmp_path):
    import pytest

    for index, extra in enumerate(
        [
            dict(kind="request_finish", request_id=1, phase="paced", outcome="completed", ok=True),
            dict(kind="request_start", request_id=1, phase="paced", operation="message"),
            dict(kind="phase", phase="cleanup", monotonic=float("nan")),
            dict(kind="verdict", phase="cleanup", verdict="PASS"),
        ]
    ):
        p = tmp_path / str(index)
        log = ProgressLedger(p)
        rid = log.start("message", "paced")
        log.finish(rid, "paced", "completed", True)
        log.emit("verdict", phase="cleanup", verdict="FAIL")
        log.close()
        row = dict(seq=4, monotonic=1e20) | extra
        if "monotonic" in extra:
            row = {"seq": 4, **extra}
        with p.open("a") as f:
            f.write(json.dumps(row) + "\n")
        assert not reduce_progress(p)["evidence_valid"]
    p = tmp_path / "private"
    log = ProgressLedger(p)
    with pytest.raises(ValueError):
        log.emit("identity", request_id=1, phase="paced", token="secret")
    log.close()


def test_torn_utf8_tail_remains_censored(tmp_path):
    p = tmp_path / "progress.jsonl"
    log = ProgressLedger(p)
    log.start("message", "paced")
    log.close()
    with p.open("ab") as f:
        f.write(b'{"x":"\xed')
    result = reduce_progress(p, termination="timeout")
    assert result["truncated_tail"] and result["requests"]["right_censored"] == 1


def test_actual_driver_cancel_closes_stream_and_preserves_start_phase(tmp_path):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    async def exercise():
        entered = asyncio.Event()

        class Response:
            status_code = 200
            headers = {"X-Chat-Turn-Id": "synthetic-turn"}

            async def aiter_lines(self):
                yield "event: accepted"
                yield 'data: {"generationJobId":"j","attempt":1,"runId":"r"}'
                yield ""
                entered.set()
                await asyncio.Event().wait()

        class Client:
            @asynccontextmanager
            async def stream(self, *args, **kwargs):
                yield Response()

        m = Measurements(tmp_path)
        d = Driver(Client(), m, SimpleNamespace(stream_deadline=3))
        d.phase = "paced"
        task = asyncio.create_task(
            d.stream(
                User(1, "never_log_this_token", 1),
                "/stream",
                {"body": "never_log_body"},
                "message",
                "cmid",
            )
        )
        await asyncio.wait_for(entered.wait(), 1)
        d.phase = "cleanup"
        task.cancel()
        import pytest

        with pytest.raises(asyncio.CancelledError):
            await task
        m.close()
        r = reduce_progress(tmp_path / "progress.jsonl", termination="error")
        assert r["requests"]["cancelled"] == 1 and r["requests"]["right_censored"] == 0
        assert (
            r["client_http_streams"]["peak"] == 1
            and r["client_http_streams"]["live_at_last_record"] == 0
        )
        text = (tmp_path / "progress.jsonl").read_text()
        assert "never_log" not in text
        rows = [json.loads(x) for x in text.splitlines()]
        assert next(x for x in rows if x["kind"] == "request_finish")["phase"] == "paced"
        assert any(x.get("run_id") == "r" for x in rows)

    asyncio.run(exercise())


def test_actual_launcher_timeout_reaps_then_reduces(tmp_path):
    import os
    import subprocess
    import sys

    import pytest

    from scripts.capacity.runtime import run_measured_driver

    child = (
        "import json,time; p=open('progress.jsonl','w'); "
        "p.write(json.dumps(dict(seq=1,monotonic=time.monotonic(),kind='request_start',"
        "request_id=1,phase='paced',operation='message'))+'\\n'); p.flush(); time.sleep(10)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run_measured_driver(
            [sys.executable, "-c", child],
            chat=tmp_path,
            env=os.environ.copy(),
            timeout=0.3,
            result_directory=tmp_path,
        )
    result = json.loads((tmp_path / "partial-summary.json").read_text())
    assert result["overall_verdict"] == "FAIL_TIMEOUT"
    assert result["requests"]["right_censored"] == 1


def test_arrival_action_matches_driver_branch_semantics():
    from types import SimpleNamespace

    from scripts.capacity.driver import planned_action

    assert (
        planned_action(SimpleNamespace(call_id=None, call_state="opening")) == "open_then_message"
    )
    assert planned_action(SimpleNamespace(call_id=1, call_state="opening")) == "opening_retry"
    assert planned_action(SimpleNamespace(call_id=1, call_state="ending")) == "end_retry"
    assert planned_action(SimpleNamespace(call_id=1, call_state="active")) == "message"


def test_generation_workload_does_not_count_lifecycle_retry_as_message():
    from types import SimpleNamespace

    from scripts.capacity.driver import planned_action

    ready = SimpleNamespace(call_id=1, call_state="ready")
    opening = SimpleNamespace(call_id=1, call_state="opening")
    ending = SimpleNamespace(call_id=1, call_state="ending")
    assert planned_action(ready, "generation_throughput") == "message"
    assert planned_action(opening, "generation_throughput") == "unsent_opening"
    assert planned_action(ending, "generation_throughput") == "unsent_ending"
    assert planned_action(ready, "end_throughput") == "end"
    assert planned_action(ending, "end_throughput") == "end_retry"


def test_separated_workload_semantics_are_recorded(tmp_path):
    p = tmp_path / "progress.jsonl"
    log = ProgressLedger(p)
    log.emit(
        "config",
        logical_calls=100,
        actors=100,
        action_rate=5,
        scheduled_actions=2,
        workload="generation_throughput",
    )
    log.emit("arrival", phase="paced", outcome="started", action="message")
    log.emit("arrival", phase="paced", outcome="busy", action="unsent_opening")
    log.close()
    result = reduce_progress(p, termination="timeout")
    assert result["workload_semantics"] == "generation_throughput"
    assert result["schedule"]["planned_actions"]["message"] == 1
    assert result["schedule"]["planned_actions"]["unsent_opening"] == 1
    assert result["overall_verdict"] != "PASS"


def test_empty_forged_verdicts_cannot_pass(tmp_path):
    p = tmp_path / "progress.jsonl"
    log = ProgressLedger(p)
    for phase in ("workload", "cleanup", "audit", "overall"):
        log.emit("verdict", phase=phase, verdict="PASS")
    log.close()
    assert reduce_progress(p, termination="complete")["overall_verdict"] != "PASS"


def test_request_row_is_flushed_before_finish_ledger(tmp_path, monkeypatch):
    from scripts.capacity.measure import Measurements

    m = Measurements(tmp_path)
    rid = m.progress.start("message", "paced")
    original = m.progress.finish

    def finish(*args):
        assert len((tmp_path / "requests.jsonl").read_text().splitlines()) == 1
        original(*args)

    monkeypatch.setattr(m.progress, "finish", finish)
    m.request(
        operation="message",
        status=200,
        elapsed=0.1,
        ok=True,
        phase="paced",
        progress_request_id=rid,
    )
    m.close()


def test_actual_driver_error_produces_fail_partial(tmp_path):
    import os
    import sys

    from scripts.capacity.runtime import run_measured_driver

    child = (
        "import json,time; open('progress.jsonl','w').write(json.dumps(dict(seq=1,"
        "monotonic=time.monotonic(),kind='phase',phase='cleanup'))+'\\n'); raise SystemExit(7)"
    )
    result = run_measured_driver(
        [sys.executable, "-c", child],
        chat=tmp_path,
        env=os.environ.copy(),
        timeout=1,
        result_directory=tmp_path,
    )
    assert result.returncode == 7
    summary = json.loads((tmp_path / "partial-summary.json").read_text())
    assert summary["overall_verdict"] == "FAIL" and summary["last_phase"] == "cleanup"


def test_successful_child_cannot_bypass_strict_progress_gate(tmp_path):
    import os
    import sys

    import pytest

    from scripts.capacity.runtime import run_measured_driver

    cases = {
        "corrupt": "not json\n",
        "incomplete": json.dumps(dict(seq=1, monotonic=1, kind="phase", phase="cleanup")) + "\n",
        "missing": None,
    }
    for name, content in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        code = "pass" if content is None else f"open('progress.jsonl','w').write({content!r})"
        with pytest.raises(RuntimeError):
            run_measured_driver(
                [sys.executable, "-c", code],
                chat=directory,
                env=os.environ.copy(),
                timeout=1,
                result_directory=directory,
            )
    generic = tmp_path / "generic"
    generic.mkdir()
    result = run_measured_driver(
        [sys.executable, "-c", f"open('progress.jsonl','w').write({cases['incomplete']!r})"],
        chat=generic,
        env=os.environ.copy(),
        timeout=1,
        result_directory=generic,
        require_progress_verdict=False,
    )
    assert result.returncode == 0
    assert (
        json.loads((generic / "partial-summary.json").read_text())["overall_verdict"]
        == "INCOMPLETE"
    )


def test_cancelled_request_cannot_pass_or_claim_success(tmp_path):
    for ok in (False, True):
        p = tmp_path / str(ok)
        log = ProgressLedger(p)
        log.emit("config", logical_calls=1, actors=1, action_rate=1, scheduled_actions=1)
        log.emit("arrival", phase="paced", outcome="started", action="message")
        rid = log.start("message", "paced")
        log.finish(rid, "paced", "cancelled", ok)
        for phase in ("workload", "cleanup", "audit", "overall"):
            log.emit("verdict", phase=phase, verdict="PASS")
        log.close()
        r = reduce_progress(p, termination="complete")
        assert r["overall_verdict"] != "PASS"
        if ok:
            assert not r["evidence_valid"]
        else:
            assert r["requests"]["cancelled"] == 1 and r["requests"]["right_censored"] == 0


def test_successful_child_with_complete_progress_keeps_zero(tmp_path):
    import os
    import sys

    from scripts.capacity.runtime import run_measured_driver

    path = tmp_path / "seed"
    log = ProgressLedger(path)
    log.emit("config", logical_calls=1, actors=1, action_rate=1, scheduled_actions=1)
    log.emit("arrival", phase="paced", outcome="started", action="message")
    rid = log.start("message", "paced")
    log.finish(rid, "paced", "completed", True)
    for phase in ("workload", "cleanup", "audit", "overall"):
        log.emit("verdict", phase=phase, verdict="PASS")
    log.close()
    result = run_measured_driver(
        [
            sys.executable,
            "-c",
            "from pathlib import Path; "
            "Path('progress.jsonl').write_bytes(Path('seed').read_bytes())",
        ],
        chat=tmp_path,
        env=os.environ.copy(),
        timeout=1,
        result_directory=tmp_path,
    )
    assert result.returncode == 0
    assert json.loads((tmp_path / "partial-summary.json").read_text())["overall_verdict"] == "PASS"
