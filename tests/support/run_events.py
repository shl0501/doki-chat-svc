"""Run event payload builders."""

from __future__ import annotations


def payload():
    return dict(
        eventId="generation:1",
        eventKind="GENERATION_TERMINAL",
        schemaVersion=1,
        ownerId="owner",
        runId="run",
        characterUid="char",
        chapterUid="chapter",
        stateVersion=1,
        committedAt="2026-09-09T00:00:00Z",
        jobId="job",
        attempt=1,
        turnNo=1,
        terminalEventId="1",
        outcome="READY",
        canonicalResultRef=dict(
            ownerId="owner", runId="run", jobId="job", attempt=1, terminalEventId="1"
        ),
        segmentCount=2,
    )
