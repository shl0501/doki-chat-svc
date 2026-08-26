"""Lock the public chat-svc contract docs to 202 + GET /events + catalog goal."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs" / "deployment"
REPO = Path(__file__).resolve().parents[1]

# Current product and technical contracts. Historical plans, older design specs,
# archived evaluation reports, and frozen migrations deliberately keep the old
# three-value vocabulary as a record of the contract in effect when written.
CURRENT_CONTRACTS = (
    REPO / "README.md",
    *sorted((REPO / "docs" / "product").glob("*.md")),
    *sorted((REPO / "docs" / "specs").glob("*.md")),
)


# `HOLDOUT` is a Golden dataset split name, not a chapter outcome, so the scan
# looks for the outcome token itself rather than any substring.
_HOLD_OUTCOME = re.compile(r"(?<![A-Za-z0-9_])HOLD(?!OUT)(?![A-Za-z0-9_])")


def test_current_contracts_do_not_describe_hold_outcomes() -> None:
    offenders = [
        str(path.relative_to(REPO))
        for path in CURRENT_CONTRACTS
        if _HOLD_OUTCOME.search(path.read_text(encoding="utf-8"))
        or "HOLD_" in path.read_text(encoding="utf-8")
        or "END_RUN" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_draft_streaming_contract_documents_post_sse_and_get_recovery() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    platform = _read("platform-api-chat-contract.md")
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")

    for text in (qa, platform, internal, html):
        assert "/v1/runs/{runId}/messages:stream" in text
        assert "draft_delta" in text
        assert "draft_reset" in text
        assert "output_ready" in text
        assert "Last-Event-ID" in text
    assert "fetch" in qa
    assert "EventSource" in qa
    assert "SSE id" in qa
    assert "Redis Pub/Sub" in qa
    assert "delta마다 INSERT" in qa


def test_draft_streaming_docs_keep_notify_out_of_the_client_contract() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    assert "클라이언트가 PostgreSQL에 연결" not in qa
    assert "LISTEN/NOTIFY는 서버 내부 구현" in qa


def test_platform_summary_describes_post_stream_and_legacy_get_recovery() -> None:
    text = _read("platform-api-chat-contract.md")
    assert "turn_result" not in text
    assert "지원하지 않으므로" not in text
    assert "GET /v1/runs/{runId}/events" in text
    assert "202" in text
    assert "chapters[].goal" in text
    assert "POST /v1/runs/{runId}/messages:stream → 200 SSE" in text
    assert "POST /v1/runs/{runId}/messages    → 202" in text
    assert "GET  /v1/runs/{runId}/events      + Last-Event-ID" in text
    assert "draft_delta" in text
    assert "draft_reset" in text
    assert "output_ready" in text
    assert "Accept: text/event-stream" in text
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


def test_contracts_document_the_pinned_chapter_opening() -> None:
    """Catch a Run DTO that still looks empty at session create."""
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    platform = _read("platform-api-chat-contract.md")
    opening = '{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }'
    for text in (md, html, platform):
        assert opening in text
        assert "안녕하세요, 반가워요." in text
    assert "A newly created run's `messages` starts with" in md
    assert "`turnNo: 0` is not a budgeted turn; `turn.used` is still 0." in md
    assert "Resume returns the same pinned line." in md
    assert "Catalog `GET /v1/characters` does not include the opening." in md
    assert "A newly created run's" in html
    assert "is not a budgeted turn" in html
    assert "Resume returns the same pinned line" in html
    assert "does not include the opening" in html
    assert "카탈로그 `GET /v1/characters`에는 오프닝이 없다" in platform


def test_contracts_prefer_single_character_catalog() -> None:
    md = _read("chat-svc-internal-api.md")
    platform = _read("platform-api-chat-contract.md")
    html = _read("chat-svc-internal-api.html")
    for text in (md, html, platform):
        assert (
            "GET  /v1/characters/{characterId}" in text
            or "GET /v1/characters/{characterId}" in text
        )
    assert "챕터 선택" in platform and "/v1/characters/{characterId}" in platform
    assert (
        "챕터 선택(카드 3장)은 GET /v1/characters/{characterId}의 "
        "chapters[].goal을 표시한다. GET /v1/characters 전체 목록은 "
        "챕터 선택 계약이 아니다."
    ) in platform
    assert "비권장" in platform
    assert "not the chapter-select" in md.lower()
    assert "WANG_FIRST_MEETING_NIGHT_STORE" in md
    assert (
        "DB, alembic head, ACTIVE quest pointer, reachable model apiKeyEnv. "
        "Does not resolve every chapter pack. Does not read git data/."
    ) in md


def test_contracts_describe_the_voice_channel_and_not_a_playable_audio_url() -> None:
    """Catch docs that still promise audioRef is a playable URL or omit ttsClientId."""
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    platform = _read("platform-api-chat-contract.md")
    outbound = _read("chat-svc-outbound-internal-api.md")
    for text in (md, html, platform):
        assert "ttsClientId" in text
    assert "tts:<idempotencyKey>" in md
    assert "tts:&lt;idempotencyKey&gt;" in html or "tts:<idempotencyKey>" in html
    assert "not a URL" in md or "not fetchable" in md
    assert "audioUrl" not in outbound
    assert "pass-through" in platform or "그대로 전달" in platform


# The operational story — current Alembic head and the three distinct reset
# postures — must stay identical across README, schema docs, and the runbooks.
CURRENT_OPERATIONAL_DOCS = (
    REPO / "README.md",
    REPO / "docs/deployment/chat-svc-schema.md",
    REPO / "docs/deployment/chat-svc-schema.html",
    REPO / "docs/deployment/chat-svc-docker.md",
    REPO / "docs/runbooks/chat-svc-deploy-rollback.md",
    REPO / "docs/runbooks/chat-db-backup-restore.md",
)

# The refusal is a single operator-visible sentence, not three words that happen to
# co-occur once every operational doc is concatenated. Both docs that describe running
# a reset must carry it verbatim.
PRODUCTION_REFUSAL = "production에서 리셋은 자동으로 거부된다"


def test_operational_docs_identify_current_migration_head() -> None:
    for path in CURRENT_OPERATIONAL_DOCS[:3]:
        text = path.read_text(encoding="utf-8")
        assert "0015_admin_control_plane" in text
        assert "head 0010" not in text
        assert "0010_opening_dialogue`다" not in text
    assert "`0001`…`0015`" in CURRENT_OPERATIONAL_DOCS[0].read_text(encoding="utf-8")


def test_operational_docs_separate_local_canary_and_production_reset() -> None:
    combined = "\n".join(path.read_text(encoding="utf-8") for path in CURRENT_OPERATIONAL_DOCS)
    assert "docker compose -f compose.yaml -f compose.local.yaml down -v" in combined
    assert "scripts/chat_canary_reset.py" in combined
    assert "--confirm-destructive-reset" in combined
    assert "RQC_DEPLOY_ENV=canary" in combined
    assert "production" in combined.lower()
    assert "자동" in combined and "거부" in combined


def test_reset_docs_state_production_refusal_as_one_exact_sentence() -> None:
    """Scope the refusal to the docs that actually describe running a reset."""

    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    for text in (docker, deploy):
        assert PRODUCTION_REFUSAL in text
        assert "RQC_DEPLOY_ENV" in text


def test_deploy_docs_require_postgres_gate_and_content_verify() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "scripts/gate_postgres.sh" in deploy
    assert "relationship-quest-content verify" in deploy


def test_readme_requires_one_digest_across_all_seven_deployment_roles() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "일곱 역할의" in readme
    assert "다섯 역할의" not in readme


def test_deploy_docs_refuse_production_beta_without_fresh_successful_pitr_evidence() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "production beta" in deploy
    assert "30일 이내" in deploy
    assert "[PITR 증거 템플릿](chat-svc-pitr-evidence.md)" in deploy
    assert "migration 직전" in deploy
    assert "recovery point" in deploy and "backup" in deploy
    assert "누락" in deploy and "오래됐거나" in deploy and "FAIL" in deploy
    assert "승인하지 않는다" in deploy


def test_deploy_docs_keep_both_gates_mandatory_without_a_known_failure_exception() -> None:
    """A red gate is a release blocker even when the failure is old and understood."""

    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "scripts/gate_all.sh" in deploy
    assert "알려진" in deploy and "release blocker" in deploy
    assert "예외는 없다" in deploy
    # Every other use of 예외 would be a carve-out, so the only allowed occurrences
    # are the ones inside the exact no-exception sentence.
    assert deploy.count("예외") == deploy.count("예외는 없다")


def test_deploy_docs_require_a_disposable_admin_dsn_for_the_postgres_gate() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "RQC_PG_TEST_ADMIN_URL" in deploy
    assert "일회용" in deploy
    assert "운영 DSN을 쓰지 않는다" in deploy


def test_canary_reset_docs_require_all_seven_inputs_and_role_separation() -> None:
    """Reset wiring includes a dedicated Admin application credential and migration owner."""

    for name in ("docs/runbooks/chat-svc-deploy-rollback.md", "docs/deployment/chat-svc-docker.md"):
        deploy = (REPO / name).read_text(encoding="utf-8")
        for variable in (
            "RQC_DEPLOY_ENV",
            "RQC_CANARY_ADMIN_DATABASE_URL",
            "RQC_DATABASE_URL",
            "RQC_MIGRATION_DATABASE_URL",
            "RQC_CONTENT_DATABASE_URL",
            "RQC_ADMIN_DATABASE_URL",
            "RQC_CANARY_DATABASE_OWNER",
        ):
            assert variable in deploy, f"{name} is missing {variable}"
        assert "네 변수" not in deploy, f"{name} still says four variables"
        assert "여섯 변수" not in deploy, f"{name} still says six variables"
        assert "일곱 변수" in deploy
        # The migration role must equal the recreated owner, or post-drop DDL fails.
        assert "RQC_MIGRATION_DATABASE_URL의 username" in deploy
        assert "Admin application username" in deploy
        assert "전용 role" in deploy


def test_no_operational_doc_still_claims_four_canary_inputs() -> None:
    """Residual scan: every operational doc must have moved off the four-variable story."""

    offenders = [
        str(path.relative_to(REPO))
        for path in CURRENT_OPERATIONAL_DOCS
        if "네 변수" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_canary_reset_docs_describe_the_privilege_bootstrap_stage() -> None:
    """Operators must know grants happen between migrate and publish."""

    for name in ("docs/runbooks/chat-svc-deploy-rollback.md", "docs/deployment/chat-svc-docker.md"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert "권한 부트스트랩" in text, f"{name} does not describe the privilege stage"
        assert "GRANT" in text


def test_admin_docs_describe_fail_closed_grant_mount_token_and_capacity_contracts() -> None:
    admin = (REPO / "docs/deployment/chat-svc-admin-content-api.md").read_text(encoding="utf-8")
    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    combined = "\n".join((admin, docker, deploy))

    for text in (admin, docker, deploy):
        assert "chat-admin-grant" in text
        assert "relationship-quest-admin-grant" in text
        assert "RQC_INTERNAL_AUTH_TOKEN" in text
        assert "RQC_CONTENT_ARTIFACT_HOST_PATH" in text
    assert "create_host_path: false" in admin
    assert "256 + 192 + 128 + 192 = 768 MiB" in combined
    assert "QueuePool" in combined
    assert "pool_size=1" in combined
    assert "max_overflow=0" in combined
    assert "프로세스당 promotion session은 최대 1개" in combined
    assert "migration → grant → Admin" in combined


def test_docker_docs_scope_rollback_compatibility_to_the_binary_outcome_release() -> None:
    """0011's additive 'old image + new DB is safe' story is false at 0013."""

    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    assert "nullable additive라 구 질의가 그대로 돈다" not in docker
    assert "image rollback은 되지만 schema rollback은 필요 없다" not in docker
    assert "0013_binary_chapter_outcome" in docker
    assert "0012" in docker
    assert "downgrade" in docker


