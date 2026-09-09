from scripts.capacity.backpressure import assess_backpressure


def test_small_output_is_not_backpressure_evidence():
    result = assess_backpressure("no-read", {"blocked_send_count": 0, "max_send_wait_ms": 1})
    assert result["status"] == "NOT_EXERCISED"
    assert result["isolation_status"] == "NOT_EXERCISED"


def test_observed_tcp_blocking_does_not_prove_canonical_isolation():
    result = assess_backpressure("trickle", {"blocked_send_count": 4, "max_send_wait_ms": 120})
    assert result["status"] == "BACKPRESSURE_OBSERVED"
    assert result["isolation_status"] == "NOT_EXERCISED"


def test_mock_blocked_send_cannot_be_reported_as_tcp_blocking():
    result = assess_backpressure("blocked-send", {"blocked_send_count": 4})
    assert result["status"] == "NOT_EXERCISED"
    assert result["transport"] == "ASGI_BOUNDARY_NOT_IMPLEMENTED"


def test_real_tcp_no_read_observes_blocking_and_cleans_up(tmp_path):
    import json
    import subprocess
    import sys

    fixture = subprocess.Popen(
        [sys.executable, "-m", "scripts.capacity.transport_fixture"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        port = json.loads(fixture.stdout.readline())["port"]
        targets = tmp_path / "targets.json"
        targets.write_text(
            json.dumps(
                {
                    "synthetic_only": True,
                    "targets": [{"process": "p0", "url": f"http://127.0.0.1:{port}/flood"}],
                }
            )
        )
        output = tmp_path / "report.json"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "scripts.capacity.backpressure",
                "--targets",
                str(targets),
                "--observers",
                "1",
                "--hop",
                "api-client",
                "--slow-percent",
                "100",
                "--mode",
                "no-read",
                "--duration",
                "0.5",
                "--manifest",
                str(output),
            ],
            check=True,
            timeout=15,
            capture_output=True,
        )
        report = json.loads(output.read_text())
        assert report["assessment"]["status"] == "BACKPRESSURE_OBSERVED"
        assert report["assessment"]["isolation_status"] == "NOT_EXERCISED"
        assert report["senders"][0]["write_buffer_high_water_bytes"] > 0
        assert report["senders"][0]["max_send_wait_ms"] >= 50
        assert "127.0.0.1" not in output.read_text()
        assert report["actual_normal_observers"] == 0
    finally:
        fixture.terminate()
        fixture.communicate(timeout=5)
