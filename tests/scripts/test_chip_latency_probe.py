"""칩 도착 지연 프로브의 요약 계산 시험. 데이터베이스도 서비스도 필요 없다."""

from scripts.affinity.chip_latency_probe import Sample, summarize


def test_summary_reports_percentiles_over_observed_gaps():
    samples = [
        Sample(
            run_id="r",
            turn_no=index,
            output_ready_at=0.0,
            assessment_ready_at=value / 1000,
            gap_ms=value,
        )
        for index, value in enumerate([1000, 2000, 3000, 4000, 9000], start=1)
    ]
    summary = summarize(samples, label="baseline")
    assert summary.count == 5
    assert summary.p50_ms == 3000
    assert summary.p95_ms == 9000
    assert summary.missing == 0


def test_summary_counts_turns_whose_chip_never_arrived():
    samples = [
        Sample(run_id="r", turn_no=1, output_ready_at=0.0, assessment_ready_at=None, gap_ms=None),
        Sample(run_id="r", turn_no=2, output_ready_at=0.0, assessment_ready_at=2.0, gap_ms=2000),
    ]
    summary = summarize(samples, label="baseline")
    assert summary.count == 1
    assert summary.missing == 1
