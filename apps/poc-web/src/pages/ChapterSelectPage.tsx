import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { fetchCharacter, type CatalogCharacter } from "../api/catalog";
import { fetchCarryoverOptions } from "../api/runs";
import { env } from "../config/env";
import { useProgress } from "../state/ProgressContext";
import {
  chapterActionLabel,
  chapterProgress,
  isFreeChatUnlocked,
  visibleChapterStatus,
} from "../state/progress";
import type {
  CarryoverOptionsResponse,
  ChapterId,
  ChapterOutcome,
  ChapterUiStatus,
} from "../types/api";

function statusLabel(status: ChapterUiStatus, outcome: ChapterOutcome | null): string {
  if (status === "PASSED") return "PASS";
  if (status === "FAILED") return outcome === "HOLD" ? "HOLD" : "FAIL";
  return status;
}

export function ChapterSelectPage() {
  const { characterId } = useParams();
  const [character, setCharacter] = useState<CatalogCharacter | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [catalogNonce, setCatalogNonce] = useState(0);
  const reload = () => setCatalogNonce((n) => n + 1);

  useEffect(() => {
    if (!characterId) {
      setCharacter(null);
      setCatalogLoading(false);
      setCatalogError(null);
      return;
    }
    let cancelled = false;
    setCatalogLoading(true);
    setCatalogError(null);
    fetchCharacter(characterId)
      .then((row) => {
        if (!cancelled) setCharacter(row);
      })
      .catch((error) => {
        if (!cancelled) {
          setCharacter(null);
          setCatalogError(error instanceof Error ? error.message : String(error));
        }
      })
      .finally(() => {
        if (!cancelled) setCatalogLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [characterId, catalogNonce]);

  const { journeyFor, loadJourney } = useProgress();
  const journeyResource = characterId ? journeyFor(characterId) : null;
  const journey = journeyResource?.data ?? null;
  const nav = useNavigate();

  const [expandedChapterId, setExpandedChapterId] = useState<ChapterId | null>(null);
  const [carryoverLoading, setCarryoverLoading] = useState(false);
  const [carryoverError, setCarryoverError] = useState<string | null>(null);
  const [carryoverData, setCarryoverData] =
    useState<CarryoverOptionsResponse | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (characterId) void loadJourney(characterId);
  }, [characterId, loadJourney]);

  useEffect(() => {
    if (!character || !expandedChapterId) return;
    let cancelled = false;
    setCarryoverLoading(true);
    setCarryoverError(null);
    setCarryoverData(null);
    setSelectedRunId(undefined);
    fetchCarryoverOptions(character.characterId, expandedChapterId)
      .then((response) => {
        if (!cancelled) setCarryoverData(response);
      })
      .catch((error) => {
        if (!cancelled) {
          setCarryoverError(error instanceof Error ? error.message : String(error));
        }
      })
      .finally(() => {
        if (!cancelled) setCarryoverLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [character, expandedChapterId]);

  if (
    catalogLoading ||
    (characterId && !journey && !journeyResource?.error) ||
    (journeyResource?.loading && !journey)
  ) {
    return (
      <div className="page">
        <p className="muted">챕터 목록과 진행 상황을 불러오는 중…</p>
      </div>
    );
  }

  const error = catalogError ?? journeyResource?.error;
  if (error) {
    return (
      <div className="page">
        <div className="error-banner">챕터 목록을 불러오지 못했어요: {error}</div>
        <button
          type="button"
          className="btn ghost"
          onClick={() => {
            reload();
            if (characterId) void loadJourney(characterId);
          }}
        >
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

  return (
    <div className="page">
      <header className="page-header row">
        <Link to="/" className="btn ghost">
          ← 캐릭터
        </Link>
        <h1>{character.name} · 챕터 선택</h1>
      </header>

      {isFreeChatUnlocked(journey) && (
        <section className="free-chat-unlocked" aria-live="polite">
          <strong>자유 채팅 잠금 해제</strong>
          <span>모든 챕터를 통과했어요. 자유 채팅 기능을 사용할 수 있습니다.</span>
        </section>
      )}

      <div className="chapter-grid">
        {character.chapters.map((chapter) => {
          const progress = chapterProgress(journey, chapter.chapterId);
          const status = visibleChapterStatus(
            journey,
            chapter.chapterId,
            env.devUnlockAll,
          );
          const locked = status === "LOCKED" || !chapter.kernelReady;
          const passed = status === "PASSED";
          const canChooseCarryover =
            chapter.number > 1 && (status === "AVAILABLE" || status === "FAILED");
          const expanded =
            canChooseCarryover && expandedChapterId === chapter.chapterId;

          return (
            <article
              key={chapter.chapterId}
              className={`card chapter-card float ${status.toLowerCase()}`}
              onClick={() => {
                if (!locked && canChooseCarryover) {
                  setExpandedChapterId(chapter.chapterId);
                }
              }}
            >
              <div className="badge">
                {statusLabel(status, progress?.latestOutcome ?? null)}
              </div>
              {!chapter.kernelReady && <div className="badge warn">RUNTIME N/A</div>}
              <h3>
                Ch.{chapter.number} {chapter.title}
              </h3>
              <p className="muted">목표: {chapter.goal}</p>
              <p className="muted">
                턴 {chapter.turnLimit} · 시작 {chapter.entryStage}
              </p>

              {expanded && (
                <div className="carryover-panel" onClick={(event) => event.stopPropagation()}>
                  {carryoverLoading && <p className="muted small">기억 불러오는 중…</p>}
                  {carryoverError && <div className="error-banner">{carryoverError}</div>}
                  {carryoverData && (
                    <fieldset className="carryover-fieldset">
                      <legend className="muted small">이어갈 기억 선택</legend>
                      <label className="carryover-option">
                        <input
                          type="radio"
                          name={`carryover-${chapter.chapterId}`}
                          checked={selectedRunId === undefined}
                          onChange={() => setSelectedRunId(undefined)}
                        />
                        기억 없이 시작
                      </label>
                      {carryoverData.options.map((option) => (
                        <label key={option.runId} className="carryover-option">
                          <input
                            type="radio"
                            name={`carryover-${chapter.chapterId}`}
                            checked={selectedRunId === option.runId}
                            onChange={() => setSelectedRunId(option.runId)}
                          />
                          {option.runId} · {option.resultingStage} · {option.turnCount}턴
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
                disabled={locked || passed}
                type="button"
                onClick={(event) => {
                  event.stopPropagation();
                  nav(
                    `/characters/${character.characterId}/chapters/${chapter.chapterId}/chat`,
                    {
                      state: expanded
                        ? { carryoverFromRunId: selectedRunId }
                        : undefined,
                    },
                  );
                }}
              >
                {chapterActionLabel(status)}
              </button>
            </article>
          );
        })}
      </div>
    </div>
  );
}
