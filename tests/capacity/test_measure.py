from pathlib import Path

from scripts.capacity.measure import Measurements


def test_failed_and_missed_work_cannot_disappear_from_capacity_report(tmp_path: Path):
    m = Measurements(tmp_path)
    m.schedule = [{"outcome": "started"}, {"outcome": "started"}, {"outcome": "busy"}]
    m.request(operation="message", status=200, elapsed=0.1, ok=True)
    m.request(operation="message", status=503, elapsed=2, ok=False, code="CAPACITY")
    report = m.summarize(10)
    assert report["planned_turn_starts"] == 3
    assert report["started_turns"] == 2
    assert report["missed_busy_starts"] == 1
    assert report["actual_started_tps"] == 0.2
    assert report["operations"]["message"]["p95_ms"] == 2000
    assert report["operations"]["message"]["failures"] == 1
    assert report["operations"]["message"]["codes"]["CAPACITY"] == 1
    m.close()
