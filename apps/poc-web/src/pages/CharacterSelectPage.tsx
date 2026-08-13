import { Link } from "react-router-dom";
import { env } from "../config/env";
import { useCatalog } from "../state/CatalogContext";

export function CharacterSelectPage() {
  const { characters, loading, error, reload } = useCatalog();

  return (
    <div className="page">
      <header className="page-header">
        <h1>Relationship Quest</h1>
        <p className="muted">POC · 파이프라인 검증 · mode={env.apiMode}</p>
      </header>
      {loading && <p className="muted">캐릭터 목록 불러오는 중…</p>}
      {error && (
        <div className="error-banner">
          캐릭터 목록을 불러오지 못했어요: {error}
          <button type="button" className="btn ghost" onClick={reload}>
            다시 시도
          </button>
        </div>
      )}
      {!loading && !error && characters.length === 0 && (
        <p className="muted">발행된 캐릭터가 없어요. 콘텐츠 publish가 필요합니다.</p>
      )}
      <div className="character-grid">
        {characters.map((character) => (
          <article className="card character-card" key={character.characterId}>
            <div className="avatar" aria-hidden>
              {character.name[0]}
            </div>
            <h2>{character.name}</h2>
            <p>{character.tagline}</p>
            <Link
              className="btn primary"
              to={`/characters/${character.characterId}/chapters`}
            >
              선택
            </Link>
          </article>
        ))}
      </div>
    </div>
  );
}
