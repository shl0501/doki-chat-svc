import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { createRun, sendMessage } from "../api/runs";
import { ApiError } from "../api/client";
import { env } from "../config/env";
import { useCatalog } from "../state/CatalogContext";
import { useProgress } from "../state/ProgressContext";
import { isChapterId } from "../types/api";
import type {
  ChapterOutcome,
  ChatMessageDto,
  CreateRunResponse,
  EvaluationDto,
  RelationshipDto,
  SettlementDto,
  TurnState,
} from "../types/api";

export function ChatPage() {
  const { characterId, chapterId } = useParams();
  const nav = useNavigate();
  const location = useLocation();
  const { markCleared, setActiveRun } = useProgress();
  const { characters } = useCatalog();
  // 부팅은 카탈로그를 기다리지 않는다 — 라우트 파라미터만으로 run을 만들 수 있어야
  // 새로고침 직후 첫 프레임에서 대화가 시작된다. 카탈로그는 헤더 표시에만 쓴다.
  const routeChapterId = isChapterId(chapterId) ? chapterId : null;
  const character = characters.find((c) => c.characterId === characterId);
  const ch = character?.chapters.find((c) => c.chapterId === routeChapterId);
  // Passed from ChapterSelectPage's radio selection via nav state — undefined
  // means "기억 없이 시작" (no carryover), same as the ChapterSelectPage default.
  const carryoverFromRunId = (location.state as { carryoverFromRunId?: string } | null)
    ?.carryoverFromRunId;

  const [runId, setRunId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageDto[]>([]);
  const [turn, setTurn] = useState<TurnState | null>(null);
  const [relationship, setRelationship] = useState<RelationshipDto | null>(null);
  const [evaluation, setEvaluation] = useState<EvaluationDto | null>(null);
  const [settlement, setSettlement] = useState<SettlementDto | null>(null);
  const [status, setStatus] = useState("ACTIVE");
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastReq, setLastReq] = useState<unknown>(null);
  const [lastRes, setLastRes] = useState<unknown>(null);
  const [latency, setLatency] = useState<number | null>(null);
  const [debugOpen, setDebugOpen] = useState(true);
  const bottomRef = useRef<HTMLDivElement>(null);
  const bootingRef = useRef(false);
  // Retry of the same send must reuse this key — a new UUID per click is what
  // disabled the server's clientMessageId idempotency.
  const pendingClientMessageId = useRef<string | null>(null);

  const boot = useCallback(async () => {
    if (!characterId || !routeChapterId) return;
    if (bootingRef.current) return;
    bootingRef.current = true;
    pendingClientMessageId.current = null;
    setError(null);
    setRunId(null);
    setMessages([]);
    setEvaluation(null);
    setSettlement(null);
    setStatus("ACTIVE");
    try {
      const res = await createRun({
        characterId,
        chapterId: routeChapterId,
        meetingContext: "CHANCE_ENCOUNTER",
        carryoverFromRunId,
      });
      applyCreate(res);
      setActiveRun(characterId, routeChapterId, res.runId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      bootingRef.current = false;
    }
  }, [characterId, routeChapterId, setActiveRun, carryoverFromRunId]);

  // Only re-create run when route chapter changes — not when progress context updates.
  useEffect(() => {
    void boot();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional: mount / chapterId only
  }, [characterId, chapterId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  function applyCreate(res: CreateRunResponse) {
    setRunId(res.runId);
    setMessages(res.messages ?? []);
    setTurn(res.turn);
    setRelationship(res.relationship);
    setEvaluation(res.evaluation);
    setSettlement(res.settlement);
    setStatus(res.chapter.status);
    setLastRes(res);
  }

  async function onSend() {
    if (!runId || !input.trim() || sending || status !== "ACTIVE") return;
    const text = input.trim();
    setInput("");
    setSending(true);
    setError(null);
    setMessages((m) => [...m, { role: "user", text }]);
    const clientMessageId =
      pendingClientMessageId.current ?? crypto.randomUUID();
    pendingClientMessageId.current = clientMessageId;
    const body = { userMessage: text, clientMessageId };
    setLastReq(body);
    const t0 = performance.now();
    try {
      const res = await sendMessage(runId, body);
      pendingClientMessageId.current = null;
      setLatency(Math.round(performance.now() - t0));
      setLastRes(res);
      // Reconcile from the server's canonical transcript instead of appending
      // locally: `_dto` always returns the full committed `messages` array, so
      // this is the single source of truth after any turn — including a turn
      // whose dialogue committed server-side but whose response the client
      // never saw (an ASSESSMENT-stage failure on the *previous* send).
      setMessages(res.messages);
      setTurn(res.turn);
      setRelationship(res.relationship);
      setEvaluation(res.evaluation);
      setSettlement(res.settlement);
      setStatus(res.chapter.status);
      if (res.evaluation.outcome === "PASS" && characterId && routeChapterId) {
        markCleared(characterId, routeChapterId, res.unlockedChapterId);
      } else if (res.evaluation.outcome && characterId && routeChapterId) {
        setActiveRun(characterId, routeChapterId, null);
      }
    } catch (e) {
      setLatency(Math.round(performance.now() - t0));
      setMessages((m) => m.slice(0, -1));
      if (e instanceof ApiError && e.code === "GENERATION_FAILED") {
        // Resending is the retry — for any stage (DIALOGUE/ASSESSMENT/FINAL_DIALOGUE),
        // regardless of turnUnchanged — so restore the user's text instead of
        // discarding it.
        setInput(text);
        setError("생성에 실패했어요. 다시 보내주세요.");
      } else {
        setError(e instanceof ApiError ? e.message : String(e));
      }
      setLastRes(e instanceof ApiError ? e.body : { error: String(e) });
    } finally {
      setSending(false);
    }
  }

  const outcome = evaluation?.outcome as ChapterOutcome | null | undefined;
  const locked = status !== "ACTIVE" || sending;

  return (
    <div className="chat-layout">
      <header className="chat-header">
        <Link to={`/characters/${characterId}/chapters`} className="btn ghost">
          ←
        </Link>
        <div className="grow">
          <strong>{character?.name ?? characterId}</strong>
          <div className="muted small">
            {ch?.title ?? routeChapterId} · {relationship?.stage ?? "—"} · 턴{" "}
            {turn ? `${turn.remaining}/${turn.maximum}` : "—"}
          </div>
        </div>
        <button type="button" className="btn ghost" onClick={() => void boot()}>
          리셋
        </button>
      </header>

      {relationship && (
        <div className="axes-bar">
          {(["familiarity", "trust", "comfort", "attraction"] as const).map((k) => (
            <span key={k}>
              {k.slice(0, 3)} {relationship.axes[k]}
              <em>
                {relationship.deltas[k] ? ` (${relationship.deltas[k] > 0 ? "+" : ""}${relationship.deltas[k]})` : ""}
              </em>
            </span>
          ))}
        </div>
      )}

      <div className="messages">
        {messages.map((m, i) => (
          <div key={i} className={`bubble ${m.role}`}>
            {m.text}
          </div>
        ))}
        {sending && <div className="bubble character typing">…</div>}
        <div ref={bottomRef} />
      </div>

      {error && <div className="error-banner">{error}</div>}

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          void onSend();
        }}
      >
        <input
          value={input}
          disabled={locked}
          onChange={(e) => setInput(e.target.value)}
          placeholder={locked ? "입력 잠금" : "메시지… (예: 다음에 같이 뮤지컬 보러 가실래요?)"}
        />
        <button className="btn primary" type="submit" disabled={locked || !input.trim()}>
          전송
        </button>
      </form>

      {outcome && (
        <div className={`overlay outcome-${outcome.toLowerCase()}`}>
          <div className="overlay-card">
            <h2>
              {outcome === "PASS" && "챕터 클리어"}
              {outcome === "HOLD" && "유보 · 재도전"}
              {outcome === "FAIL" && "실패"}
            </h2>
            <p>{evaluation?.summary}</p>
            <p className="muted small">
              act: {settlement?.requiredCharacterAct ?? "—"} ·{" "}
              {(settlement?.reasonCodes ?? []).join(", ")}
            </p>
            <div className="row gap">
              {outcome === "PASS" && settlement?.nextChapterId && (
                <button
                  type="button"
                  className="btn primary"
                  onClick={() =>
                    nav(
                      `/characters/${characterId}/chapters/${settlement.nextChapterId}/chat`,
                      // Explicit continue-this-lineage action: this run just PASSed,
                      // so it is guaranteed carryover-eligible for its unlocked next
                      // chapter — distinct from ChapterSelectPage's default "기억
                      // 없이" (no `state`, which `runId` above would need too).
                      { state: { carryoverFromRunId: runId } },
                    )
                  }
                >
                  다음 챕터
                </button>
              )}
              <button type="button" className="btn" onClick={() => void boot()}>
                재도전
              </button>
              <button
                type="button"
                className="btn ghost"
                onClick={() => nav(`/characters/${characterId}/chapters`)}
              >
                목록
              </button>
            </div>
          </div>
        </div>
      )}

      {env.debugPanel && (
        <aside className={`debug ${debugOpen ? "open" : ""}`}>
          <button type="button" className="debug-toggle" onClick={() => setDebugOpen((v) => !v)}>
            Debug {debugOpen ? "▾" : "▸"}
          </button>
          {debugOpen && (
            <div className="debug-body">
              <div>runId: {runId}</div>
              <div>mode: {env.apiMode}</div>
              <div>latency: {latency ?? "—"} ms</div>
              <div>status: {status}</div>
              <div>outcome: {outcome ?? "null"}</div>
              <h4>request</h4>
              <pre>{JSON.stringify(lastReq, null, 2)}</pre>
              <h4>response</h4>
              <pre>{JSON.stringify(lastRes, null, 2)}</pre>
            </div>
          )}
        </aside>
      )}
    </div>
  );
}
