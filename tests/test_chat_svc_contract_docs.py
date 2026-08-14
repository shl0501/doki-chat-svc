"""Lock the public chat-svc contract docs to 202 + GET /events + catalog goal."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs" / "deployment"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_platform_summary_does_not_describe_post_bound_sse() -> None:
    text = _read("platform-api-chat-contract.md")
    assert "turn_result" not in text
    assert "Accept: text/event-stream" not in text
    assert "Last-Event-ID` 기반 durable stream" not in text or "미지원" not in text
    assert "지원하지 않으므로" not in text
    assert "GET /v1/runs/{runId}/events" in text
    assert "202" in text
    assert "chapters[].goal" in text
    assert "POST /v1/runs/{runId}/messages    → 202" in text
    assert "GET  /v1/runs/{runId}/events      + Last-Event-ID" in text
    assert "GENERATING | READY | FAILED" in text
    assert ": keepalive" in text


def test_internal_api_drops_legacy_turn_result_story() -> None:
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    for text in (md, html):
        assert "enqueue mode may return the dialogue" not in text
        assert "event: error" not in text or "do not emit" in text.lower()
        assert "clientMessageId" in text
        assert "CHAPTER_NOT_ACTIVE" in text
        assert "GENERATION_IN_PROGRESS" in text
        assert "FINAL_BARRIER_TIMEOUT" in text
        assert ": keepalive" in text
        assert "CHANCE_ENCOUNTER" in text
        assert "ARRANGED_INTRODUCTION" in text
        assert "BLIND_DATE" in text
    assert "chapters[].goal" in md
    assert "chapters[].<code>goal</code>" in html
    assert "never returns dialogue" in md
    assert "/messages` never returns dialogue" in html or "never returns dialogue" in html
