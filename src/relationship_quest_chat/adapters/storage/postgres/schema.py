"""Relationship-chat runtime schema (SQLAlchemy Core).

정본: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md` §5.
의도적 편차는 `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`의 "의도적 편차" 절이
정본이며 아래 각 컬럼에 D0~D6으로 표기했다.

- D0: opaque run/playthrough id는 `text`이고 캐릭터·챕터 정체성은 canonical `uuid`다.
- D1: `relationship_events.kind`에 `'TURN'` envelope 추가(seq=0 턴 레벨 행).
- D2: `topic_events.payload jsonb NOT NULL`.
- D3: `settlements.payload jsonb NOT NULL`.
- D4: `chapter_run_aggregate.recent_turn_reasons jsonb NOT NULL DEFAULT '[]'`.
- D5: `dialogue_turns.beat_id` / `beat_candidate_id`.
- D6: `objective_events.payload`에 record 재구성용 필드 저장.

`runtime` owns playthroughs, chapter runs, transcript and ledgers. Versioned authored
assets live in the separate `content` PostgreSQL schema.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

RUNTIME_SCHEMA = "runtime"
metadata = sa.MetaData(schema=RUNTIME_SCHEMA)


def _created_at(name: str = "created_at") -> sa.Column:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _empty_json_array() -> sa.TextClause:
    return sa.text("'[]'::jsonb")


chapter_runs = sa.Table(
    "chapter_runs",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),  # D0
    # 소유자는 run 이 직접 들고 있다(0004). 예전에는 playthrough 조인으로만 알았고, 그래서
    # in-memory 어댑터와 구조가 갈라져 있었다.
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("content_release_id", sa.Text, nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    # 챕터 1 전용(소개팅/우연). 그 외 NULL
    sa.Column("meeting_context", sa.Text),
    # FREE_CHAT 배경 키. 그 외 NULL
    sa.Column("background", sa.Text),
    # 음성 채널의 voice-service Voice UUID. 정본은 플랫폼 api의 캐릭터→Voice
    # 매핑이고 run 생성 때 받아 pin한다. NULL이면 자막 폴백(구 행 호환).
    # 0008 이전 이름은 voice_set 이었다(값 동일)
    sa.Column("voice_id", sa.Text),
    sa.Column("user_display_name", sa.Text),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'ACTIVE'")),
    sa.Column("current_turn_no", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("assessed_through_turn", sa.Integer, nullable=False, server_default=sa.text("0")),
    # 챕터 시작 인사. 턴이 아니라 run pin. 구 행은 NULL
    sa.Column("opening_dialogue", sa.Text),
    # 낙관 잠금: 모든 상태 전이 UPDATE는 WHERE state_version = :expected
    sa.Column("state_version", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("control_version", sa.BigInteger, nullable=True),
    sa.Column(
        "carryover_from_run_id",
        sa.Text,
        sa.ForeignKey("runtime.chapter_runs.id"),
    ),
    sa.Column(
        "started_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.Column("completed_at", sa.TIMESTAMP(timezone=True)),
    sa.CheckConstraint(
        "status IN ('ACTIVE','RESOLVING','COMPLETED','ABANDONED')",
        name="ck_chapter_runs_status",
    ),
    sa.UniqueConstraint("id", "content_release_id", name="uq_chapter_runs_id_release"),
    sa.Index("idx_chapter_runs_owner", "user_id", "character_uid", sa.text("started_at DESC")),
    # 열린 run 은 사용자×캐릭터당 하나(0004). 옛 범위는 playthrough 당 하나였는데, 그러면
    # 완주한 playthrough 의 통화와 새 playthrough 의 게이트 run 이 동시에 열릴 수 있었다.
    sa.Index(
        "uq_chapter_runs_open",
        "user_id",
        "character_uid",
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
    ),
)

session_run_aliases = sa.Table(
    "session_run_aliases",
    metadata,
    sa.Column("requested_run_id", sa.Text, primary_key=True),
    sa.Column(
        "run_id",
        sa.Text,
        sa.ForeignKey("runtime.chapter_runs.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    _created_at(),
    sa.Index("idx_session_run_aliases_run", "run_id"),
)

run_content_snapshots = sa.Table(
    "run_content_snapshots",
    metadata,
    sa.Column("run_id", sa.Text, nullable=False),
    sa.Column("release_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("character_version_id", sa.BigInteger, nullable=False),
    sa.Column("chapter_version_id", sa.BigInteger, nullable=False),
    sa.Column("generation_profile_version_id", sa.BigInteger, nullable=False),
    sa.PrimaryKeyConstraint("run_id", name="pk_runtime_run_content_snapshots"),
    sa.ForeignKeyConstraint(
        ["run_id", "release_id"],
        ["runtime.chapter_runs.id", "runtime.chapter_runs.content_release_id"],
        name="fk_run_content_snapshots_run_release",
        ondelete="CASCADE",
    ),
    sa.ForeignKeyConstraint(
        ["release_id", "character_uid", "character_version_id"],
        [
            "content.release_characters.release_id",
            "content.release_characters.character_uid",
            "content.release_characters.character_version_id",
        ],
        name="fk_run_content_snapshots_character_membership",
        ondelete="RESTRICT",
        use_alter=True,
    ),
    sa.ForeignKeyConstraint(
        [
            "release_id",
            "character_uid",
            "chapter_uid",
            "chapter_version_id",
            "generation_profile_version_id",
        ],
        [
            "content.release_chapters.release_id",
            "content.release_chapters.character_uid",
            "content.release_chapters.chapter_uid",
            "content.release_chapters.chapter_version_id",
            "content.release_chapters.generation_profile_version_id",
        ],
        name="fk_run_content_snapshots_chapter_membership",
        ondelete="RESTRICT",
        use_alter=True,
    ),
)

dialogue_turns = sa.Table(
    "dialogue_turns",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    # 1부터, 사용자 턴 단위
    sa.Column("turn_no", sa.Integer, primary_key=True),
    sa.Column("route", sa.Text, nullable=False),
    sa.Column("user_message", sa.Text, nullable=False),
    sa.Column("character_dialogue", sa.Text, nullable=False),
    # character-dialogue-v2 발급 전까지 항상 NULL
    sa.Column("emotion", sa.Text),
    # WITH_SELECTION/DEFAULT_PICK (beat 챕터만)
    sa.Column("beat_variant", sa.Text),
    sa.Column("beat_id", sa.Text),  # D5
    sa.Column("beat_candidate_id", sa.Text),  # D5
    sa.Column("client_message_id", sa.Text),
    _created_at(),
    sa.CheckConstraint("route IN ('NORMAL','FINAL')", name="ck_dialogue_turns_route"),
    # 멱등 재시도의 조회 경로(§4.1)
    sa.Index(
        "uq_dialogue_turns_client_msg",
        "run_id",
        "client_message_id",
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    ),
)

turn_assessments = sa.Table(
    "turn_assessments",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    # 예: first-meeting-turn-assessor-v2
    sa.Column("assessor_version", sa.Text, primary_key=True),
    # turn-assessment-v1 산출 원본 그대로
    sa.Column("payload", JSONB, nullable=False),
    _created_at("received_at"),
)

relationship_events = sa.Table(
    "relationship_events",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    # 턴 내 적용 순서. D1: seq=0은 턴 envelope('TURN')
    sa.Column("seq", sa.Integer, primary_key=True),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("axis", sa.Text),
    # 엔진이 실제 적용한 값(assessor 요청값 아님). IMPACT만
    sa.Column("delta", sa.SmallInteger),
    sa.Column("reason", sa.Text),
    # 사용자 발화의 정확한 부분문자열(현행 계약)
    sa.Column("evidence", sa.Text),
    # 공통 컬럼 밖 나머지
    sa.Column("payload", JSONB),
    sa.CheckConstraint(
        "kind IN ('IMPACT','FLAG','BLOCKER','TURN')",  # D1
        name="ck_relationship_events_kind",
    ),
    sa.CheckConstraint(
        "axis IN ('FAMILIARITY','TRUST','COMFORT','ATTRACTION')",
        name="ck_relationship_events_axis",
    ),
)

topic_events = sa.Table(
    "topic_events",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    sa.Column("seq", sa.Integer, primary_key=True),
    # 예: CHARACTER_PREFERENCE_DISCLOSED:MUSICAL
    sa.Column("event_type", sa.Text, nullable=False),
    # 캐릭터 대사의 정확한 부분문자열(현행 계약)
    sa.Column("evidence", sa.Text, nullable=False),
    # D2: actor·activity·kind·candidate_id·source_message_digest·rule_set_version
    sa.Column("payload", JSONB, nullable=False),
)

objective_events = sa.Table(
    "objective_events",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("seq", sa.Integer, primary_key=True),
    # D6: f"{actor}/{act}:{activity}" (예: USER/PROPOSE:MUSICAL)
    sa.Column("event_type", sa.Text, nullable=False),
    # D6: turn_no·rule_set_version·actor·act·activity·evidence·source_message_digest
    sa.Column("payload", JSONB),
    _created_at(),
)

chapter_run_aggregate = sa.Table(
    "chapter_run_aggregate",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("familiarity", sa.SmallInteger, nullable=False),
    sa.Column("trust", sa.SmallInteger, nullable=False),
    sa.Column("comfort", sa.SmallInteger, nullable=False),
    sa.Column("attraction", sa.SmallInteger, nullable=False),
    # 관측용: 엔진이 evidence를 반영한 턴 수. 정산 readiness 입력이 아니다 —
    # judge는 ledger에서 positive 레코드 수를 다시 센다(둘은 FAIL run에서 갈라진다).
    sa.Column("meaningful_count", sa.Integer, nullable=False, server_default=sa.text("0")),
    # reason 문자열 배열
    sa.Column(
        "distinct_positive_reasons",
        JSONB,
        nullable=False,
        server_default=_empty_json_array(),
    ),
    sa.Column("flags", JSONB, nullable=False, server_default=_empty_json_array()),
    # terminal 여부 포함
    sa.Column("blockers", JSONB, nullable=False, server_default=_empty_json_array()),
    # D4: novelty decay 입력(최근 5턴 reason 창) — 파생이 아니라 저장
    sa.Column(
        "recent_turn_reasons",
        JSONB,
        nullable=False,
        server_default=_empty_json_array(),
    ),
    # projector 낙관 잠금: UPDATE ... WHERE assessed_through_turn = :expected
    sa.Column("assessed_through_turn", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
)

final_proposals = sa.Table(
    "final_proposals",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("proposal_turn_no", sa.Integer, nullable=False),
    sa.Column("user_message", sa.Text, nullable=False),
    # 라우터가 잡은 근거 표현
    sa.Column("router_evidence", sa.Text),
    _created_at(),
)

# 턴 예산을 소진한 무제안 FAIL은 settlements만 있고 final_proposals가 없는 상태로
# 표현된다(예산은 코드 소유 `CHAPTER_TURN_LIMIT`이며 여기 고정된 수가 아니다).
# 정산 전용 finalize로 완료된 PASS도 같은 모양이다 — settlements 싱글턴은 있고
# final_proposals 행도 FINAL 대사 행도 없으며, run 상태만 COMPLETED다. 종단 쌍을
# 위한 새 컬럼은 필요 없다: 그런 run의 아카이브는 평범한 dialogue 행들로만 투영된다
# (`build_successful_chapter_archive`).
settlements = sa.Table(
    "settlements",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("outcome", sa.Text, nullable=False),
    # ACCEPT_WITH_CONDITION/DEFER/DECLINE/NO_ACT 등
    sa.Column("character_act", sa.Text, nullable=False),
    # 예: FAIL_NO_USER_PROPOSAL. PASS 정산에서는 NULL
    sa.Column("failure_reason", sa.Text),
    # 정산 시점 4축
    sa.Column("axes_snapshot", JSONB, nullable=False),
    # 결정 근거 digest(관측·재현용)
    sa.Column("decision_digest", sa.Text, nullable=False),
    # 예: first-meeting-settlement-rules-v2
    sa.Column("rules_version", sa.Text, nullable=False),
    # 예: first-meeting-success-metrics-v5
    sa.Column("metrics_version", sa.Text, nullable=False),
    # D3: FinalSettlementDecision 전체 직렬형
    sa.Column("payload", JSONB, nullable=False),
    _created_at("settled_at"),
    sa.CheckConstraint("outcome IN ('PASS','FAIL')", name="ck_settlements_outcome"),
)

assessment_jobs = sa.Table(
    "assessment_jobs",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'PENDING'")),
    sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("claim_version", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
    sa.Column("retry_started_at", sa.TIMESTAMP(timezone=True)),
    sa.Column("last_failure_kind", sa.Text),
    sa.Column("input_fingerprint", sa.Text),
    sa.Column("last_failure_retryable", sa.Boolean),
    # RUNNING claim의 임대 만료(워커 사망 회수 기준)
    sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
    _created_at(),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.CheckConstraint(
        "status IN ('PENDING','RUNNING','DONE','FAILED')",
        name="ck_assessment_jobs_status",
    ),
    # 워커 폴링·스윕 경로(§6): PENDING 집기 + lease 만료 RUNNING 회수
    sa.Index(
        "idx_assessment_jobs_sweep",
        "status",
        "next_retry_at",
        postgresql_where=sa.text("status <> 'DONE'"),
    ),
)

assessment_recovery_audit = sa.Table(
    "assessment_recovery_audit",
    metadata,
    sa.Column("recovery_id", sa.Text, primary_key=True),
    sa.Column("run_id", sa.Text, nullable=False),
    sa.Column("turn_no", sa.Integer, nullable=False),
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("actor", sa.Text, nullable=False),
    sa.Column("reason", sa.Text, nullable=False),
    sa.Column("expected_claim_version", sa.Integer, nullable=False),
    sa.Column("prior_attempts", sa.Integer, nullable=False),
    sa.Column("prior_failure_kind", sa.Text),
    sa.Column("action", sa.Text, nullable=False),
    sa.Column("input_fingerprint", sa.Text, nullable=False),
    sa.Column(
        "created_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("clock_timestamp()"),
    ),
    sa.ForeignKeyConstraint(
        ["run_id", "turn_no"], ["runtime.assessment_jobs.run_id", "runtime.assessment_jobs.turn_no"]
    ),
    sa.CheckConstraint(
        "action IN ('REQUEUE_INFERENCE','PROJECT_SAVED_RESULT')",
        name="ck_assessment_recovery_action",
    ),
    sa.CheckConstraint(
        "input_fingerprint ~ '^[0-9a-f]{64}$'", name="ck_assessment_recovery_fingerprint"
    ),
    sa.CheckConstraint(
        "length(btrim(actor)) > 0 AND length(btrim(reason)) > 0",
        name="ck_assessment_recovery_attribution",
    ),
    sa.CheckConstraint(
        "expected_claim_version > 0 AND prior_attempts >= 0", name="ck_assessment_recovery_attempt"
    ),
    sa.Index("idx_assessment_recovery_run", "run_id", "turn_no", "created_at"),
)

assessment_results = sa.Table(
    "assessment_results",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    sa.Column("assessor_version", sa.Text, primary_key=True),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("relationship_rule_set_version", sa.Text, nullable=False),
    sa.Column("input_fingerprint", sa.Text, nullable=False),
    sa.Column("release_id", sa.Text, nullable=False),
    sa.Column("character_version_id", sa.BigInteger, nullable=False),
    sa.Column("chapter_version_id", sa.BigInteger, nullable=False),
    sa.Column("generation_profile_version_id", sa.BigInteger, nullable=False),
    sa.Column("accepted_claim_version", sa.Integer, nullable=False),
    _created_at("accepted_at"),
    sa.CheckConstraint("turn_no > 0", name="ck_assessment_results_turn_no"),
    sa.CheckConstraint(
        "input_fingerprint ~ '^[0-9a-f]{64}$'",
        name="ck_assessment_results_fingerprint",
    ),
    sa.CheckConstraint(
        "accepted_claim_version > 0",
        name="ck_assessment_results_claim_version",
    ),
)

assessment_projection_jobs = sa.Table(
    "assessment_projection_jobs",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
    sa.Column("requested_version", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.Column("processed_version", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.Column(
        "next_retry_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    _created_at(),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.CheckConstraint(
        "processed_version >= 0 AND requested_version >= processed_version",
        name="ck_assessment_projection_versions",
    ),
    sa.Index(
        "idx_assessment_projection_jobs_due",
        "next_retry_at",
        "updated_at",
        postgresql_where=sa.text("requested_version > processed_version"),
    ),
)

generation_jobs = sa.Table(
    "generation_jobs",
    metadata,
    sa.Column("job_id", sa.Text, primary_key=True),
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
    sa.Column("turn_no", sa.Integer, nullable=False),
    sa.Column("client_message_id", sa.Text, nullable=False),
    sa.Column("user_text", sa.Text, nullable=False),
    sa.Column("context_ref", sa.Text),
    sa.Column("preset_id", sa.Text),
    sa.Column("tts_client_id", sa.Text),
    sa.Column("committed_turn_no", sa.Integer),
    sa.Column("committed_segments", JSONB),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'PENDING'")),
    sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("execution_mode", sa.Text, nullable=False, server_default=sa.text("'worker'")),
    sa.Column("last_error_code", sa.Text),
    sa.Column("last_error_retryable", sa.Boolean),
    sa.Column(
        "available_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
    _created_at(),
    sa.Column(
        "updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.CheckConstraint(
        "status IN ('PENDING','GENERATING_TEXT','TEXT_COMMITTED',"
        "'PREPARING_TURN_OUTPUT','READY','FAILED')",
        name="ck_generation_jobs_status",
    ),
    sa.CheckConstraint(
        "execution_mode IN ('worker','inline')", name="ck_generation_jobs_execution_mode"
    ),
    sa.UniqueConstraint("run_id", "client_message_id", name="uq_generation_jobs_client_message"),
    sa.Index(
        "uq_generation_jobs_active_run",
        "run_id",
        unique=True,
        postgresql_where=sa.text(
            "status IN ('PENDING','GENERATING_TEXT','TEXT_COMMITTED','PREPARING_TURN_OUTPUT')"
        ),
    ),
    sa.Index(
        "uq_generation_jobs_opening_run",
        "run_id",
        unique=True,
        postgresql_where=sa.text("turn_no = 0"),
    ),
    sa.Index(
        "idx_generation_jobs_claim",
        "status",
        "available_at",
        "created_at",
        "job_id",
        postgresql_where=sa.text("execution_mode = 'worker'"),
    ),
    sa.Index(
        "idx_inline_generation_expired_lease",
        "lease_expires_at",
        "job_id",
        postgresql_where=sa.text(
            "execution_mode='inline' AND status IN "
            "('GENERATING_TEXT','TEXT_COMMITTED','PREPARING_TURN_OUTPUT') "
            "AND lease_expires_at IS NOT NULL"
        ),
    ),
)

presentation_jobs = sa.Table(
    "presentation_jobs",
    metadata,
    sa.Column(
        "job_id",
        sa.Text,
        sa.ForeignKey("runtime.generation_jobs.job_id"),
        primary_key=True,
    ),
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
    sa.Column("turn_no", sa.Integer, nullable=False),
    sa.Column("generation_attempt", sa.Integer, nullable=False),
    sa.Column("tts_client_id", sa.Text),
    sa.Column("preset_id", sa.Text),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'PENDING'")),
    sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("claim_version", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
    sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
    sa.Column("last_error_code", sa.Text),
    _created_at(),
    sa.Column(
        "updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.CheckConstraint(
        "status IN ('PENDING','RUNNING','DONE','FAILED')",
        name="ck_presentation_jobs_status",
    ),
    sa.Index(
        "idx_presentation_jobs_sweep",
        "status",
        "next_retry_at",
        "created_at",
        postgresql_where=sa.text("status <> 'DONE'"),
    ),
)

turn_outputs = sa.Table(
    "turn_outputs",
    metadata,
    sa.Column("turn_output_id", sa.Text, primary_key=True),
    sa.Column(
        "job_id",
        sa.Text,
        sa.ForeignKey("runtime.generation_jobs.job_id"),
        nullable=False,
        unique=True,
    ),
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
    sa.Column("turn_no", sa.Integer, nullable=False),
    sa.Column("segments", JSONB, nullable=False),
    sa.Column("audio_refs", JSONB, nullable=False),
    sa.Column("preset_ref", sa.Text),
    sa.Column("video_ref", sa.Text),
    _created_at(),
    sa.UniqueConstraint("run_id", "turn_no", name="uq_turn_outputs_run_turn"),
)

generation_events = sa.Table(
    "generation_events",
    metadata,
    sa.Column("event_id", sa.BigInteger, sa.Identity(), primary_key=True),
    sa.Column("job_id", sa.Text, sa.ForeignKey("runtime.generation_jobs.job_id"), nullable=False),
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
    sa.Column("turn_no", sa.Integer, nullable=False),
    sa.Column("event_type", sa.Text, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    _created_at(),
    sa.Index("idx_generation_events_replay", "run_id", "event_id"),
    sa.Index(
        "idx_generation_events_terminal_attempt", "job_id",
        sa.text("(payload ->> 'attempt')"),
        postgresql_where=sa.text("event_type IN ('output_ready','failed')"),
    ),
    sa.Index(
        "idx_generation_events_accepted_attempt",
        "job_id",
        sa.text("(payload ->> 'attempt')"),
        postgresql_where=sa.text("event_type = 'accepted'"),
    ),
    sa.Index(
        "idx_generation_events_terminal",
        "job_id",
        sa.text("event_id DESC"),
        postgresql_where=sa.text("event_type IN ('output_ready', 'failed')"),
    ),
)

# Retired terminal-delivery outbox retained for historical migration compatibility.
# Runtime generation commits no longer insert rows here.
terminal_delivery_jobs = sa.Table(
    "terminal_delivery_jobs",
    metadata,
    sa.Column(
        "event_id",
        sa.BigInteger,
        sa.ForeignKey("runtime.generation_events.event_id"),
        primary_key=True,
    ),
    sa.Column("job_id", sa.Text, sa.ForeignKey("runtime.generation_jobs.job_id"), nullable=False),
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
    sa.Column("turn_no", sa.Integer, nullable=False),
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("client_message_id", sa.Text, nullable=False),
    sa.Column("event_type", sa.Text, nullable=False),
    sa.Column("generation_attempt", sa.Integer, nullable=False),
    sa.Column("execution_mode", sa.Text, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'PENDING'")),
    sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("claim_version", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
    sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
    sa.Column("last_error_code", sa.Text),
    sa.Column("last_http_status", sa.Integer),
    _created_at(),
    sa.Column(
        "updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.CheckConstraint(
        "status IN ('PENDING','RUNNING','DONE','FAILED','DEAD')",
        name="ck_terminal_delivery_jobs_status",
    ),
    sa.CheckConstraint(
        "event_type IN ('output_ready','failed')",
        name="ck_terminal_delivery_jobs_event_type",
    ),
    sa.CheckConstraint(
        "last_http_status IS NULL OR last_http_status BETWEEN 100 AND 599",
        name="ck_terminal_delivery_jobs_last_http_status",
    ),
    sa.Index(
        "idx_terminal_delivery_jobs_sweep",
        "status",
        "next_retry_at",
        "created_at",
        postgresql_where=sa.text("status IN ('PENDING','RUNNING','FAILED')"),
    ),
    sa.Index(
        "uq_terminal_delivery_running_user",
        "user_id",
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING'"),
    ),
    sa.Index(
        "idx_terminal_delivery_unresolved_lane",
        "user_id",
        "created_at",
        "event_id",
        postgresql_where=sa.text("status IN ('PENDING','RUNNING','FAILED')"),
    ),
)


LIFECYCLE_COMMAND_STATES = ("PENDING", "WAITING_ASSESSMENT", "SUCCEEDED", "FAILED")
LIFECYCLE_COMMAND_KINDS = ("FINALIZE", "CLOSE_WITHOUT_SETTLEMENT")

lifecycle_commands = sa.Table(
    "lifecycle_commands",
    metadata,
    sa.Column("operation_id", sa.Text, primary_key=True),
    sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("command_kind", sa.Text, nullable=False),
    sa.Column("client_action_id", sa.Text, nullable=False),
    sa.Column("request_fingerprint", sa.Text, nullable=False),
    sa.Column("state", sa.Text, nullable=False, server_default=sa.text("'PENDING'")),
    sa.Column("cutoff_turn", sa.Integer),
    sa.Column("result_payload", JSONB),
    sa.Column("result_version", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("result_digest", sa.Text),
    sa.Column(
        "available_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.Column("claim_token", sa.Uuid(as_uuid=True)),
    sa.Column("claim_until", sa.TIMESTAMP(timezone=True)),
    sa.Column("attempt_count", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("failure_count", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("last_error_code", sa.Text),
    sa.Column("completion_claim_token", sa.Uuid(as_uuid=True)),
    sa.Column("completion_claim_until", sa.TIMESTAMP(timezone=True)),
    sa.Column(
        "capacity_reservation_id", sa.Text,
        sa.ForeignKey("runtime.capacity_reservations.reservation_id",
                      name="fk_lifecycle_capacity", deferrable=True, initially="DEFERRED"),
    ),
    sa.Column("acked_at", sa.TIMESTAMP(timezone=True)),
    sa.Column(
        "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.Column(
        "updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.Column("completed_at", sa.TIMESTAMP(timezone=True)),
    sa.CheckConstraint(
        "state IN ('PENDING','WAITING_ASSESSMENT','SUCCEEDED','FAILED')",
        name="ck_lifecycle_commands_state",
    ),
    sa.CheckConstraint(
        "command_kind IN ('FINALIZE','CLOSE_WITHOUT_SETTLEMENT')",
        name="ck_lifecycle_commands_kind",
    ),
    sa.CheckConstraint(
        "result_payload IS NULL OR octet_length(result_payload::text) <= 16384",
        name="ck_lifecycle_commands_result_payload_size",
    ),
    sa.UniqueConstraint("run_id", name="uq_lifecycle_commands_run"),
    sa.Index("ix_lifecycle_unaccounted", "operation_id",
             postgresql_where=sa.text("acked_at IS NULL AND capacity_reservation_id IS NULL")),
    sa.Index(
        "idx_lifecycle_commands_due",
        "available_at",
        "operation_id",
        postgresql_where=sa.text("state IN ('PENDING','WAITING_ASSESSMENT')"),
    ),
    sa.Index(
        "idx_lifecycle_commands_completion_claim",
        "available_at",
        "completed_at",
        "operation_id",
        postgresql_where=sa.text("state = 'SUCCEEDED' AND acked_at IS NULL"),
    ),
)

# Admission accounting includes generation reservations and unprojected assessments.
assessment_admission_policy = sa.Table(
    "assessment_admission_policy",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mode", sa.Text, nullable=False, server_default="shadow"),
    sa.Column("global_limit", sa.Integer, nullable=False, server_default="200"),
    sa.Column("member_limit", sa.Integer, nullable=False, server_default="10"),
    sa.Column("enforce_members", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("version", sa.Integer, nullable=False, server_default="0"),
    sa.Column("shadow_rejected", sa.BigInteger, nullable=False, server_default="0"),
    sa.CheckConstraint("id=1", name="assessment_admission_policy_id_check"),
    sa.CheckConstraint(
        "mode IN ('off','shadow','enforce')", name="assessment_admission_policy_mode_check"
    ),
    sa.CheckConstraint("global_limit>0", name="assessment_admission_policy_global_limit_check"),
    sa.CheckConstraint(
        "member_limit>0 AND member_limit<=global_limit", name="assessment_admission_policy_check"
    ),
    sa.CheckConstraint(
        "jsonb_typeof(enforce_members)='array'",
        name="assessment_admission_policy_enforce_members_check",
    ),
    sa.CheckConstraint(
        "mode<>'enforce' OR jsonb_array_length(enforce_members)>0",
        name="assessment_admission_policy_check1",
    ),
)
assessment_admission_policy_audit = sa.Table(
    "assessment_admission_policy_audit",
    metadata,
    sa.Column("version", sa.Integer, primary_key=True),
    sa.Column("actor", sa.Text, nullable=False),
    sa.Column("reason", sa.Text, nullable=False),
    sa.Column("policy", JSONB, nullable=False),
    _created_at(),
)
assessment_admission_credits = sa.Table(
    "assessment_admission_credits",
    metadata,
    sa.Column(
        "run_id",
        sa.Text,
        sa.ForeignKey("runtime.chapter_runs.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("reservation_id", sa.Text, nullable=False),
    sa.Column("generation_job_id", sa.Text),
    sa.Column("generation_attempt", sa.Integer),
    sa.Column("policy_version", sa.BigInteger),
    sa.Column("accounted", sa.Boolean),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("release_reason", sa.Text),
    _created_at(),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("clock_timestamp()"),
    ),
    sa.CheckConstraint("turn_no>0", name="assessment_admission_credits_turn_no_check"),
    sa.CheckConstraint(
        "state IN ('RESERVED','ASSESSMENT','RELEASED')",
        name="assessment_admission_credits_state_check",
    ),
    sa.Index("ix_assessment_unaccounted", "run_id", "turn_no",
             postgresql_where=sa.text("state<>'RELEASED' AND accounted IS NOT TRUE")),
    sa.Index(
        "idx_admission_active_member", "user_id", postgresql_where=sa.text("state <> 'RELEASED'")
    ),
)

# Bounded active delivery data; ACK removes payload and keeps a compact exact-token tombstone.
capacity_counters = sa.Table(
    'capacity_counters', metadata,
    sa.Column('scope', sa.Text, primary_key=True),
    sa.Column('used', sa.BigInteger, nullable=False, server_default='0'),
    sa.Column('hard_limit', sa.BigInteger, nullable=False),
    sa.Column('version', sa.BigInteger, nullable=False, server_default='1'),
    sa.CheckConstraint('used >= 0 AND hard_limit >= 0', name='capacity_counters_check'),
)
capacity_reservations = sa.Table(
    'capacity_reservations', metadata,
    sa.Column('reservation_id', sa.Text, primary_key=True),
    sa.Column('scope', sa.Text, sa.ForeignKey('runtime.capacity_counters.scope'), nullable=False),
    sa.Column('identity', sa.Text, nullable=False),
    sa.Column('member_id', sa.Text),
    sa.Column('state', sa.Text, nullable=False),
    sa.Column('policy_version', sa.BigInteger, nullable=False),
    sa.UniqueConstraint('scope', 'identity'),
)
run_events = sa.Table(
    'run_events', metadata,
    sa.Column('event_id', sa.Text, primary_key=True),
    sa.Column('run_id', sa.Text, nullable=False),
    sa.Column('event_kind', sa.Text, nullable=False),
    sa.Column('state_version', sa.BigInteger, nullable=False),
    sa.Column('payload', JSONB, nullable=False),
    sa.Column('digest', sa.Text, nullable=False),
    sa.Column('payload_bytes', sa.Integer, nullable=False),
    sa.Column(
        'reservation_id', sa.Text,
        sa.ForeignKey('runtime.capacity_reservations.reservation_id'),
        nullable=False, unique=True,
    ),
    _created_at('available_at'),
    sa.Column('claim_token', sa.Text),
    sa.Column('claimed_once', sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column('claim_until', sa.TIMESTAMP(timezone=True)),
    sa.CheckConstraint('payload_bytes BETWEEN 1 AND 16384', name='run_events_payload_bytes_check'),
)
sa.Index('ix_run_events_due', run_events.c.available_at, run_events.c.event_id)
run_event_tombstones = sa.Table(
    'run_event_tombstones', metadata,
    sa.Column('event_id', sa.Text, primary_key=True),
    sa.Column('claim_token', sa.Text, nullable=False),
    sa.Column('schema_version', sa.Integer, nullable=False),
    sa.Column('digest', sa.Text, nullable=False),
    _created_at('acked_at'),
)

# C3 internal references; the metadata planner is not enabled by this table.
session_heads = sa.Table(
    "session_heads",
    metadata,
    sa.Column("user_id", sa.Text, primary_key=True),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), primary_key=True),
    sa.Column("active_run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id")),
    sa.Column("lineage_tail_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id")),
    sa.Column("version", sa.BigInteger, nullable=False),
    sa.CheckConstraint("version > 0", name="ck_session_heads_version"),
)
sa.Index(
    "idx_chapter_runs_predecessor_metadata",
    chapter_runs.c.user_id,
    chapter_runs.c.character_uid,
    chapter_runs.c.chapter_uid,
    chapter_runs.c.content_release_id,
    chapter_runs.c.started_at,
    chapter_runs.c.id,
)

run_state_channels = sa.Table(
    'run_state_channels', metadata,
    sa.Column('run_id', sa.Text, sa.ForeignKey('runtime.chapter_runs.id'), primary_key=True),
    sa.Column('slot_one', sa.Text,
              sa.ForeignKey('runtime.capacity_reservations.reservation_id'),
              nullable=False, unique=True),
    sa.Column('slot_two', sa.Text,
              sa.ForeignKey('runtime.capacity_reservations.reservation_id'),
              nullable=False, unique=True),
    sa.Column('published_version', sa.BigInteger),
)
run_state_producers = sa.Table(
    'run_state_producers', metadata,
    sa.Column('run_id', sa.Text,
              sa.ForeignKey('runtime.run_state_channels.run_id', ondelete='CASCADE'),
              primary_key=True),
    sa.Column('producer_key', sa.Text, primary_key=True),
    sa.Column('kind', sa.Text, nullable=False),
    sa.Column('turn_no', sa.Integer),
)
sa.Index('ix_run_state_producers_turn', run_state_producers.c.run_id,
         run_state_producers.c.kind, run_state_producers.c.turn_no)
sa.Index('ix_run_events_state', run_events.c.run_id, run_events.c.state_version,
         postgresql_where=sa.text("event_kind='RUN_STATE'"))
