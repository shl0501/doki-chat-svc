import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { fetchCarryoverOptions } from "../api/runs";
import { CHAPTERS, CHARACTERS } from "../config/catalog";
import { useProgress } from "../state/ProgressContext";
import type { CarryoverOptionsResponse, ChapterId } from "../types/api";

// Chapters whose runtime supports memory carryover from a prior PASS run —
// keep in sync with `_REQUIRED_PREDECESSOR_CHAPTER_IDS` in
// `domain/chapter/transcript.py` (FIRST_MEETING_CAFE has no predecessor, so it's
// not in this list — the same route call for it would 400).
const CARRYOVER_CHAPTER_IDS: ChapterId[] = ["FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"];

export function ChapterSelectPage() {
  const { characterId } = useParams();
  const character = CHARACTERS.find((candidate) => candidate.id === characterId);
  const { statusOf, setActiveRun } = useProgress();
  const nav = useNavigate();

  const [expandedChapterId, setExpandedChapterId] = useState<ChapterId | null>(null);
  const [carryoverLoading, setCarryoverLoading] = useState(false);
  const [carryoverError, setCarryoverError] = useState<string | null>(null);
  const [carryoverData, setCarryoverData] = useState<CarryoverOptionsResponse | null>(null);
  // undefined = "기억 없이 시작" (default choice)
  const [selectedRunId, setSelectedRunId] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (!character || !expandedChapterId) return;
    let cancelled = false;
    setCarryoverLoading(true);
    setCarryoverError(null);
    setCarryoverData(null);
    setSelectedRunId(undefined);
    fetchCarryoverOptions(character.id, expandedChapterId)
      .then((res) => {
        if (!cancelled) setCarryoverData(res);
      })
      .catch((e) => {
        if (!cancelled) setCarryoverError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setCarryoverLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [character, expandedChapterId]);

  if (!character) {
    return (
      <div className="page">
        <div className="error-banner">지원하지 않는 캐릭터예요.</div>
        <Link to="/" className="btn ghost">
          ← 캐릭터 선택
        </Link>
      </div>
    );
  }

  return (
    <div className="page">
      <header className="page-header row">
        <Link to="/" className="btn ghost">
          ← 캐릭터
        </Link>
        <h1>{character.name} · 챕터 선택</h1>
      </header>
      <div className="chapter-grid">
        {CHAPTERS.map((ch) => {
          const status = statusOf(character.id, ch.id);
          const locked = status === "LOCKED" || !ch.kernelReady;
          const needsCarryover = CARRYOVER_CHAPTER_IDS.includes(ch.id as ChapterId);
          const expanded = needsCarryover && expandedChapterId === ch.id;

          return (
            <article
              key={ch.id}
              className={`card chapter-card float ${status.toLowerCase()}`}
              onClick={() => {
                if (locked || !needsCarryover) return;
                setExpandedChapterId(ch.id as ChapterId);
              }}
            >
              <div className="badge">{status}</div>
              {!ch.kernelReady && <div className="badge warn">RUNTIME N/A</div>}
              <h3>
                Ch.{ch.number} {ch.title}
              </h3>
              <p className="muted">목표: {ch.goal}</p>
              <p className="muted">
                턴 {ch.turnLimit} · 시작 {ch.entryStage}
              </p>

              {expanded && (
                <div className="carryover-panel" onClick={(e) => e.stopPropagation()}>
                  {carryoverLoading && <p className="muted small">기억 불러오는 중…</p>}
                  {carryoverError && <div className="error-banner">{carryoverError}</div>}
                  {carryoverData && (
                    <fieldset className="carryover-fieldset">
                      <legend className="muted small">이어갈 기억 선택</legend>
                      <label className="carryover-option">
                        <input
                          type="radio"
                          name={`carryover-${ch.id}`}
                          checked={selectedRunId === undefined}
                          onChange={() => setSelectedRunId(undefined)}
                        />
                        기억 없이 시작
                      </label>
                      {carryoverData.options.map((opt) => (
                        <label key={opt.runId} className="carryover-option">
                          <input
                            type="radio"
                            name={`carryover-${ch.id}`}
                            checked={selectedRunId === opt.runId}
                            onChange={() => setSelectedRunId(opt.runId)}
                          />
                          {opt.runId} · {opt.resultingStage} · {opt.turnCount}턴
                        </label>
                      ))}
                      {carryoverData.ineligible.map((entry) => (
                        <label key={entry.runId} className="carryover-option disabled">
                          <input type="radio" disabled />
                          {entry.runId}
                          <span className="carryover-reason">{entry.reason}</span>
                        </label>
                      ))}
                    </fieldset>
                  )}
                </div>
              )}

              <button
                className="btn primary"
                disabled={locked}
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveRun(character.id, ch.id, null);
                  nav(`/characters/${character.id}/chapters/${ch.id}/chat`, {
                    state: expanded ? { carryoverFromRunId: selectedRunId } : undefined,
                  });
                }}
              >
                {status === "CLEARED" ? "다시 하기" : "시작"}
              </button>
            </article>
          );
        })}
      </div>
    </div>
  );
}