def test_canary_reset_docs_pin_the_host_checkout_to_the_deploy_image() -> None:
    """The reset runs alembic/publish from the host tree, so it must match the image."""

    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "체크아웃" in deploy
    assert "digest" in deploy
    assert "data/" in deploy


def test_canary_evidence_does_not_claim_an_unmeasured_media_reference_count() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    evidence = (REPO / "outputs/track-a-limited-beta-readiness-20260824.md").read_text(
        encoding="utf-8"
    )

    for text in (deploy, evidence):
        assert "TTS/media 0" not in text
    assert "RQC_TTS_BASE_URL" in deploy
    assert "RQC_VOD_BASE_URL" in deploy
    assert "external TTS/VOD" in deploy
    assert "media-reference" in deploy


def test_provider_alert_docs_use_top_level_operation_denominator() -> None:
    paths = (
        REPO / "docs/superpowers/specs/2026-08-24-limited-beta-readiness-track-a-design.md",
        REPO / "docs/runbooks/chat-svc-alerts.md",
        REPO / "docs/runbooks/chat-svc-deploy-rollback.md",
    )

    for path in paths:
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "provider operation" in text, path
        assert "provider.completed + provider.failed" in text, path
        assert "raw transport" in text, path
        assert "bounded repair" in text, path
        assert "10%" in text, path
        assert "five minutes" in text or "5분" in text, path
        assert "ten operations" in text or "operation 10건" in text, path
