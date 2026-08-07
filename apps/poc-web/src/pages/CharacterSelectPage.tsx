import { Link } from "react-router-dom";
import { CHARACTERS } from "../config/catalog";
import { env } from "../config/env";

export function CharacterSelectPage() {
  const c = CHARACTERS[0]!;
  return (
    <div className="page">
      <header className="page-header">
        <h1>Relationship Quest</h1>
        <p className="muted">POC · 파이프라인 검증 · mode={env.apiMode}</p>
      </header>
      <div className="card character-card">
        <div className="avatar" aria-hidden>
          {c.name[0]}
        </div>
        <h2>{c.name}</h2>
        <p>{c.tagline}</p>
        <Link className="btn primary" to={`/characters/${c.id}/chapters`}>
          선택
        </Link>
      </div>
    </div>
  );
}
