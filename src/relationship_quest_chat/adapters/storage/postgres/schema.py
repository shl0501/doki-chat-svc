"""chat DB 스키마 (SQLAlchemy Core) — 스펙 §5 DDL의 단일 정본.

정본: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md` §5.
의도적 편차는 `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`의 "의도적 편차" 절이
정본이며 아래 각 컬럼에 D0~D6으로 표기했다.

- D0: 모든 id는 `uuid`가 아니라 `text`(앱이 `run_<hex12>` 형식으로 발급).
- D1: `relationship_events.kind`에 `'TURN'` envelope 추가(seq=0 턴 레벨 행).
- D2: `topic_events.payload jsonb NOT NULL`.
- D3: `settlements.payload jsonb NOT NULL`.
- D4: `chapter_run_aggregate.recent_turn_reasons jsonb NOT NULL DEFAULT '[]'`.
- D5: `dialogue_turns.beat_id` / `beat_candidate_id`.
- D6: `objective_events.payload`에 record 재구성용 필드 저장.

Alembic 마이그레이션(`migrations/versions/0001_chat_schema.py`)은 이 `metadata`로
`create_all` 한다 — DDL을 손으로 이중화하지 않는다.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

metadata = sa.MetaData()


def _created_at(name: str = "created_at") -> sa.Column:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _empty_json_array() -> sa.TextClause:
    return sa.text("'[]'::jsonb")


quest_sessions = sa.Table(
    "quest_sessions",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),  # D0: text id
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("character_id", sa.Text, nullable=False),
    _created_at(),
    # (user_id, character_id) 비유니크: 같은 캐릭터 재도전 계보 허용
    sa.Index("idx_quest_sessions_user", "user_id", "character_id"),
)

chapter_runs = sa.Table(
    "chapter_runs",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),  # D0
    sa.Column(
        "quest_session_id",
        sa.Text,
        sa.ForeignKey("quest_sessions.id"),
        nullable=False,
    ),
    # 소유자 질의용 복제(정본은 quest_sessions)
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("chapter_id", sa.Text, nullable=False),
    # 챕터 1 전용(소개팅/우연). 그 외 NULL
    sa.Column("meeting_context", sa.Text),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'ACTIVE'")),
    sa.Column("current_turn_no", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("assessed_through_turn", sa.Integer, nullable=False, server_default=sa.text("0")),
    # 낙관 잠금: 모든 상태 전이 UPDATE는 WHERE state_version = :expected
    sa.Column("state_version", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("persona_revision", sa.Text, nullable=False),
    sa.Column("prompt_versions", JSONB, nullable=False),
    sa.Column("model_configs", JSONB, nullable=False),
    # run이 실제로 해석한 콘텐츠 revision pin (설계 §9.3). 키는 quest / relationship_profile /
    # chapter_asset이며 persona는 위 `persona_revision` 컬럼이 이미 소유한다. nullable인
    # 이유는 0002 이전에 만들어진 run 때문이다 — 그런 run은 재수화 때 현행 pointer로 해석한다.
    sa.Column("content_revisions", JSONB),
    # v1 reads the legacy JSONB/columns above. v2 reads normalized pin tables and is
    # fail-closed; migration 0004 backfills only rows whose closure can be proven.
    sa.Column(
        "content_pin_version", sa.SmallInteger, nullable=False, server_default=sa.text("1")
    ),
    # Cross-metadata FK to content_releases is installed explicitly by migration 0004.
    sa.Column("content_release_id", sa.Text),
    sa.Column("carryover_from_run_id", sa.Text, sa.ForeignKey("chapter_runs.id")),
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
    sa.CheckConstraint(
        "content_pin_version IN (1, 2)", name="ck_chapter_runs_content_pin_version"
    ),
    sa.CheckConstraint(
        "content_pin_version = 1 OR content_release_id IS NOT NULL",
        name="ck_chapter_runs_v2_release",
    ),
    sa.Index("idx_chapter_runs_session", "quest_session_id"),
    sa.Index("idx_chapter_runs_user", "user_id", "status"),
    # 한 계보에 비종결 run은 하나만
    sa.Index(
        "uq_chapter_runs_open",
        "quest_session_id",
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
    ),
)

# The two normalized run-pin tables live in chat metadata so 0001 can materialize a
# coherent fresh chat schema. Cross-metadata FKs (definition/slot/release) are added by
# 0004 after the content tables exist.
run_content_pins = sa.Table(
    "run_content_pins",
    metadata,
    sa.Column(
        "run_id",
        sa.Text,
        sa.ForeignKey("chapter_runs.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("slot", sa.Text, primary_key=True),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Index("idx_run_content_pins_definition", "kind", "revision"),
)

run_generation_pins = sa.Table(
    "run_generation_pins",
    metadata,
    sa.Column(
        "run_id",
        sa.Text,
        sa.ForeignKey("chapter_runs.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("role", sa.Text, primary_key=True),
    sa.Column("prompt_version", sa.Text, nullable=False),
    sa.Column("response_schema_version", sa.Text, nullable=False),
    sa.Column("validator_rule_set_version", sa.Text),
    sa.Column("model_config_slot", sa.Text, nullable=False),
    sa.ForeignKeyConstraint(
        ["run_id", "model_config_slot"],
        ["run_content_pins.run_id", "run_content_pins.slot"],
        name="fk_run_generation_pins_model_slot",
        ondelete="CASCADE",
    ),
    sa.CheckConstraint(
        "role IN ('dialogue','assessor','final')", name="ck_run_generation_pins_role"
    ),
    sa.CheckConstraint(
        "(role = 'dialogue' AND model_config_slot = 'dialogue_model_config') OR "
        "(role = 'assessor' AND model_config_slot = 'assessor_model_config') OR "
        "(role = 'final' AND model_config_slot = 'final_model_config')",
        name="ck_run_generation_pins_model_slot",
    ),
    sa.CheckConstraint(
        "(role = 'assessor' AND validator_rule_set_version IS NOT NULL) OR "
        "(role <> 'assessor' AND validator_rule_set_version IS NULL)",
        name="ck_run_generation_pins_rule_set",
    ),
)

dialogue_turns = sa.Table(
    "dialogue_turns",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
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
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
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
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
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
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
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
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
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
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
    sa.Column("familiarity", sa.SmallInteger, nullable=False),
    sa.Column("trust", sa.SmallInteger, nullable=False),
    sa.Column("comfort", sa.SmallInteger, nullable=False),
    sa.Column("attraction", sa.SmallInteger, nullable=False),
    # 관측용: 엔진이 evidence를 반영한 턴 수. 정산 readiness 입력이 아니다 —
    # judge는 ledger에서 positive 레코드 수를 다시 센다(둘은 HOLD/FAIL run에서 갈라진다).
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
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
    sa.Column("proposal_turn_no", sa.Integer, nullable=False),
    sa.Column("user_message", sa.Text, nullable=False),
    # 라우터가 잡은 근거 표현
    sa.Column("router_evidence", sa.Text),
    _created_at(),
)

# 15턴 무제안 HOLD는 settlements만 있고 final_proposals가 없는 상태로 표현된다.
settlements = sa.Table(
    "settlements",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
    sa.Column("outcome", sa.Text, nullable=False),
    # ACCEPT_WITH_CONDITION/DEFER/DECLINE/NO_ACT 등
    sa.Column("character_act", sa.Text, nullable=False),
    # 예: HOLD_NO_USER_PROPOSAL. 그 외 NULL
    sa.Column("hold_reason", sa.Text),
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
    sa.CheckConstraint("outcome IN ('PASS','HOLD','FAIL')", name="ck_settlements_outcome"),
)

assessment_jobs = sa.Table(
    "assessment_jobs",
    metadata,
    sa.Column("run_id", sa.Text, sa.ForeignKey("chapter_runs.id"), primary_key=True),
    sa.Column("turn_no", sa.Integer, primary_key=True),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'PENDING'")),
    sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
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
