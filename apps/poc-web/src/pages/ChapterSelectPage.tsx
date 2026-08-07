import { Link, useNavigate, useParams } from "react-router-dom";
import { CHAPTERS } from "../config/catalog";
import { useProgress } from "../state/ProgressContext";
import type { ChapterId } from "../types/api";

export function ChapterSelectPage() {
  const { characterId } = useParams();
  const { statusOf, setActiveRun } = useProgress();
  const nav = useNavigate();

  return (
    <div className="page">
      <header className="page-header row">
        <Link to="/" className="btn ghost">
          ← 캐릭터
        </Link>
        <h1>챕터 선택</h1>
      </header>
      <div className="chapter-grid">
        {CHAPTERS.map((ch) => {
          const status = statusOf(ch.id);
          const locked = status === "LOCKED" || !ch.kernelReady;
          return (
            <article key={ch.id} className={`card chapter-card float ${status.toLowerCase()}`}>
              <div className="badge">{status}</div>
              {!ch.kernelReady && <div className="badge warn">RUNTIME N/A</div>}
              <h3>
                Ch.{ch.number} {ch.title}
              </h3>
              <p className="muted">목표: {ch.goal}</p>
              <p className="muted">
                턴 {ch.turnLimit} · 시작 {ch.entryStage}
              </p>
              <button
                className="btn primary"
                disabled={locked}
                type="button"
                onClick={() => {
                  setActiveRun(ch.id as ChapterId, null);
                  nav(`/characters/${characterId}/chapters/${ch.id}/chat`);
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
