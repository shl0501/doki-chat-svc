import { Link } from "react-router-dom";
import { CHARACTERS } from "../config/catalog";
import { env } from "../config/env";

export function CharacterSelectPage() {
  return (
    <div className="page">
      <header className="page-header">
        <h1>Relationship Quest</h1>
        <p className="muted">POC · 파이프라인 검증 · mode={env.apiMode}</p>
      </header>
      <div className="character-grid">
        {CHARACTERS.map((character) => (
          <article className="card character-card" key={character.id}>
            <div className="avatar" aria-hidden>
              {character.name[0]}
            </div>
            <h2>{character.name}</h2>
            <p>{character.tagline}</p>
            <Link
              className="btn primary"
              to={`/characters/${character.id}/chapters`}
            >
              선택
            </Link>
          </article>
        ))}
      </div>
    </div>
  );
}
