import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { fetchCarryoverOptions } from "../api/runs";
import { useCatalog } from "../state/CatalogContext";
import { useProgress } from "../state/ProgressContext";
import type { CarryoverOptionsResponse, ChapterId } from "../types/api";

export function ChapterSelectPage() {
  const { characterId } = useParams();
  const { characters, loading, error, reload } = useCatalog();
  const character = characters.find(
    (candidate) => candidate.characterId === characterId,
  );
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
    fetchCarryoverOptions(character.characterId, expandedChapterId)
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

  if (loading) {
    return (
      <div className="page">
        <p className="muted">챕터 목록 불러오는 중…</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="page">
        <div className="error-banner">챕터 목록을 불러오지 못했어요: {error}</div>
        <button type="button" className="btn ghost" onClick={reload}>
          다시 시도
        </button>
      </div>
    );
  }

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

  // 진행 순서 정본은 이 캐릭터의 quest 배열이다(서버가 준 순서 그대로).
  const chapterOrder = character.chapters.map((chapter) => chapter.chapterId);

  return (
    <div className="page">
      <header className="page-header row">
        <Link to="/" className="btn ghost">
          ← 캐릭터
        </Link>
        <h1>{character.name} · 챕터 선택</h1>
      </header>
      <div className="chapter-grid">
        {character.chapters.map((ch) => {
          const status = statusOf(character.characterId, ch.chapterId, chapterOrder);
          const locked = status === "LOCKED" || !ch.kernelReady;
          // 첫 챕터를 뺀 모든 챕터가 선행 PASS 기억을 이어받을 수 있다 —
          // 하드코딩된 chapterId 목록 대신 카탈로그가 준 번호에서 파생한다.
          const needsCarryover = ch.number > 1;
          const expanded = needsCarryover && expandedChapterId === ch.chapterId;

          return (
            <article
              key={ch.chapterId}
              className={`card chapter-card float ${status.toLowerCase()}`}
              onClick={() => {
                if (locked || !needsCarryover) return;
                setExpandedChapterId(ch.chapterId);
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
                          name={`carryover-${ch.chapterId}`}
                          checked={selectedRunId === undefined}
                          onChange={() => setSelectedRunId(undefined)}
                        />
                        기억 없이 시작
                      </label>
                      {carryoverData.options.map((opt) => (
                        <label key={opt.runId} className="carryover-option">
                          <input
                            type="radio"
                            name={`carryover-${ch.chapterId}`}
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
                  setActiveRun(character.characterId, ch.chapterId, null);
                  nav(
                    `/characters/${character.characterId}/chapters/${ch.chapterId}/chat`,
                    {
                      state: expanded ? { carryoverFromRunId: selectedRunId } : undefined,
                    },
                  );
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
