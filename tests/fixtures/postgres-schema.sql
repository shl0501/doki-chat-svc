--
-- PostgreSQL database dump
--

\restrict RQCTestSchemaSnapshot

-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: admin; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA admin;


--
-- Name: content; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA content;


--
-- Name: runtime; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA runtime;


--
-- Name: account_assessment_credit(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.account_assessment_credit() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE p record; old_active integer := 0; new_active integer := 0;
 old_reserved integer := 0; old_assessment integer := 0;
 new_reserved integer := 0; new_assessment integer := 0;
BEGIN
 IF TG_OP='UPDATE' THEN
  IF NEW.run_id<>OLD.run_id OR NEW.turn_no<>OLD.turn_no OR NEW.user_id<>OLD.user_id THEN
   RAISE EXCEPTION 'assessment credit identity is immutable';
  END IF;
  IF OLD.accounted IS TRUE AND OLD.state=NEW.state THEN NEW.accounted:=true; RETURN NEW; END IF;
  IF OLD.accounted IS TRUE THEN
   old_active := (OLD.state<>'RELEASED')::integer;
   old_reserved := (OLD.state='RESERVED')::integer;
   old_assessment := (OLD.state='ASSESSMENT')::integer;
  END IF;
 END IF;
 new_active := (NEW.state<>'RELEASED')::integer;
 new_reserved := (NEW.state='RESERVED')::integer;
 new_assessment := (NEW.state='ASSESSMENT')::integer;
 NEW.accounted := true;
 IF old_active=0 AND new_active=0 THEN RETURN NEW; END IF;
 PERFORM runtime.lock_assessment_admission_policy();
 SELECT * INTO p FROM runtime.assessment_admission_policy WHERE id=1;
 INSERT INTO runtime.capacity_counters(scope,hard_limit,version) VALUES
  ('assessment',p.global_limit,p.version),
  ('assessment_member:'||NEW.user_id,p.member_limit,p.version),
  ('assessment_run:'||NEW.run_id,3,p.version),
  ('assessment_state:ASSESSMENT',p.global_limit,p.version),
  ('assessment_state:RESERVED',p.global_limit,p.version)
 ON CONFLICT DO NOTHING;
 -- The policy is the global boundary. No run/job/credit is acquired after it.
 UPDATE runtime.capacity_counters SET used=used+new_active-old_active,
  hard_limit=p.global_limit,version=p.version WHERE scope='assessment';
 UPDATE runtime.capacity_counters SET used=used+new_active-old_active,
  hard_limit=p.member_limit,version=p.version WHERE scope='assessment_member:'||NEW.user_id;
 UPDATE runtime.capacity_counters SET used=used+new_assessment-old_assessment
  WHERE scope='assessment_run:'||NEW.run_id;
 UPDATE runtime.capacity_counters SET used=used+new_assessment-old_assessment,
  hard_limit=p.global_limit,version=p.version WHERE scope='assessment_state:ASSESSMENT';
 UPDATE runtime.capacity_counters SET used=used+new_reserved-old_reserved,
  hard_limit=p.global_limit,version=p.version WHERE scope='assessment_state:RESERVED';
 RETURN NEW;
END $$;


--
-- Name: advance_lifecycle_control_version(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.advance_lifecycle_control_version() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF TG_OP='INSERT' OR NEW.cutoff_turn IS DISTINCT FROM OLD.cutoff_turn THEN
   UPDATE runtime.chapter_runs
   SET control_version=COALESCE(control_version,state_version)+1 WHERE id=NEW.run_id;
 END IF;
 RETURN NEW;
END $$;


--
-- Name: advance_run_control_version(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.advance_run_control_version() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF (NEW.status, NEW.current_turn_no, NEW.assessed_through_turn)
    IS DISTINCT FROM (OLD.status, OLD.current_turn_no, OLD.assessed_through_turn) THEN
   NEW.control_version := COALESCE(OLD.control_version, OLD.state_version) + 1;
 END IF;
 RETURN NEW;
END $$;


--
-- Name: backfill_assessment_capacity(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.backfill_assessment_capacity() RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE selected_run text; selected_turn integer;
BEGIN
 SELECT run_id,turn_no INTO selected_run,selected_turn FROM runtime.assessment_admission_credits
 WHERE state<>'RELEASED' AND accounted IS NOT TRUE ORDER BY run_id,turn_no LIMIT 1;
 IF NOT FOUND THEN RETURN 0; END IF;
 -- Each invocation owns one run and one exact credit before the global boundary.
 PERFORM id FROM runtime.chapter_runs WHERE id=selected_run FOR UPDATE;
 PERFORM turn_no FROM runtime.assessment_admission_credits
 WHERE run_id=selected_run AND turn_no=selected_turn FOR UPDATE;
 UPDATE runtime.assessment_admission_credits SET accounted=true
 WHERE run_id=selected_run AND turn_no=selected_turn AND state<>'RELEASED' AND accounted IS NOT TRUE;
 IF FOUND THEN RETURN 1; END IF;
 RETURN 0;
END $$;


--
-- Name: backfill_lifecycle_capacity(integer); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.backfill_lifecycle_capacity(p_limit integer DEFAULT 100) RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE item record; changed integer := 0; rid text; locked_rows jsonb;
BEGIN
 IF p_limit<1 OR p_limit>1000 THEN RAISE EXCEPTION 'batch must be 1..1000'; END IF;
 INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES('lifecycle',10000)
 ON CONFLICT DO NOTHING;
 -- Lock the bounded identities before any global counter mutation.
 SELECT jsonb_agg(to_jsonb(locked)) INTO locked_rows FROM (
  SELECT operation_id,user_id FROM runtime.lifecycle_commands
   WHERE acked_at IS NULL AND capacity_reservation_id IS NULL
   ORDER BY operation_id LIMIT p_limit FOR UPDATE SKIP LOCKED
 ) locked;
 FOR item IN SELECT * FROM jsonb_to_recordset(COALESCE(locked_rows,'[]'::jsonb))
   AS x(operation_id text,user_id text) LOOP
  rid := runtime.reserve_capacity('lifecycle',item.operation_id,item.user_id,true);
  UPDATE runtime.lifecycle_commands SET capacity_reservation_id=rid WHERE operation_id=item.operation_id;
  changed := changed+1;
 END LOOP;
 RETURN changed;
END $$;


--
-- Name: lock_assessment_admission_policy(boolean); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.lock_assessment_admission_policy(bounded boolean DEFAULT false) RETURNS void
    LANGUAGE plpgsql
    AS $$
DECLARE previous_timeout text;
BEGIN
 previous_timeout := current_setting('lock_timeout');
 IF bounded THEN PERFORM set_config('lock_timeout','250ms',true); END IF;
 INSERT INTO runtime.assessment_admission_policy(id) VALUES(1) ON CONFLICT DO NOTHING;
 PERFORM id FROM runtime.assessment_admission_policy WHERE id=1 FOR UPDATE;
 IF bounded THEN PERFORM set_config('lock_timeout',previous_timeout,true); END IF;
END $$;


--
-- Name: mark_assessment_credit_accounted(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.mark_assessment_credit_accounted() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 NEW.accounted:=true;
 IF TG_OP='INSERT' OR OLD.accounted IS NOT TRUE
   OR NEW.reservation_id IS DISTINCT FROM OLD.reservation_id THEN
  PERFORM runtime.lock_assessment_admission_policy();
  SELECT version INTO NEW.policy_version FROM runtime.assessment_admission_policy WHERE id=1;
 END IF;
 RETURN NEW;
END $$;


--
-- Name: probe_lifecycle_capacity(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.probe_lifecycle_capacity() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF NEW.acked_at IS NULL AND NEW.capacity_reservation_id IS NULL THEN
  -- This indexed existence probe is a cutover pause, not historical counting.
  -- Rows of this transaction are excluded: their reservation is made at commit.
  IF EXISTS(SELECT 1 FROM runtime.lifecycle_commands
    WHERE acked_at IS NULL AND capacity_reservation_id IS NULL
      AND xmin <> pg_current_xact_id()::xid LIMIT 1) THEN
   RAISE EXCEPTION 'LIFECYCLE_CAPACITY_BACKFILL_REQUIRED';
  END IF;
  IF NOT EXISTS(SELECT 1 FROM runtime.capacity_counters WHERE scope='lifecycle') THEN
   INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES('lifecycle',10000)
    ON CONFLICT DO NOTHING;
  END IF;
 END IF;
 RETURN NEW;
END $$;


--
-- Name: release_assessment_admission(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.release_assessment_admission() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF NEW.assessed_through_turn=OLD.assessed_through_turn AND NEW.status=OLD.status THEN RETURN NEW; END IF;
 IF NEW.status='ABANDONED' OR NEW.assessed_through_turn>OLD.assessed_through_turn THEN
   PERFORM turn_no FROM runtime.assessment_admission_credits
   WHERE run_id=NEW.id AND state<>'RELEASED' AND (NEW.status='ABANDONED' OR turn_no<=NEW.assessed_through_turn)
   ORDER BY turn_no FOR UPDATE;
   PERFORM runtime.lock_assessment_admission_policy();
   UPDATE runtime.assessment_admission_credits SET state='RELEASED',
      release_reason=CASE WHEN NEW.status='ABANDONED' THEN 'abandoned' ELSE 'projected' END,updated_at=clock_timestamp()
   WHERE run_id=NEW.id AND state<>'RELEASED' AND (NEW.status='ABANDONED' OR turn_no<=NEW.assessed_through_turn);
 END IF;
 RETURN NEW;
END $$;


--
-- Name: release_capacity(text, text); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.release_capacity(p_id text, p_state text DEFAULT 'RESERVED'::text) RETURNS boolean
    LANGUAGE plpgsql
    AS $$
DECLARE selected_scope text;
BEGIN
 DELETE FROM runtime.capacity_reservations WHERE reservation_id=p_id AND state=p_state
 RETURNING scope INTO selected_scope;
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE runtime.capacity_counters SET used=used-1 WHERE scope=selected_scope AND used>0;
 IF NOT FOUND THEN RAISE EXCEPTION 'capacity counter invariant violated'; END IF;
 RETURN true;
END $$;


--
-- Name: reserve_capacity(text, text, text, boolean); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.reserve_capacity(p_scope text, p_identity text, p_member text DEFAULT NULL::text, p_allow_debt boolean DEFAULT false) RETURNS text
    LANGUAGE plpgsql
    AS $$
DECLARE rid text; inserted text; existing_member text; policy bigint;
BEGIN
 rid := encode(sha256(convert_to(p_scope,'UTF8') || decode('00','hex') || convert_to(p_identity,'UTF8')),'hex');
 INSERT INTO runtime.capacity_reservations(reservation_id,scope,identity,member_id,state,policy_version)
 VALUES(rid,p_scope,p_identity,p_member,'RESERVED',1)
 ON CONFLICT DO NOTHING RETURNING reservation_id INTO inserted;
 IF inserted IS NOT NULL THEN
  UPDATE runtime.capacity_counters SET used=used+1
   WHERE scope=p_scope AND (p_allow_debt OR used<hard_limit) RETURNING version INTO policy;
  IF NOT FOUND THEN
   DELETE FROM runtime.capacity_reservations WHERE reservation_id=rid;
   RETURN NULL;
  END IF;
  UPDATE runtime.capacity_reservations SET policy_version=policy WHERE reservation_id=rid;
 ELSE
  SELECT member_id INTO existing_member FROM runtime.capacity_reservations WHERE reservation_id=rid;
  IF existing_member IS DISTINCT FROM p_member THEN
   RAISE EXCEPTION 'reservation identity belongs to another member';
  END IF;
 END IF;
 RETURN rid;
END $$;


--
-- Name: settle_lifecycle_capacity(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.settle_lifecycle_capacity() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE rid text;
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.acked_at IS NULL THEN
   -- The command may have been acknowledged later in this same transaction;
   -- an acknowledged row owes no reservation.
   PERFORM 1 FROM runtime.lifecycle_commands
    WHERE operation_id=NEW.operation_id AND acked_at IS NULL AND capacity_reservation_id IS NULL;
   IF NOT FOUND THEN RETURN NULL; END IF;
   rid := runtime.reserve_capacity('lifecycle',NEW.operation_id,NEW.user_id,false);
   IF rid IS NULL THEN RAISE EXCEPTION 'CAPACITY_FULL'; END IF;
   UPDATE runtime.lifecycle_commands SET capacity_reservation_id=rid
    WHERE operation_id=NEW.operation_id;
  END IF;
 ELSIF TG_OP='UPDATE' AND OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL THEN
  IF OLD.capacity_reservation_id IS NOT NULL THEN
   -- Clear the FK before deleting the exact reservation (constraint is deferred).
   UPDATE runtime.lifecycle_commands SET capacity_reservation_id=NULL
    WHERE operation_id=NEW.operation_id;
   PERFORM runtime.release_capacity(OLD.capacity_reservation_id,'RESERVED');
  END IF;
 END IF;
 RETURN NULL;
END $$;


--
-- Name: sync_assessment_counter_policy(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.sync_assessment_counter_policy() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 INSERT INTO runtime.capacity_counters(scope,hard_limit,version)
 VALUES('assessment',NEW.global_limit,NEW.version)
 ON CONFLICT(scope) DO UPDATE SET hard_limit=excluded.hard_limit,version=excluded.version;
 RETURN NEW;
END $$;


--
-- Name: track_assessment_admission(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.track_assessment_admission() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE r record;
BEGIN
 SELECT runs.user_id,runs.status,runs.assessed_through_turn,
        jsonb_typeof(v.payload #> '{splitPromptBundle,assessment}')='object' AS assessed
 INTO r FROM runtime.chapter_runs runs
 JOIN runtime.run_content_snapshots pins ON pins.run_id=runs.id
 JOIN content.chapter_versions v ON v.id=pins.chapter_version_id
 WHERE runs.id=NEW.run_id FOR UPDATE OF runs;
 IF NOT FOUND OR NOT COALESCE(r.assessed,false) OR NEW.turn_no<=0
    OR r.status='ABANDONED' OR NEW.turn_no<=r.assessed_through_turn THEN RETURN NEW; END IF;
 PERFORM turn_no FROM runtime.assessment_admission_credits WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no FOR UPDATE;
 PERFORM runtime.lock_assessment_admission_policy();
 -- Old APIs/direct commit paths have already accepted work. Account for them,
 -- never reject or discard an accepted dialogue while saving its assessment job.
 INSERT INTO runtime.assessment_admission_credits(run_id,turn_no,user_id,reservation_id,state)
 VALUES(NEW.run_id,NEW.turn_no,r.user_id,'assessment:'||NEW.run_id||':'||NEW.turn_no,'ASSESSMENT')
 ON CONFLICT(run_id,turn_no) DO UPDATE SET state='ASSESSMENT',release_reason=NULL,updated_at=clock_timestamp();
 RETURN NEW;
END $$;


--
-- Name: track_generation_admission(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.track_generation_admission() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE r record; p record; credit record; total bigint; member_total bigint; rejected boolean;
BEGIN
 IF NEW.turn_no<=0 THEN RETURN NEW; END IF;
 SELECT * INTO credit FROM runtime.assessment_admission_credits WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no;
 -- Status-only progress cannot change accounting and must not hold the global
 -- policy across the legacy worker's multi-row claim statement.
 IF credit.state='ASSESSMENT' OR NEW.status='READY' THEN RETURN NEW; END IF;
 IF NEW.status<>'FAILED' AND credit.state='RESERVED'
    AND credit.generation_job_id=NEW.job_id AND credit.generation_attempt=NEW.attempts THEN RETURN NEW; END IF;
 SELECT runs.user_id,runs.status,runs.assessed_through_turn,
        jsonb_typeof(v.payload #> '{splitPromptBundle,assessment}')='object' AS assessed
 INTO r FROM runtime.chapter_runs runs
 JOIN runtime.run_content_snapshots pins ON pins.run_id=runs.id
 JOIN content.chapter_versions v ON v.id=pins.chapter_version_id
 WHERE runs.id=NEW.run_id FOR UPDATE OF runs;
 IF NOT FOUND OR NOT COALESCE(r.assessed,false) THEN RETURN NEW; END IF;
 SELECT * INTO credit FROM runtime.assessment_admission_credits WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no FOR UPDATE;
 PERFORM runtime.lock_assessment_admission_policy(NEW.status IN ('PENDING','GENERATING_TEXT') AND (TG_OP='INSERT' OR NEW.attempts IS DISTINCT FROM OLD.attempts));
 SELECT * INTO credit FROM runtime.assessment_admission_credits WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no;
 IF r.status='ABANDONED' OR NEW.turn_no<=r.assessed_through_turn THEN RETURN NEW; END IF;
 IF NEW.status='FAILED' THEN
   UPDATE runtime.assessment_admission_credits SET state='RELEASED',release_reason='generation_failed',updated_at=clock_timestamp()
   WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no AND state='RESERVED'
     AND generation_job_id=NEW.job_id AND generation_attempt=NEW.attempts
     AND NEW.committed_turn_no IS NULL;
   RETURN NEW;
 END IF;
 -- Once a dialogue is committed, the original reservation belongs to assessment.
 IF credit.state='ASSESSMENT' OR NEW.status='READY' THEN RETURN NEW; END IF;
 IF credit.state='RESERVED' AND credit.generation_job_id=NEW.job_id AND credit.generation_attempt=NEW.attempts THEN RETURN NEW; END IF;
 SELECT * INTO p FROM runtime.assessment_admission_policy WHERE id=1;
 IF EXISTS(SELECT 1 FROM runtime.assessment_admission_credits
   WHERE state<>'RELEASED' AND accounted IS NOT TRUE LIMIT 1) THEN
  RAISE EXCEPTION 'ASSESSMENT_CAPACITY_BACKFILL_REQUIRED';
 END IF;
 SELECT COALESCE((SELECT used FROM runtime.capacity_counters WHERE scope='assessment'),0),
  COALESCE((SELECT used FROM runtime.capacity_counters WHERE scope='assessment_member:'||r.user_id),0)
 INTO total,member_total;
 IF NOT (p.mode='enforce' AND p.enforce_members ? r.user_id) AND
  COALESCE((SELECT used FROM runtime.capacity_counters WHERE scope='assessment_run:'||NEW.run_id),0)>=3 THEN
  RAISE EXCEPTION 'ASSESSMENT_BACKLOG';
 END IF;
 rejected := total>=p.global_limit OR member_total>=p.member_limit;
 IF rejected AND p.mode='enforce' THEN
   RAISE EXCEPTION USING ERRCODE='P0001', MESSAGE='ASSESSMENT_CAPACITY_EXCEEDED';
 END IF;
 IF rejected AND p.mode='shadow' THEN
   UPDATE runtime.assessment_admission_policy SET shadow_rejected=shadow_rejected+1 WHERE id=1;
 END IF;
 INSERT INTO runtime.assessment_admission_credits(run_id,turn_no,user_id,reservation_id,generation_job_id,generation_attempt,state)
 VALUES(NEW.run_id,NEW.turn_no,r.user_id,NEW.job_id||':'||NEW.attempts,NEW.job_id,NEW.attempts,'RESERVED')
 ON CONFLICT(run_id,turn_no) DO UPDATE SET reservation_id=excluded.reservation_id,generation_job_id=excluded.generation_job_id,
 generation_attempt=excluded.generation_attempt,policy_version=excluded.policy_version,
 state='RESERVED',release_reason=NULL,updated_at=clock_timestamp();
 RETURN NEW;
END $$;


--
-- Name: track_lifecycle_capacity(); Type: FUNCTION; Schema: runtime; Owner: -
--

CREATE FUNCTION runtime.track_lifecycle_capacity() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF TG_OP='INSERT' AND NEW.acked_at IS NULL THEN
  -- This indexed existence probe is a cutover pause, not historical counting.
  IF EXISTS(SELECT 1 FROM runtime.lifecycle_commands
    WHERE acked_at IS NULL AND capacity_reservation_id IS NULL LIMIT 1) THEN
   RAISE EXCEPTION 'LIFECYCLE_CAPACITY_BACKFILL_REQUIRED';
  END IF;
  INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES('lifecycle',10000)
   ON CONFLICT DO NOTHING;
  NEW.capacity_reservation_id := runtime.reserve_capacity('lifecycle',NEW.operation_id,NEW.user_id,false);
  IF NEW.capacity_reservation_id IS NULL THEN RAISE EXCEPTION 'CAPACITY_FULL'; END IF;
 ELSIF TG_OP='UPDATE' AND OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL THEN
  IF OLD.capacity_reservation_id IS NOT NULL THEN
   -- Clear the FK before deleting the exact reservation (constraint is deferred).
   PERFORM runtime.release_capacity(OLD.capacity_reservation_id,'RESERVED');
  END IF;
  NEW.capacity_reservation_id := NULL;
 END IF;
 RETURN NEW;
END $$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: audit_events; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.audit_events (
    id text NOT NULL,
    actor_id text NOT NULL,
    action text NOT NULL,
    target_type text NOT NULL,
    target_id text NOT NULL,
    request_id text,
    idempotency_key text,
    metadata jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_admin_audit_events_action_length CHECK (((char_length(action) >= 1) AND (char_length(action) <= 128))),
    CONSTRAINT ck_admin_audit_events_correlation_length CHECK ((((request_id IS NULL) OR ((char_length(request_id) >= 1) AND (char_length(request_id) <= 200))) AND ((idempotency_key IS NULL) OR ((char_length(idempotency_key) >= 1) AND (char_length(idempotency_key) <= 200))))),
    CONSTRAINT ck_admin_audit_events_id_length CHECK (((char_length(id) >= 1) AND (char_length(id) <= 128))),
    CONSTRAINT ck_admin_audit_events_target_id_length CHECK (((char_length(target_id) >= 1) AND (char_length(target_id) <= 128))),
    CONSTRAINT ck_admin_audit_events_target_type_length CHECK (((char_length(target_type) >= 1) AND (char_length(target_type) <= 128)))
);


--
-- Name: authoring_documents; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.authoring_documents (
    project_id text NOT NULL,
    document_type text NOT NULL,
    document_key text NOT NULL,
    body jsonb NOT NULL,
    body_sha256 text NOT NULL,
    CONSTRAINT ck_admin_authoring_documents_sha256 CHECK ((body_sha256 ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: authoring_projects; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.authoring_projects (
    id text NOT NULL,
    platform_character_id bigint NOT NULL,
    character_uid uuid NOT NULL,
    state text NOT NULL,
    workspace_version integer DEFAULT 1 NOT NULL,
    latest_revision_id text,
    created_by text NOT NULL,
    updated_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_admin_authoring_projects_state CHECK ((state = ANY (ARRAY['ACTIVE'::text, 'ARCHIVED'::text]))),
    CONSTRAINT ck_admin_authoring_projects_version CHECK ((workspace_version > 0))
);


--
-- Name: authoring_revision_documents; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.authoring_revision_documents (
    id text NOT NULL,
    revision_id text NOT NULL,
    document_type text NOT NULL,
    document_key text NOT NULL,
    body jsonb NOT NULL,
    body_sha256 text NOT NULL,
    CONSTRAINT ck_admin_revision_documents_sha256 CHECK ((body_sha256 ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: authoring_revisions; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.authoring_revisions (
    id text NOT NULL,
    project_id text NOT NULL,
    revision_number integer NOT NULL,
    previous_revision_id text,
    change_type text NOT NULL,
    target_key text,
    snapshot_digest text NOT NULL,
    validation_state text DEFAULT 'PENDING'::text NOT NULL,
    validation_report jsonb,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_admin_authoring_revisions_change_type CHECK ((change_type = ANY (ARRAY['INITIAL_CHARACTER'::text, 'CHARACTER_REVISION'::text, 'CHAPTER_REVISION'::text, 'QUEST_REVISION'::text]))),
    CONSTRAINT ck_admin_authoring_revisions_number CHECK ((revision_number > 0)),
    CONSTRAINT ck_admin_authoring_revisions_snapshot_digest CHECK ((snapshot_digest ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_authoring_revisions_validation_state CHECK ((validation_state = ANY (ARRAY['PENDING'::text, 'VALIDATED'::text, 'INVALID'::text])))
);


--
-- Name: content_drafts; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.content_drafts (
    id text NOT NULL,
    state text NOT NULL,
    draft_version integer NOT NULL,
    artifact_uri text NOT NULL,
    artifact_sha256 text NOT NULL,
    quest_revision text NOT NULL,
    closure_digest text,
    closure_report jsonb,
    release_notes text,
    created_by text NOT NULL,
    submitted_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    validated_at timestamp with time zone,
    submitted_at timestamp with time zone,
    authoring_revision_id text,
    evidence_digest text,
    CONSTRAINT ck_admin_content_drafts_artifact_sha256 CHECK ((artifact_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_content_drafts_artifact_uri_length CHECK (((char_length(artifact_uri) >= 1) AND (char_length(artifact_uri) <= 500))),
    CONSTRAINT ck_admin_content_drafts_closure_digest CHECK (((closure_digest IS NULL) OR (closure_digest ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT ck_admin_content_drafts_evidence_digest CHECK (((evidence_digest IS NULL) OR (evidence_digest ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT ck_admin_content_drafts_id_length CHECK (((char_length(id) >= 1) AND (char_length(id) <= 128))),
    CONSTRAINT ck_admin_content_drafts_quest_revision_length CHECK (((char_length(quest_revision) >= 1) AND (char_length(quest_revision) <= 128))),
    CONSTRAINT ck_admin_content_drafts_release_notes_length CHECK (((release_notes IS NULL) OR (char_length(release_notes) <= 2000))),
    CONSTRAINT ck_admin_content_drafts_state CHECK ((state = ANY (ARRAY['DRAFT'::text, 'VALIDATED'::text, 'SUBMITTED'::text, 'APPROVED'::text, 'REJECTED'::text]))),
    CONSTRAINT ck_admin_content_drafts_version CHECK ((draft_version > 0))
);


--
-- Name: draft_evidence; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.draft_evidence (
    id text NOT NULL,
    draft_id text NOT NULL,
    authoring_revision_id text NOT NULL,
    scenario text NOT NULL,
    target_chapter_uid uuid,
    model text NOT NULL,
    run_id text NOT NULL,
    result jsonb NOT NULL,
    content jsonb NOT NULL,
    content_sha256 text NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_by text,
    deleted_at timestamp with time zone,
    CONSTRAINT ck_admin_draft_evidence_content_sha256 CHECK ((content_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_draft_evidence_deletion CHECK (((deleted_by IS NULL) = (deleted_at IS NULL)))
);


--
-- Name: draft_reviews; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.draft_reviews (
    id text NOT NULL,
    draft_id text NOT NULL,
    draft_version integer NOT NULL,
    decision text NOT NULL,
    actor_id text NOT NULL,
    artifact_sha256 text NOT NULL,
    closure_digest text NOT NULL,
    reason text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    evidence_digest text,
    CONSTRAINT ck_admin_draft_reviews_artifact_sha256 CHECK ((artifact_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_draft_reviews_closure_digest CHECK ((closure_digest ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_draft_reviews_decision CHECK ((decision = ANY (ARRAY['APPROVED'::text, 'REJECTED'::text]))),
    CONSTRAINT ck_admin_draft_reviews_evidence_digest CHECK (((evidence_digest IS NULL) OR (evidence_digest ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT ck_admin_draft_reviews_id_length CHECK (((char_length(id) >= 1) AND (char_length(id) <= 128))),
    CONSTRAINT ck_admin_draft_reviews_reason_length CHECK (((char_length(reason) >= 1) AND (char_length(reason) <= 500))),
    CONSTRAINT ck_admin_draft_reviews_version CHECK ((draft_version > 0))
);


--
-- Name: environment_promotions; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.environment_promotions (
    id text NOT NULL,
    draft_id text NOT NULL,
    draft_version integer NOT NULL,
    environment text NOT NULL,
    state text NOT NULL,
    actor_id text NOT NULL,
    review_id text NOT NULL,
    artifact_sha256 text NOT NULL,
    closure_digest text NOT NULL,
    expected_release_id text NOT NULL,
    source_environment text,
    source_release_id text,
    target_release_id text,
    verify_status text,
    error_code text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    authoring_revision_id text,
    planned_manifest_hash text,
    platform_sync_state text DEFAULT 'NOT_REQUESTED'::text NOT NULL,
    platform_sync_error_code text,
    platform_synced_at timestamp with time zone,
    CONSTRAINT ck_admin_environment_promotions_artifact_sha256 CHECK ((artifact_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_environment_promotions_closure_digest CHECK ((closure_digest ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_environment_promotions_completion CHECK ((((state = 'PENDING'::text) AND (completed_at IS NULL)) OR ((state <> 'PENDING'::text) AND (completed_at IS NOT NULL)))),
    CONSTRAINT ck_admin_environment_promotions_environment_length CHECK (((char_length(environment) >= 1) AND (char_length(environment) <= 128))),
    CONSTRAINT ck_admin_environment_promotions_error_code CHECK (((error_code IS NULL) OR (error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'::text))),
    CONSTRAINT ck_admin_environment_promotions_id_length CHECK (((char_length(id) >= 1) AND (char_length(id) <= 128))),
    CONSTRAINT ck_admin_environment_promotions_planned_manifest_hash CHECK (((planned_manifest_hash IS NULL) OR (planned_manifest_hash ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT ck_admin_environment_promotions_platform_sync_completion CHECK ((((platform_sync_state = ANY (ARRAY['NOT_REQUESTED'::text, 'PENDING'::text])) AND (platform_sync_error_code IS NULL) AND (platform_synced_at IS NULL)) OR ((platform_sync_state = 'SYNCED'::text) AND (platform_sync_error_code IS NULL) AND (platform_synced_at IS NOT NULL)) OR ((platform_sync_state = 'FAILED'::text) AND (platform_sync_error_code IS NOT NULL) AND (platform_synced_at IS NULL)))),
    CONSTRAINT ck_admin_environment_promotions_platform_sync_error_code CHECK (((platform_sync_error_code IS NULL) OR (platform_sync_error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'::text))),
    CONSTRAINT ck_admin_environment_promotions_platform_sync_state CHECK ((platform_sync_state = ANY (ARRAY['NOT_REQUESTED'::text, 'PENDING'::text, 'SYNCED'::text, 'FAILED'::text]))),
    CONSTRAINT ck_admin_environment_promotions_recovery_identity CHECK (((authoring_revision_id IS NULL) = (planned_manifest_hash IS NULL))),
    CONSTRAINT ck_admin_environment_promotions_release_ids CHECK (((expected_release_id ~ '^release-[0-9a-f]{32}$'::text) AND ((source_release_id IS NULL) OR (source_release_id ~ '^release-[0-9a-f]{32}$'::text)) AND ((target_release_id IS NULL) OR (target_release_id ~ '^release-[0-9a-f]{32}$'::text)))),
    CONSTRAINT ck_admin_environment_promotions_source CHECK (((source_environment IS NULL) = (source_release_id IS NULL))),
    CONSTRAINT ck_admin_environment_promotions_source_environment_length CHECK (((source_environment IS NULL) OR ((char_length(source_environment) >= 1) AND (char_length(source_environment) <= 128)))),
    CONSTRAINT ck_admin_environment_promotions_state CHECK ((state = ANY (ARRAY['PENDING'::text, 'PUBLISHED'::text, 'CONFLICT'::text, 'FAILED'::text]))),
    CONSTRAINT ck_admin_environment_promotions_verify_status CHECK (((verify_status IS NULL) OR (verify_status = ANY (ARRAY['PASSED'::text, 'FAILED'::text])))),
    CONSTRAINT ck_admin_environment_promotions_version CHECK ((draft_version > 0))
);


--
-- Name: idempotency_records; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.idempotency_records (
    id text NOT NULL,
    actor_id text NOT NULL,
    operation text NOT NULL,
    idempotency_key text NOT NULL,
    request_hash text NOT NULL,
    state text NOT NULL,
    status_code integer,
    response_body jsonb,
    resource_type text,
    resource_id text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT ck_admin_idempotency_records_completion CHECK ((((state = 'IN_PROGRESS'::text) AND (status_code IS NULL) AND (response_body IS NULL) AND (completed_at IS NULL)) OR ((state = 'COMPLETED'::text) AND (status_code IS NOT NULL) AND (response_body IS NOT NULL) AND (completed_at IS NOT NULL)))),
    CONSTRAINT ck_admin_idempotency_records_id_length CHECK (((char_length(id) >= 1) AND (char_length(id) <= 128))),
    CONSTRAINT ck_admin_idempotency_records_key_length CHECK (((char_length(idempotency_key) >= 1) AND (char_length(idempotency_key) <= 200))),
    CONSTRAINT ck_admin_idempotency_records_operation_length CHECK (((char_length(operation) >= 1) AND (char_length(operation) <= 128))),
    CONSTRAINT ck_admin_idempotency_records_request_hash CHECK ((request_hash ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_admin_idempotency_records_resource_length CHECK ((((resource_type IS NULL) = (resource_id IS NULL)) AND ((resource_type IS NULL) OR (((char_length(resource_type) >= 1) AND (char_length(resource_type) <= 128)) AND ((char_length(resource_id) >= 1) AND (char_length(resource_id) <= 128)))))),
    CONSTRAINT ck_admin_idempotency_records_state CHECK ((state = ANY (ARRAY['IN_PROGRESS'::text, 'COMPLETED'::text]))),
    CONSTRAINT ck_admin_idempotency_records_status_code CHECK (((status_code IS NULL) OR ((status_code >= 100) AND (status_code <= 599))))
);


--
-- Name: principals; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.principals (
    actor_id text NOT NULL,
    status text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_admin_principals_actor_id_length CHECK (((char_length(actor_id) >= 1) AND (char_length(actor_id) <= 128))),
    CONSTRAINT ck_admin_principals_status CHECK ((status = ANY (ARRAY['ACTIVE'::text, 'INACTIVE'::text])))
);


--
-- Name: role_bindings; Type: TABLE; Schema: admin; Owner: -
--

CREATE TABLE admin.role_bindings (
    id text NOT NULL,
    actor_id text NOT NULL,
    role text NOT NULL,
    granted_by text NOT NULL,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_by text,
    revoked_at timestamp with time zone,
    CONSTRAINT ck_admin_role_bindings_id_length CHECK (((char_length(id) >= 1) AND (char_length(id) <= 128))),
    CONSTRAINT ck_admin_role_bindings_revocation CHECK (((revoked_by IS NULL) = (revoked_at IS NULL))),
    CONSTRAINT ck_admin_role_bindings_role CHECK ((role = ANY (ARRAY['AUTHOR'::text, 'REVIEWER'::text, 'PROMOTER'::text, 'PRODUCTION_PUBLISHER'::text, 'OWNER'::text])))
);


--
-- Name: chapter_versions; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.chapter_versions (
    id bigint NOT NULL,
    chapter_uid uuid NOT NULL,
    revision text NOT NULL,
    source_chapter_revision text NOT NULL,
    slug text,
    number integer NOT NULL,
    title text NOT NULL,
    goal text NOT NULL,
    turn_limit integer,
    entry_stage text NOT NULL,
    kernel_ready boolean NOT NULL,
    payload jsonb NOT NULL,
    payload_hash text NOT NULL,
    CONSTRAINT ck_content_chapter_versions_payload_hash CHECK ((payload_hash ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: chapter_versions_id_seq; Type: SEQUENCE; Schema: content; Owner: -
--

ALTER TABLE content.chapter_versions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME content.chapter_versions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: chapters; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.chapters (
    chapter_uid uuid NOT NULL,
    character_uid uuid NOT NULL
);


--
-- Name: character_versions; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.character_versions (
    id bigint NOT NULL,
    character_uid uuid NOT NULL,
    revision text NOT NULL,
    slug text,
    name text NOT NULL,
    tagline text NOT NULL,
    display_order integer NOT NULL,
    persona jsonb NOT NULL,
    payload_hash text NOT NULL,
    CONSTRAINT ck_content_character_versions_payload_hash CHECK ((payload_hash ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: character_versions_id_seq; Type: SEQUENCE; Schema: content; Owner: -
--

ALTER TABLE content.character_versions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME content.character_versions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: characters; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.characters (
    character_uid uuid NOT NULL
);


--
-- Name: content_release_head; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.content_release_head (
    singleton smallint DEFAULT 1 NOT NULL,
    release_id text NOT NULL,
    CONSTRAINT ck_content_release_head_singleton CHECK ((singleton = 1))
);


--
-- Name: content_releases; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.content_releases (
    id text NOT NULL,
    previous_release_id text,
    source_commit text,
    manifest_hash text NOT NULL,
    published_by text,
    published_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_content_releases_manifest_hash CHECK ((manifest_hash ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: generation_profile_versions; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.generation_profile_versions (
    id bigint NOT NULL,
    revision text NOT NULL,
    payload jsonb NOT NULL,
    payload_hash text NOT NULL,
    CONSTRAINT ck_content_generation_profile_versions_payload_hash CHECK ((payload_hash ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: generation_profile_versions_id_seq; Type: SEQUENCE; Schema: content; Owner: -
--

ALTER TABLE content.generation_profile_versions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME content.generation_profile_versions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: release_chapters; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.release_chapters (
    release_id text NOT NULL,
    character_uid uuid NOT NULL,
    chapter_uid uuid NOT NULL,
    chapter_version_id bigint NOT NULL,
    generation_profile_version_id bigint NOT NULL,
    number integer NOT NULL
);


--
-- Name: release_characters; Type: TABLE; Schema: content; Owner: -
--

CREATE TABLE content.release_characters (
    release_id text NOT NULL,
    character_uid uuid NOT NULL,
    character_version_id bigint NOT NULL,
    display_order integer NOT NULL
);


--
-- Name: assessment_admission_credits; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_admission_credits (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    user_id text NOT NULL,
    reservation_id text NOT NULL,
    generation_job_id text,
    generation_attempt integer,
    state text NOT NULL,
    release_reason text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    policy_version bigint,
    accounted boolean,
    CONSTRAINT assessment_admission_credits_state_check CHECK ((state = ANY (ARRAY['RESERVED'::text, 'ASSESSMENT'::text, 'RELEASED'::text]))),
    CONSTRAINT assessment_admission_credits_turn_no_check CHECK ((turn_no > 0))
);


--
-- Name: assessment_admission_policy; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_admission_policy (
    id integer NOT NULL,
    mode text DEFAULT 'shadow'::text NOT NULL,
    global_limit integer DEFAULT 200 NOT NULL,
    member_limit integer DEFAULT 10 NOT NULL,
    enforce_members jsonb DEFAULT '[]'::jsonb NOT NULL,
    version integer DEFAULT 0 NOT NULL,
    shadow_rejected bigint DEFAULT 0 NOT NULL,
    CONSTRAINT assessment_admission_policy_check CHECK (((member_limit > 0) AND (member_limit <= global_limit))),
    CONSTRAINT assessment_admission_policy_check1 CHECK (((mode <> 'enforce'::text) OR (jsonb_array_length(enforce_members) > 0))),
    CONSTRAINT assessment_admission_policy_enforce_members_check CHECK ((jsonb_typeof(enforce_members) = 'array'::text)),
    CONSTRAINT assessment_admission_policy_global_limit_check CHECK ((global_limit > 0)),
    CONSTRAINT assessment_admission_policy_id_check CHECK ((id = 1)),
    CONSTRAINT assessment_admission_policy_mode_check CHECK ((mode = ANY (ARRAY['off'::text, 'shadow'::text, 'enforce'::text])))
);


--
-- Name: assessment_admission_policy_audit; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_admission_policy_audit (
    version integer NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    policy jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: assessment_jobs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_jobs (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    status text DEFAULT 'PENDING'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claim_version integer DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone,
    lease_expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    retry_started_at timestamp with time zone,
    last_failure_kind text,
    input_fingerprint text,
    last_failure_retryable boolean,
    CONSTRAINT ck_assessment_jobs_status CHECK ((status = ANY (ARRAY['PENDING'::text, 'RUNNING'::text, 'DONE'::text, 'FAILED'::text])))
);


--
-- Name: assessment_projection_jobs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_projection_jobs (
    run_id text NOT NULL,
    requested_version bigint DEFAULT 0 NOT NULL,
    processed_version bigint DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_assessment_projection_versions CHECK (((processed_version >= 0) AND (requested_version >= processed_version)))
);


--
-- Name: assessment_recovery_audit; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_recovery_audit (
    recovery_id text NOT NULL,
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    user_id text NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    expected_claim_version integer NOT NULL,
    prior_attempts integer NOT NULL,
    prior_failure_kind text,
    action text NOT NULL,
    input_fingerprint text NOT NULL,
    created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    CONSTRAINT ck_assessment_recovery_action CHECK ((action = ANY (ARRAY['REQUEUE_INFERENCE'::text, 'PROJECT_SAVED_RESULT'::text]))),
    CONSTRAINT ck_assessment_recovery_attempt CHECK (((expected_claim_version > 0) AND (prior_attempts >= 0))),
    CONSTRAINT ck_assessment_recovery_attribution CHECK (((length(btrim(actor)) > 0) AND (length(btrim(reason)) > 0))),
    CONSTRAINT ck_assessment_recovery_fingerprint CHECK ((input_fingerprint ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: assessment_results; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.assessment_results (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    assessor_version text NOT NULL,
    payload jsonb NOT NULL,
    relationship_rule_set_version text NOT NULL,
    input_fingerprint text NOT NULL,
    release_id text NOT NULL,
    character_version_id bigint NOT NULL,
    chapter_version_id bigint NOT NULL,
    generation_profile_version_id bigint NOT NULL,
    accepted_claim_version integer NOT NULL,
    accepted_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_assessment_results_claim_version CHECK ((accepted_claim_version > 0)),
    CONSTRAINT ck_assessment_results_fingerprint CHECK ((input_fingerprint ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ck_assessment_results_turn_no CHECK ((turn_no > 0))
);


--
-- Name: capacity_counters; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.capacity_counters (
    scope text NOT NULL,
    used bigint DEFAULT '0'::bigint NOT NULL,
    hard_limit bigint NOT NULL,
    version bigint DEFAULT '1'::bigint NOT NULL,
    CONSTRAINT capacity_counters_check CHECK (((used >= 0) AND (hard_limit >= 0)))
);


--
-- Name: capacity_reservations; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.capacity_reservations (
    reservation_id text NOT NULL,
    scope text NOT NULL,
    identity text NOT NULL,
    member_id text,
    state text NOT NULL,
    policy_version bigint NOT NULL
);


--
-- Name: chapter_run_aggregate; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.chapter_run_aggregate (
    run_id text NOT NULL,
    familiarity smallint NOT NULL,
    trust smallint NOT NULL,
    comfort smallint NOT NULL,
    attraction smallint NOT NULL,
    meaningful_count integer DEFAULT 0 NOT NULL,
    distinct_positive_reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    flags jsonb DEFAULT '[]'::jsonb NOT NULL,
    blockers jsonb DEFAULT '[]'::jsonb NOT NULL,
    recent_turn_reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    assessed_through_turn integer DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: chapter_runs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.chapter_runs (
    id text NOT NULL,
    content_release_id text NOT NULL,
    chapter_uid uuid NOT NULL,
    meeting_context text,
    voice_id text,
    user_display_name text,
    status text DEFAULT 'ACTIVE'::text NOT NULL,
    current_turn_no integer DEFAULT 0 NOT NULL,
    assessed_through_turn integer DEFAULT 0 NOT NULL,
    opening_dialogue text,
    state_version integer DEFAULT 0 NOT NULL,
    carryover_from_run_id text,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    background text,
    user_id text NOT NULL,
    character_uid uuid NOT NULL,
    control_version bigint,
    CONSTRAINT ck_chapter_runs_status CHECK ((status = ANY (ARRAY['ACTIVE'::text, 'RESOLVING'::text, 'COMPLETED'::text, 'ABANDONED'::text])))
);


--
-- Name: dialogue_turns; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.dialogue_turns (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    route text NOT NULL,
    user_message text NOT NULL,
    character_dialogue text NOT NULL,
    emotion text,
    beat_variant text,
    beat_id text,
    beat_candidate_id text,
    client_message_id text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_dialogue_turns_route CHECK ((route = ANY (ARRAY['NORMAL'::text, 'FINAL'::text])))
);


--
-- Name: final_proposals; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.final_proposals (
    run_id text NOT NULL,
    proposal_turn_no integer NOT NULL,
    user_message text NOT NULL,
    router_evidence text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: generation_events; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.generation_events (
    event_id bigint NOT NULL,
    job_id text NOT NULL,
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: generation_events_event_id_seq; Type: SEQUENCE; Schema: runtime; Owner: -
--

ALTER TABLE runtime.generation_events ALTER COLUMN event_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME runtime.generation_events_event_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: generation_jobs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.generation_jobs (
    job_id text NOT NULL,
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    client_message_id text NOT NULL,
    user_text text NOT NULL,
    context_ref text,
    preset_id text,
    tts_client_id text,
    committed_turn_no integer,
    committed_segments jsonb,
    status text DEFAULT 'PENDING'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    execution_mode text DEFAULT 'worker'::text NOT NULL,
    last_error_code text,
    last_error_retryable boolean,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    lease_expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_generation_jobs_execution_mode CHECK ((execution_mode = ANY (ARRAY['worker'::text, 'inline'::text]))),
    CONSTRAINT ck_generation_jobs_status CHECK ((status = ANY (ARRAY['PENDING'::text, 'GENERATING_TEXT'::text, 'TEXT_COMMITTED'::text, 'PREPARING_TURN_OUTPUT'::text, 'READY'::text, 'FAILED'::text])))
);


--
-- Name: lifecycle_commands; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.lifecycle_commands (
    operation_id text NOT NULL,
    run_id text NOT NULL,
    user_id text NOT NULL,
    character_uid uuid NOT NULL,
    chapter_uid uuid NOT NULL,
    command_kind text NOT NULL,
    client_action_id text NOT NULL,
    request_fingerprint text NOT NULL,
    state text DEFAULT 'PENDING'::text NOT NULL,
    cutoff_turn integer,
    result_payload jsonb,
    result_version integer DEFAULT 1 NOT NULL,
    result_digest text,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    claim_until timestamp with time zone,
    attempt_count integer DEFAULT 0 NOT NULL,
    failure_count integer DEFAULT 0 NOT NULL,
    last_error_code text,
    completion_claim_token uuid,
    completion_claim_until timestamp with time zone,
    acked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    capacity_reservation_id text,
    CONSTRAINT ck_lifecycle_commands_kind CHECK ((command_kind = ANY (ARRAY['FINALIZE'::text, 'CLOSE_WITHOUT_SETTLEMENT'::text]))),
    CONSTRAINT ck_lifecycle_commands_result_payload_size CHECK (((result_payload IS NULL) OR (octet_length((result_payload)::text) <= 16384))),
    CONSTRAINT ck_lifecycle_commands_state CHECK ((state = ANY (ARRAY['PENDING'::text, 'WAITING_ASSESSMENT'::text, 'SUCCEEDED'::text, 'FAILED'::text])))
);


--
-- Name: objective_events; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.objective_events (
    run_id text NOT NULL,
    seq integer NOT NULL,
    event_type text NOT NULL,
    payload jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: presentation_jobs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.presentation_jobs (
    job_id text NOT NULL,
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    generation_attempt integer NOT NULL,
    tts_client_id text,
    preset_id text,
    status text DEFAULT 'PENDING'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claim_version integer DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone,
    lease_expires_at timestamp with time zone,
    last_error_code text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_presentation_jobs_status CHECK ((status = ANY (ARRAY['PENDING'::text, 'RUNNING'::text, 'DONE'::text, 'FAILED'::text])))
);


--
-- Name: relationship_events; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.relationship_events (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    seq integer NOT NULL,
    kind text NOT NULL,
    axis text,
    delta smallint,
    reason text,
    evidence text,
    payload jsonb,
    CONSTRAINT ck_relationship_events_axis CHECK ((axis = ANY (ARRAY['FAMILIARITY'::text, 'TRUST'::text, 'COMFORT'::text, 'ATTRACTION'::text]))),
    CONSTRAINT ck_relationship_events_kind CHECK ((kind = ANY (ARRAY['IMPACT'::text, 'FLAG'::text, 'BLOCKER'::text, 'TURN'::text])))
);


--
-- Name: run_content_snapshots; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.run_content_snapshots (
    run_id text NOT NULL,
    release_id text NOT NULL,
    character_uid uuid NOT NULL,
    chapter_uid uuid NOT NULL,
    character_version_id bigint NOT NULL,
    chapter_version_id bigint NOT NULL,
    generation_profile_version_id bigint NOT NULL
);


--
-- Name: run_event_tombstones; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.run_event_tombstones (
    event_id text NOT NULL,
    claim_token text NOT NULL,
    schema_version integer NOT NULL,
    digest text NOT NULL,
    acked_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: run_events; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.run_events (
    event_id text NOT NULL,
    run_id text NOT NULL,
    event_kind text NOT NULL,
    state_version bigint NOT NULL,
    payload jsonb NOT NULL,
    digest text NOT NULL,
    payload_bytes integer NOT NULL,
    reservation_id text NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token text,
    claimed_once boolean DEFAULT false NOT NULL,
    claim_until timestamp with time zone,
    CONSTRAINT run_events_payload_bytes_check CHECK (((payload_bytes >= 1) AND (payload_bytes <= 16384)))
);


--
-- Name: run_state_channels; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.run_state_channels (
    run_id text NOT NULL,
    slot_one text NOT NULL,
    slot_two text NOT NULL,
    published_version bigint
);


--
-- Name: run_state_producers; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.run_state_producers (
    run_id text NOT NULL,
    producer_key text NOT NULL,
    kind text NOT NULL,
    turn_no integer
);


--
-- Name: session_heads; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.session_heads (
    user_id text NOT NULL,
    character_uid uuid NOT NULL,
    active_run_id text,
    lineage_tail_id text,
    version bigint NOT NULL,
    CONSTRAINT ck_session_heads_version CHECK ((version > 0))
);


--
-- Name: session_run_aliases; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.session_run_aliases (
    requested_run_id text NOT NULL,
    run_id text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: settlements; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.settlements (
    run_id text NOT NULL,
    outcome text NOT NULL,
    character_act text NOT NULL,
    failure_reason text,
    axes_snapshot jsonb NOT NULL,
    decision_digest text NOT NULL,
    rules_version text NOT NULL,
    metrics_version text NOT NULL,
    payload jsonb NOT NULL,
    settled_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_settlements_outcome CHECK ((outcome = ANY (ARRAY['PASS'::text, 'FAIL'::text])))
);


--
-- Name: terminal_delivery_jobs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.terminal_delivery_jobs (
    event_id bigint NOT NULL,
    job_id text NOT NULL,
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    user_id text NOT NULL,
    client_message_id text NOT NULL,
    event_type text NOT NULL,
    generation_attempt integer NOT NULL,
    execution_mode text NOT NULL,
    payload jsonb NOT NULL,
    status text DEFAULT 'PENDING'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claim_version integer DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone,
    lease_expires_at timestamp with time zone,
    last_error_code text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    last_http_status integer,
    CONSTRAINT ck_terminal_delivery_jobs_event_type CHECK ((event_type = ANY (ARRAY['output_ready'::text, 'failed'::text]))),
    CONSTRAINT ck_terminal_delivery_jobs_last_http_status CHECK (((last_http_status IS NULL) OR ((last_http_status >= 100) AND (last_http_status <= 599)))),
    CONSTRAINT ck_terminal_delivery_jobs_status CHECK ((status = ANY (ARRAY['PENDING'::text, 'RUNNING'::text, 'DONE'::text, 'FAILED'::text, 'DEAD'::text])))
);


--
-- Name: topic_events; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.topic_events (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    seq integer NOT NULL,
    event_type text NOT NULL,
    evidence text NOT NULL,
    payload jsonb NOT NULL
);


--
-- Name: turn_assessments; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.turn_assessments (
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    assessor_version text NOT NULL,
    payload jsonb NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: turn_outputs; Type: TABLE; Schema: runtime; Owner: -
--

CREATE TABLE runtime.turn_outputs (
    turn_output_id text NOT NULL,
    job_id text NOT NULL,
    run_id text NOT NULL,
    turn_no integer NOT NULL,
    segments jsonb NOT NULL,
    audio_refs jsonb NOT NULL,
    preset_ref text,
    video_ref text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: audit_events audit_events_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);


--
-- Name: authoring_projects authoring_projects_character_uid_key; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_projects
    ADD CONSTRAINT authoring_projects_character_uid_key UNIQUE (character_uid);


--
-- Name: authoring_projects authoring_projects_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_projects
    ADD CONSTRAINT authoring_projects_pkey PRIMARY KEY (id);


--
-- Name: authoring_projects authoring_projects_platform_character_id_key; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_projects
    ADD CONSTRAINT authoring_projects_platform_character_id_key UNIQUE (platform_character_id);


--
-- Name: authoring_revision_documents authoring_revision_documents_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revision_documents
    ADD CONSTRAINT authoring_revision_documents_pkey PRIMARY KEY (id);


--
-- Name: authoring_revisions authoring_revisions_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revisions
    ADD CONSTRAINT authoring_revisions_pkey PRIMARY KEY (id);


--
-- Name: content_drafts content_drafts_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.content_drafts
    ADD CONSTRAINT content_drafts_pkey PRIMARY KEY (id);


--
-- Name: draft_evidence draft_evidence_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_evidence
    ADD CONSTRAINT draft_evidence_pkey PRIMARY KEY (id);


--
-- Name: draft_reviews draft_reviews_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_reviews
    ADD CONSTRAINT draft_reviews_pkey PRIMARY KEY (id);


--
-- Name: environment_promotions environment_promotions_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.environment_promotions
    ADD CONSTRAINT environment_promotions_pkey PRIMARY KEY (id);


--
-- Name: idempotency_records idempotency_records_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.idempotency_records
    ADD CONSTRAINT idempotency_records_pkey PRIMARY KEY (id);


--
-- Name: authoring_documents pk_admin_authoring_documents; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_documents
    ADD CONSTRAINT pk_admin_authoring_documents PRIMARY KEY (project_id, document_type, document_key);


--
-- Name: principals principals_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.principals
    ADD CONSTRAINT principals_pkey PRIMARY KEY (actor_id);


--
-- Name: role_bindings role_bindings_pkey; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.role_bindings
    ADD CONSTRAINT role_bindings_pkey PRIMARY KEY (id);


--
-- Name: authoring_revisions uq_admin_authoring_revisions_number; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revisions
    ADD CONSTRAINT uq_admin_authoring_revisions_number UNIQUE (project_id, revision_number);


--
-- Name: draft_evidence uq_admin_draft_evidence_digest; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_evidence
    ADD CONSTRAINT uq_admin_draft_evidence_digest UNIQUE (draft_id, content_sha256);


--
-- Name: draft_reviews uq_admin_draft_reviews_version; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_reviews
    ADD CONSTRAINT uq_admin_draft_reviews_version UNIQUE (draft_id, draft_version);


--
-- Name: idempotency_records uq_admin_idempotency_records_scope; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.idempotency_records
    ADD CONSTRAINT uq_admin_idempotency_records_scope UNIQUE (actor_id, operation, idempotency_key);


--
-- Name: authoring_revision_documents uq_admin_revision_documents_key; Type: CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revision_documents
    ADD CONSTRAINT uq_admin_revision_documents_key UNIQUE (revision_id, document_type, document_key);


--
-- Name: chapter_versions pk_content_chapter_versions; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapter_versions
    ADD CONSTRAINT pk_content_chapter_versions PRIMARY KEY (id);


--
-- Name: chapters pk_content_chapters; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapters
    ADD CONSTRAINT pk_content_chapters PRIMARY KEY (chapter_uid);


--
-- Name: character_versions pk_content_character_versions; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.character_versions
    ADD CONSTRAINT pk_content_character_versions PRIMARY KEY (id);


--
-- Name: characters pk_content_characters; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.characters
    ADD CONSTRAINT pk_content_characters PRIMARY KEY (character_uid);


--
-- Name: content_release_head pk_content_content_release_head; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.content_release_head
    ADD CONSTRAINT pk_content_content_release_head PRIMARY KEY (singleton);


--
-- Name: content_releases pk_content_content_releases; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.content_releases
    ADD CONSTRAINT pk_content_content_releases PRIMARY KEY (id);


--
-- Name: generation_profile_versions pk_content_generation_profile_versions; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.generation_profile_versions
    ADD CONSTRAINT pk_content_generation_profile_versions PRIMARY KEY (id);


--
-- Name: release_chapters pk_content_release_chapters; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_chapters
    ADD CONSTRAINT pk_content_release_chapters PRIMARY KEY (release_id, character_uid, chapter_uid);


--
-- Name: release_characters pk_content_release_characters; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_characters
    ADD CONSTRAINT pk_content_release_characters PRIMARY KEY (release_id, character_uid);


--
-- Name: chapter_versions uq_chapter_versions_owner_revision; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapter_versions
    ADD CONSTRAINT uq_chapter_versions_owner_revision UNIQUE (chapter_uid, revision);


--
-- Name: chapter_versions uq_chapter_versions_release_projection; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapter_versions
    ADD CONSTRAINT uq_chapter_versions_release_projection UNIQUE (id, chapter_uid, number);


--
-- Name: character_versions uq_character_versions_owner_revision; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.character_versions
    ADD CONSTRAINT uq_character_versions_owner_revision UNIQUE (character_uid, revision);


--
-- Name: character_versions uq_character_versions_release_projection; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.character_versions
    ADD CONSTRAINT uq_character_versions_release_projection UNIQUE (id, character_uid, display_order);


--
-- Name: chapters uq_content_chapters_owner_projection; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapters
    ADD CONSTRAINT uq_content_chapters_owner_projection UNIQUE (chapter_uid, character_uid);


--
-- Name: generation_profile_versions uq_generation_profile_versions_revision; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.generation_profile_versions
    ADD CONSTRAINT uq_generation_profile_versions_revision UNIQUE (revision);


--
-- Name: release_chapters uq_release_chapters_snapshot_target; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_chapters
    ADD CONSTRAINT uq_release_chapters_snapshot_target UNIQUE (release_id, character_uid, chapter_uid, chapter_version_id, generation_profile_version_id);


--
-- Name: release_characters uq_release_characters_snapshot_target; Type: CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_characters
    ADD CONSTRAINT uq_release_characters_snapshot_target UNIQUE (release_id, character_uid, character_version_id);


--
-- Name: assessment_admission_credits assessment_admission_credits_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_admission_credits
    ADD CONSTRAINT assessment_admission_credits_pkey PRIMARY KEY (run_id, turn_no);


--
-- Name: assessment_admission_policy_audit assessment_admission_policy_audit_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_admission_policy_audit
    ADD CONSTRAINT assessment_admission_policy_audit_pkey PRIMARY KEY (version);


--
-- Name: assessment_admission_policy assessment_admission_policy_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_admission_policy
    ADD CONSTRAINT assessment_admission_policy_pkey PRIMARY KEY (id);


--
-- Name: assessment_jobs assessment_jobs_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_jobs
    ADD CONSTRAINT assessment_jobs_pkey PRIMARY KEY (run_id, turn_no);


--
-- Name: assessment_recovery_audit assessment_recovery_audit_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_recovery_audit
    ADD CONSTRAINT assessment_recovery_audit_pkey PRIMARY KEY (recovery_id);


--
-- Name: capacity_counters capacity_counters_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.capacity_counters
    ADD CONSTRAINT capacity_counters_pkey PRIMARY KEY (scope);


--
-- Name: capacity_reservations capacity_reservations_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.capacity_reservations
    ADD CONSTRAINT capacity_reservations_pkey PRIMARY KEY (reservation_id);


--
-- Name: capacity_reservations capacity_reservations_scope_identity_key; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.capacity_reservations
    ADD CONSTRAINT capacity_reservations_scope_identity_key UNIQUE (scope, identity);


--
-- Name: chapter_run_aggregate chapter_run_aggregate_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.chapter_run_aggregate
    ADD CONSTRAINT chapter_run_aggregate_pkey PRIMARY KEY (run_id);


--
-- Name: chapter_runs chapter_runs_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.chapter_runs
    ADD CONSTRAINT chapter_runs_pkey PRIMARY KEY (id);


--
-- Name: dialogue_turns dialogue_turns_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.dialogue_turns
    ADD CONSTRAINT dialogue_turns_pkey PRIMARY KEY (run_id, turn_no);


--
-- Name: final_proposals final_proposals_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.final_proposals
    ADD CONSTRAINT final_proposals_pkey PRIMARY KEY (run_id);


--
-- Name: generation_events generation_events_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.generation_events
    ADD CONSTRAINT generation_events_pkey PRIMARY KEY (event_id);


--
-- Name: generation_jobs generation_jobs_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.generation_jobs
    ADD CONSTRAINT generation_jobs_pkey PRIMARY KEY (job_id);


--
-- Name: lifecycle_commands lifecycle_commands_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.lifecycle_commands
    ADD CONSTRAINT lifecycle_commands_pkey PRIMARY KEY (operation_id);


--
-- Name: objective_events objective_events_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.objective_events
    ADD CONSTRAINT objective_events_pkey PRIMARY KEY (run_id, seq);


--
-- Name: assessment_projection_jobs pk_assessment_projection_jobs; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_projection_jobs
    ADD CONSTRAINT pk_assessment_projection_jobs PRIMARY KEY (run_id);


--
-- Name: assessment_results pk_assessment_results; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_results
    ADD CONSTRAINT pk_assessment_results PRIMARY KEY (run_id, turn_no, assessor_version);


--
-- Name: run_content_snapshots pk_runtime_run_content_snapshots; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_content_snapshots
    ADD CONSTRAINT pk_runtime_run_content_snapshots PRIMARY KEY (run_id);


--
-- Name: presentation_jobs presentation_jobs_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.presentation_jobs
    ADD CONSTRAINT presentation_jobs_pkey PRIMARY KEY (job_id);


--
-- Name: relationship_events relationship_events_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.relationship_events
    ADD CONSTRAINT relationship_events_pkey PRIMARY KEY (run_id, turn_no, seq);


--
-- Name: run_event_tombstones run_event_tombstones_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_event_tombstones
    ADD CONSTRAINT run_event_tombstones_pkey PRIMARY KEY (event_id);


--
-- Name: run_events run_events_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_events
    ADD CONSTRAINT run_events_pkey PRIMARY KEY (event_id);


--
-- Name: run_events run_events_reservation_id_key; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_events
    ADD CONSTRAINT run_events_reservation_id_key UNIQUE (reservation_id);


--
-- Name: run_state_channels run_state_channels_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_channels
    ADD CONSTRAINT run_state_channels_pkey PRIMARY KEY (run_id);


--
-- Name: run_state_channels run_state_channels_slot_one_key; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_channels
    ADD CONSTRAINT run_state_channels_slot_one_key UNIQUE (slot_one);


--
-- Name: run_state_channels run_state_channels_slot_two_key; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_channels
    ADD CONSTRAINT run_state_channels_slot_two_key UNIQUE (slot_two);


--
-- Name: run_state_producers run_state_producers_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_producers
    ADD CONSTRAINT run_state_producers_pkey PRIMARY KEY (run_id, producer_key);


--
-- Name: session_heads session_heads_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.session_heads
    ADD CONSTRAINT session_heads_pkey PRIMARY KEY (user_id, character_uid);


--
-- Name: session_run_aliases session_run_aliases_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.session_run_aliases
    ADD CONSTRAINT session_run_aliases_pkey PRIMARY KEY (requested_run_id);


--
-- Name: settlements settlements_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.settlements
    ADD CONSTRAINT settlements_pkey PRIMARY KEY (run_id);


--
-- Name: terminal_delivery_jobs terminal_delivery_jobs_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.terminal_delivery_jobs
    ADD CONSTRAINT terminal_delivery_jobs_pkey PRIMARY KEY (event_id);


--
-- Name: topic_events topic_events_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.topic_events
    ADD CONSTRAINT topic_events_pkey PRIMARY KEY (run_id, turn_no, seq);


--
-- Name: turn_assessments turn_assessments_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_assessments
    ADD CONSTRAINT turn_assessments_pkey PRIMARY KEY (run_id, turn_no, assessor_version);


--
-- Name: turn_outputs turn_outputs_job_id_key; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_outputs
    ADD CONSTRAINT turn_outputs_job_id_key UNIQUE (job_id);


--
-- Name: turn_outputs turn_outputs_pkey; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_outputs
    ADD CONSTRAINT turn_outputs_pkey PRIMARY KEY (turn_output_id);


--
-- Name: chapter_runs uq_chapter_runs_id_release; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.chapter_runs
    ADD CONSTRAINT uq_chapter_runs_id_release UNIQUE (id, content_release_id);


--
-- Name: generation_jobs uq_generation_jobs_client_message; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.generation_jobs
    ADD CONSTRAINT uq_generation_jobs_client_message UNIQUE (run_id, client_message_id);


--
-- Name: lifecycle_commands uq_lifecycle_commands_run; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.lifecycle_commands
    ADD CONSTRAINT uq_lifecycle_commands_run UNIQUE (run_id);


--
-- Name: turn_outputs uq_turn_outputs_run_turn; Type: CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_outputs
    ADD CONSTRAINT uq_turn_outputs_run_turn UNIQUE (run_id, turn_no);


--
-- Name: idx_admin_audit_events_actor; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_audit_events_actor ON admin.audit_events USING btree (actor_id);


--
-- Name: idx_admin_audit_events_created; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_audit_events_created ON admin.audit_events USING btree (created_at DESC, id DESC);


--
-- Name: idx_admin_audit_events_target; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_audit_events_target ON admin.audit_events USING btree (target_type, target_id);


--
-- Name: idx_admin_content_drafts_created; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_content_drafts_created ON admin.content_drafts USING btree (created_at DESC, id DESC);


--
-- Name: idx_admin_draft_evidence_active; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_draft_evidence_active ON admin.draft_evidence USING btree (draft_id, scenario) WHERE (deleted_at IS NULL);


--
-- Name: idx_admin_environment_promotions_created; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_environment_promotions_created ON admin.environment_promotions USING btree (created_at DESC, id DESC);


--
-- Name: idx_admin_principals_created; Type: INDEX; Schema: admin; Owner: -
--

CREATE INDEX idx_admin_principals_created ON admin.principals USING btree (created_at DESC, actor_id DESC);


--
-- Name: uq_admin_role_bindings_active; Type: INDEX; Schema: admin; Owner: -
--

CREATE UNIQUE INDEX uq_admin_role_bindings_active ON admin.role_bindings USING btree (actor_id, role) WHERE (revoked_at IS NULL);


--
-- Name: idx_release_chapters_character; Type: INDEX; Schema: content; Owner: -
--

CREATE INDEX idx_release_chapters_character ON content.release_chapters USING btree (release_id, character_uid, number, chapter_uid);


--
-- Name: idx_release_characters_page; Type: INDEX; Schema: content; Owner: -
--

CREATE INDEX idx_release_characters_page ON content.release_characters USING btree (release_id, display_order, character_uid);


--
-- Name: idx_admission_active_member; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_admission_active_member ON runtime.assessment_admission_credits USING btree (user_id) WHERE (state <> 'RELEASED'::text);


--
-- Name: idx_assessment_jobs_sweep; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_assessment_jobs_sweep ON runtime.assessment_jobs USING btree (status, next_retry_at) WHERE (status <> 'DONE'::text);


--
-- Name: idx_assessment_projection_jobs_due; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_assessment_projection_jobs_due ON runtime.assessment_projection_jobs USING btree (next_retry_at, updated_at) WHERE (requested_version > processed_version);


--
-- Name: idx_assessment_recovery_run; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_assessment_recovery_run ON runtime.assessment_recovery_audit USING btree (run_id, turn_no, created_at);


--
-- Name: idx_chapter_runs_owner; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_chapter_runs_owner ON runtime.chapter_runs USING btree (user_id, character_uid, started_at DESC);


--
-- Name: idx_chapter_runs_predecessor_metadata; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_chapter_runs_predecessor_metadata ON runtime.chapter_runs USING btree (user_id, character_uid, chapter_uid, content_release_id, started_at, id);


--
-- Name: idx_generation_events_accepted_attempt; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_generation_events_accepted_attempt ON runtime.generation_events USING btree (job_id, ((payload ->> 'attempt'::text))) WHERE (event_type = 'accepted'::text);


--
-- Name: idx_generation_events_replay; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_generation_events_replay ON runtime.generation_events USING btree (run_id, event_id);


--
-- Name: idx_generation_events_terminal; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_generation_events_terminal ON runtime.generation_events USING btree (job_id, event_id DESC) WHERE (event_type = ANY (ARRAY['output_ready'::text, 'failed'::text]));


--
-- Name: idx_generation_events_terminal_attempt; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_generation_events_terminal_attempt ON runtime.generation_events USING btree (job_id, ((payload ->> 'attempt'::text))) WHERE (event_type = ANY (ARRAY['output_ready'::text, 'failed'::text]));


--
-- Name: idx_generation_jobs_claim; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_generation_jobs_claim ON runtime.generation_jobs USING btree (status, available_at, created_at, job_id) WHERE (execution_mode = 'worker'::text);


--
-- Name: idx_inline_generation_expired_lease; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_inline_generation_expired_lease ON runtime.generation_jobs USING btree (lease_expires_at, job_id) WHERE ((execution_mode = 'inline'::text) AND (status = ANY (ARRAY['GENERATING_TEXT'::text, 'TEXT_COMMITTED'::text, 'PREPARING_TURN_OUTPUT'::text])) AND (lease_expires_at IS NOT NULL));


--
-- Name: idx_lifecycle_commands_completion_claim; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_lifecycle_commands_completion_claim ON runtime.lifecycle_commands USING btree (available_at, completed_at, operation_id) WHERE ((state = 'SUCCEEDED'::text) AND (acked_at IS NULL));


--
-- Name: idx_lifecycle_commands_due; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_lifecycle_commands_due ON runtime.lifecycle_commands USING btree (available_at, operation_id) WHERE (state = ANY (ARRAY['PENDING'::text, 'WAITING_ASSESSMENT'::text]));


--
-- Name: idx_presentation_jobs_sweep; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_presentation_jobs_sweep ON runtime.presentation_jobs USING btree (status, next_retry_at, created_at) WHERE (status <> 'DONE'::text);


--
-- Name: idx_session_run_aliases_run; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_session_run_aliases_run ON runtime.session_run_aliases USING btree (run_id);


--
-- Name: idx_terminal_delivery_jobs_sweep; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_terminal_delivery_jobs_sweep ON runtime.terminal_delivery_jobs USING btree (status, next_retry_at, created_at) WHERE (status = ANY (ARRAY['PENDING'::text, 'RUNNING'::text, 'FAILED'::text]));


--
-- Name: idx_terminal_delivery_unresolved_lane; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX idx_terminal_delivery_unresolved_lane ON runtime.terminal_delivery_jobs USING btree (user_id, created_at, event_id) WHERE (status = ANY (ARRAY['PENDING'::text, 'RUNNING'::text, 'FAILED'::text]));


--
-- Name: ix_assessment_unaccounted; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX ix_assessment_unaccounted ON runtime.assessment_admission_credits USING btree (run_id, turn_no) WHERE ((state <> 'RELEASED'::text) AND (accounted IS NOT TRUE));


--
-- Name: ix_lifecycle_unaccounted; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX ix_lifecycle_unaccounted ON runtime.lifecycle_commands USING btree (operation_id) WHERE ((acked_at IS NULL) AND (capacity_reservation_id IS NULL));


--
-- Name: ix_run_events_due; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX ix_run_events_due ON runtime.run_events USING btree (available_at, event_id);


--
-- Name: ix_run_events_state; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX ix_run_events_state ON runtime.run_events USING btree (run_id, state_version) WHERE (event_kind = 'RUN_STATE'::text);


--
-- Name: ix_run_state_producers_turn; Type: INDEX; Schema: runtime; Owner: -
--

CREATE INDEX ix_run_state_producers_turn ON runtime.run_state_producers USING btree (run_id, kind, turn_no);


--
-- Name: uq_chapter_runs_open; Type: INDEX; Schema: runtime; Owner: -
--

CREATE UNIQUE INDEX uq_chapter_runs_open ON runtime.chapter_runs USING btree (user_id, character_uid) WHERE (status = ANY (ARRAY['ACTIVE'::text, 'RESOLVING'::text]));


--
-- Name: uq_dialogue_turns_client_msg; Type: INDEX; Schema: runtime; Owner: -
--

CREATE UNIQUE INDEX uq_dialogue_turns_client_msg ON runtime.dialogue_turns USING btree (run_id, client_message_id) WHERE (client_message_id IS NOT NULL);


--
-- Name: uq_generation_jobs_active_run; Type: INDEX; Schema: runtime; Owner: -
--

CREATE UNIQUE INDEX uq_generation_jobs_active_run ON runtime.generation_jobs USING btree (run_id) WHERE (status = ANY (ARRAY['PENDING'::text, 'GENERATING_TEXT'::text, 'TEXT_COMMITTED'::text, 'PREPARING_TURN_OUTPUT'::text]));


--
-- Name: uq_generation_jobs_opening_run; Type: INDEX; Schema: runtime; Owner: -
--

CREATE UNIQUE INDEX uq_generation_jobs_opening_run ON runtime.generation_jobs USING btree (run_id) WHERE (turn_no = 0);


--
-- Name: uq_terminal_delivery_running_user; Type: INDEX; Schema: runtime; Owner: -
--

CREATE UNIQUE INDEX uq_terminal_delivery_running_user ON runtime.terminal_delivery_jobs USING btree (user_id) WHERE (status = 'RUNNING'::text);


--
-- Name: lifecycle_commands advance_lifecycle_control_version; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER advance_lifecycle_control_version AFTER INSERT OR UPDATE ON runtime.lifecycle_commands FOR EACH ROW EXECUTE FUNCTION runtime.advance_lifecycle_control_version();


--
-- Name: chapter_runs advance_run_control_version; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER advance_run_control_version BEFORE UPDATE ON runtime.chapter_runs FOR EACH ROW EXECUTE FUNCTION runtime.advance_run_control_version();


--
-- Name: chapter_runs assessment_admission_release; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER assessment_admission_release AFTER UPDATE OF status, assessed_through_turn ON runtime.chapter_runs FOR EACH ROW EXECUTE FUNCTION runtime.release_assessment_admission();


--
-- Name: assessment_jobs assessment_admission_transfer; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER assessment_admission_transfer AFTER INSERT ON runtime.assessment_jobs FOR EACH ROW EXECUTE FUNCTION runtime.track_assessment_admission();


--
-- Name: assessment_admission_policy assessment_counter_policy; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER assessment_counter_policy AFTER INSERT OR UPDATE OF global_limit, member_limit, version ON runtime.assessment_admission_policy FOR EACH ROW EXECUTE FUNCTION runtime.sync_assessment_counter_policy();


--
-- Name: assessment_admission_credits assessment_credit_accounting; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER assessment_credit_accounting AFTER INSERT OR UPDATE OF state, accounted ON runtime.assessment_admission_credits FOR EACH ROW EXECUTE FUNCTION runtime.account_assessment_credit();


--
-- Name: assessment_admission_credits assessment_credit_mark; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER assessment_credit_mark BEFORE INSERT OR UPDATE OF state, accounted ON runtime.assessment_admission_credits FOR EACH ROW EXECUTE FUNCTION runtime.mark_assessment_credit_accounted();


--
-- Name: generation_jobs generation_assessment_admission; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER generation_assessment_admission AFTER INSERT OR UPDATE OF status, attempts ON runtime.generation_jobs FOR EACH ROW EXECUTE FUNCTION runtime.track_generation_admission();


--
-- Name: lifecycle_commands lifecycle_capacity; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE CONSTRAINT TRIGGER lifecycle_capacity AFTER INSERT OR UPDATE OF acked_at ON runtime.lifecycle_commands DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION runtime.settle_lifecycle_capacity();


--
-- Name: lifecycle_commands lifecycle_capacity_probe; Type: TRIGGER; Schema: runtime; Owner: -
--

CREATE TRIGGER lifecycle_capacity_probe BEFORE INSERT ON runtime.lifecycle_commands FOR EACH ROW EXECUTE FUNCTION runtime.probe_lifecycle_capacity();


--
-- Name: audit_events fk_admin_audit_events_actor_id_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.audit_events
    ADD CONSTRAINT fk_admin_audit_events_actor_id_principals FOREIGN KEY (actor_id) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: authoring_documents fk_admin_authoring_documents_project_id_projects; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_documents
    ADD CONSTRAINT fk_admin_authoring_documents_project_id_projects FOREIGN KEY (project_id) REFERENCES admin.authoring_projects(id) ON DELETE RESTRICT;


--
-- Name: authoring_projects fk_admin_authoring_projects_created_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_projects
    ADD CONSTRAINT fk_admin_authoring_projects_created_by_principals FOREIGN KEY (created_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: authoring_projects fk_admin_authoring_projects_latest_revision; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_projects
    ADD CONSTRAINT fk_admin_authoring_projects_latest_revision FOREIGN KEY (latest_revision_id) REFERENCES admin.authoring_revisions(id) ON DELETE RESTRICT;


--
-- Name: authoring_projects fk_admin_authoring_projects_updated_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_projects
    ADD CONSTRAINT fk_admin_authoring_projects_updated_by_principals FOREIGN KEY (updated_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: authoring_revisions fk_admin_authoring_revisions_created_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revisions
    ADD CONSTRAINT fk_admin_authoring_revisions_created_by_principals FOREIGN KEY (created_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: authoring_revisions fk_admin_authoring_revisions_previous_revision; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revisions
    ADD CONSTRAINT fk_admin_authoring_revisions_previous_revision FOREIGN KEY (previous_revision_id) REFERENCES admin.authoring_revisions(id) ON DELETE RESTRICT;


--
-- Name: authoring_revisions fk_admin_authoring_revisions_project_id_projects; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revisions
    ADD CONSTRAINT fk_admin_authoring_revisions_project_id_projects FOREIGN KEY (project_id) REFERENCES admin.authoring_projects(id) ON DELETE RESTRICT;


--
-- Name: content_drafts fk_admin_content_drafts_authoring_revision; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.content_drafts
    ADD CONSTRAINT fk_admin_content_drafts_authoring_revision FOREIGN KEY (authoring_revision_id) REFERENCES admin.authoring_revisions(id) ON DELETE RESTRICT;


--
-- Name: content_drafts fk_admin_content_drafts_created_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.content_drafts
    ADD CONSTRAINT fk_admin_content_drafts_created_by_principals FOREIGN KEY (created_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: content_drafts fk_admin_content_drafts_submitted_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.content_drafts
    ADD CONSTRAINT fk_admin_content_drafts_submitted_by_principals FOREIGN KEY (submitted_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: draft_evidence fk_admin_draft_evidence_authoring_revision; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_evidence
    ADD CONSTRAINT fk_admin_draft_evidence_authoring_revision FOREIGN KEY (authoring_revision_id) REFERENCES admin.authoring_revisions(id) ON DELETE RESTRICT;


--
-- Name: draft_evidence fk_admin_draft_evidence_created_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_evidence
    ADD CONSTRAINT fk_admin_draft_evidence_created_by_principals FOREIGN KEY (created_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: draft_evidence fk_admin_draft_evidence_deleted_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_evidence
    ADD CONSTRAINT fk_admin_draft_evidence_deleted_by_principals FOREIGN KEY (deleted_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: draft_evidence fk_admin_draft_evidence_draft_id_drafts; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_evidence
    ADD CONSTRAINT fk_admin_draft_evidence_draft_id_drafts FOREIGN KEY (draft_id) REFERENCES admin.content_drafts(id) ON DELETE RESTRICT;


--
-- Name: draft_reviews fk_admin_draft_reviews_actor_id_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_reviews
    ADD CONSTRAINT fk_admin_draft_reviews_actor_id_principals FOREIGN KEY (actor_id) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: draft_reviews fk_admin_draft_reviews_draft_id_content_drafts; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.draft_reviews
    ADD CONSTRAINT fk_admin_draft_reviews_draft_id_content_drafts FOREIGN KEY (draft_id) REFERENCES admin.content_drafts(id) ON DELETE RESTRICT;


--
-- Name: environment_promotions fk_admin_environment_promotions_actor_id_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.environment_promotions
    ADD CONSTRAINT fk_admin_environment_promotions_actor_id_principals FOREIGN KEY (actor_id) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: environment_promotions fk_admin_environment_promotions_authoring_revision; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.environment_promotions
    ADD CONSTRAINT fk_admin_environment_promotions_authoring_revision FOREIGN KEY (authoring_revision_id) REFERENCES admin.authoring_revisions(id) ON DELETE RESTRICT;


--
-- Name: environment_promotions fk_admin_environment_promotions_draft_id_content_drafts; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.environment_promotions
    ADD CONSTRAINT fk_admin_environment_promotions_draft_id_content_drafts FOREIGN KEY (draft_id) REFERENCES admin.content_drafts(id) ON DELETE RESTRICT;


--
-- Name: environment_promotions fk_admin_environment_promotions_review_id_draft_reviews; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.environment_promotions
    ADD CONSTRAINT fk_admin_environment_promotions_review_id_draft_reviews FOREIGN KEY (review_id) REFERENCES admin.draft_reviews(id) ON DELETE RESTRICT;


--
-- Name: idempotency_records fk_admin_idempotency_records_actor_id_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.idempotency_records
    ADD CONSTRAINT fk_admin_idempotency_records_actor_id_principals FOREIGN KEY (actor_id) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: authoring_revision_documents fk_admin_revision_documents_revision_id_revisions; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.authoring_revision_documents
    ADD CONSTRAINT fk_admin_revision_documents_revision_id_revisions FOREIGN KEY (revision_id) REFERENCES admin.authoring_revisions(id) ON DELETE RESTRICT;


--
-- Name: role_bindings fk_admin_role_bindings_actor_id_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.role_bindings
    ADD CONSTRAINT fk_admin_role_bindings_actor_id_principals FOREIGN KEY (actor_id) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: role_bindings fk_admin_role_bindings_granted_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.role_bindings
    ADD CONSTRAINT fk_admin_role_bindings_granted_by_principals FOREIGN KEY (granted_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: role_bindings fk_admin_role_bindings_revoked_by_principals; Type: FK CONSTRAINT; Schema: admin; Owner: -
--

ALTER TABLE ONLY admin.role_bindings
    ADD CONSTRAINT fk_admin_role_bindings_revoked_by_principals FOREIGN KEY (revoked_by) REFERENCES admin.principals(actor_id) ON DELETE RESTRICT;


--
-- Name: chapter_versions fk_content_chapter_versions_chapter; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapter_versions
    ADD CONSTRAINT fk_content_chapter_versions_chapter FOREIGN KEY (chapter_uid) REFERENCES content.chapters(chapter_uid) ON DELETE RESTRICT;


--
-- Name: chapters fk_content_chapters_character; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.chapters
    ADD CONSTRAINT fk_content_chapters_character FOREIGN KEY (character_uid) REFERENCES content.characters(character_uid) ON DELETE RESTRICT;


--
-- Name: character_versions fk_content_character_versions_character; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.character_versions
    ADD CONSTRAINT fk_content_character_versions_character FOREIGN KEY (character_uid) REFERENCES content.characters(character_uid) ON DELETE RESTRICT;


--
-- Name: release_chapters fk_content_release_chapters_chapter_owner; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_chapters
    ADD CONSTRAINT fk_content_release_chapters_chapter_owner FOREIGN KEY (chapter_uid, character_uid) REFERENCES content.chapters(chapter_uid, character_uid) ON DELETE RESTRICT;


--
-- Name: release_chapters fk_content_release_chapters_generation_profile_version; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_chapters
    ADD CONSTRAINT fk_content_release_chapters_generation_profile_version FOREIGN KEY (generation_profile_version_id) REFERENCES content.generation_profile_versions(id) ON DELETE RESTRICT;


--
-- Name: release_chapters fk_content_release_chapters_release_character; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_chapters
    ADD CONSTRAINT fk_content_release_chapters_release_character FOREIGN KEY (release_id, character_uid) REFERENCES content.release_characters(release_id, character_uid) ON DELETE RESTRICT;


--
-- Name: release_chapters fk_content_release_chapters_version_projection; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_chapters
    ADD CONSTRAINT fk_content_release_chapters_version_projection FOREIGN KEY (chapter_version_id, chapter_uid, number) REFERENCES content.chapter_versions(id, chapter_uid, number) ON DELETE RESTRICT;


--
-- Name: release_characters fk_content_release_characters_character; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_characters
    ADD CONSTRAINT fk_content_release_characters_character FOREIGN KEY (character_uid) REFERENCES content.characters(character_uid) ON DELETE RESTRICT;


--
-- Name: release_characters fk_content_release_characters_release; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_characters
    ADD CONSTRAINT fk_content_release_characters_release FOREIGN KEY (release_id) REFERENCES content.content_releases(id) ON DELETE RESTRICT;


--
-- Name: release_characters fk_content_release_characters_version_projection; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.release_characters
    ADD CONSTRAINT fk_content_release_characters_version_projection FOREIGN KEY (character_version_id, character_uid, display_order) REFERENCES content.character_versions(id, character_uid, display_order) ON DELETE RESTRICT;


--
-- Name: content_release_head fk_content_release_head_release; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.content_release_head
    ADD CONSTRAINT fk_content_release_head_release FOREIGN KEY (release_id) REFERENCES content.content_releases(id) ON DELETE RESTRICT;


--
-- Name: content_releases fk_content_releases_previous; Type: FK CONSTRAINT; Schema: content; Owner: -
--

ALTER TABLE ONLY content.content_releases
    ADD CONSTRAINT fk_content_releases_previous FOREIGN KEY (previous_release_id) REFERENCES content.content_releases(id) ON DELETE RESTRICT;


--
-- Name: assessment_admission_credits assessment_admission_credits_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_admission_credits
    ADD CONSTRAINT assessment_admission_credits_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id) ON DELETE CASCADE;


--
-- Name: assessment_jobs assessment_jobs_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_jobs
    ADD CONSTRAINT assessment_jobs_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: assessment_recovery_audit assessment_recovery_audit_run_id_turn_no_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_recovery_audit
    ADD CONSTRAINT assessment_recovery_audit_run_id_turn_no_fkey FOREIGN KEY (run_id, turn_no) REFERENCES runtime.assessment_jobs(run_id, turn_no);


--
-- Name: capacity_reservations capacity_reservations_scope_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.capacity_reservations
    ADD CONSTRAINT capacity_reservations_scope_fkey FOREIGN KEY (scope) REFERENCES runtime.capacity_counters(scope);


--
-- Name: chapter_run_aggregate chapter_run_aggregate_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.chapter_run_aggregate
    ADD CONSTRAINT chapter_run_aggregate_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: chapter_runs chapter_runs_carryover_from_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.chapter_runs
    ADD CONSTRAINT chapter_runs_carryover_from_run_id_fkey FOREIGN KEY (carryover_from_run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: dialogue_turns dialogue_turns_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.dialogue_turns
    ADD CONSTRAINT dialogue_turns_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: final_proposals final_proposals_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.final_proposals
    ADD CONSTRAINT final_proposals_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: assessment_projection_jobs fk_assessment_projection_jobs_run_id_chapter_runs; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_projection_jobs
    ADD CONSTRAINT fk_assessment_projection_jobs_run_id_chapter_runs FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: assessment_results fk_assessment_results_run_id_chapter_runs; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.assessment_results
    ADD CONSTRAINT fk_assessment_results_run_id_chapter_runs FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: lifecycle_commands fk_lifecycle_capacity; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.lifecycle_commands
    ADD CONSTRAINT fk_lifecycle_capacity FOREIGN KEY (capacity_reservation_id) REFERENCES runtime.capacity_reservations(reservation_id) DEFERRABLE INITIALLY DEFERRED;


--
-- Name: run_content_snapshots fk_run_content_snapshots_chapter_membership; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_content_snapshots
    ADD CONSTRAINT fk_run_content_snapshots_chapter_membership FOREIGN KEY (release_id, character_uid, chapter_uid, chapter_version_id, generation_profile_version_id) REFERENCES content.release_chapters(release_id, character_uid, chapter_uid, chapter_version_id, generation_profile_version_id) ON DELETE RESTRICT;


--
-- Name: run_content_snapshots fk_run_content_snapshots_character_membership; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_content_snapshots
    ADD CONSTRAINT fk_run_content_snapshots_character_membership FOREIGN KEY (release_id, character_uid, character_version_id) REFERENCES content.release_characters(release_id, character_uid, character_version_id) ON DELETE RESTRICT;


--
-- Name: run_content_snapshots fk_run_content_snapshots_run_release; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_content_snapshots
    ADD CONSTRAINT fk_run_content_snapshots_run_release FOREIGN KEY (run_id, release_id) REFERENCES runtime.chapter_runs(id, content_release_id) ON DELETE CASCADE;


--
-- Name: generation_events generation_events_job_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.generation_events
    ADD CONSTRAINT generation_events_job_id_fkey FOREIGN KEY (job_id) REFERENCES runtime.generation_jobs(job_id);


--
-- Name: generation_events generation_events_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.generation_events
    ADD CONSTRAINT generation_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: generation_jobs generation_jobs_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.generation_jobs
    ADD CONSTRAINT generation_jobs_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: lifecycle_commands lifecycle_commands_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.lifecycle_commands
    ADD CONSTRAINT lifecycle_commands_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: objective_events objective_events_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.objective_events
    ADD CONSTRAINT objective_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: presentation_jobs presentation_jobs_job_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.presentation_jobs
    ADD CONSTRAINT presentation_jobs_job_id_fkey FOREIGN KEY (job_id) REFERENCES runtime.generation_jobs(job_id);


--
-- Name: presentation_jobs presentation_jobs_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.presentation_jobs
    ADD CONSTRAINT presentation_jobs_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: relationship_events relationship_events_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.relationship_events
    ADD CONSTRAINT relationship_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: run_events run_events_reservation_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_events
    ADD CONSTRAINT run_events_reservation_id_fkey FOREIGN KEY (reservation_id) REFERENCES runtime.capacity_reservations(reservation_id);


--
-- Name: run_state_channels run_state_channels_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_channels
    ADD CONSTRAINT run_state_channels_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: run_state_channels run_state_channels_slot_one_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_channels
    ADD CONSTRAINT run_state_channels_slot_one_fkey FOREIGN KEY (slot_one) REFERENCES runtime.capacity_reservations(reservation_id);


--
-- Name: run_state_channels run_state_channels_slot_two_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_channels
    ADD CONSTRAINT run_state_channels_slot_two_fkey FOREIGN KEY (slot_two) REFERENCES runtime.capacity_reservations(reservation_id);


--
-- Name: run_state_producers run_state_producers_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.run_state_producers
    ADD CONSTRAINT run_state_producers_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.run_state_channels(run_id) ON DELETE CASCADE;


--
-- Name: session_heads session_heads_active_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.session_heads
    ADD CONSTRAINT session_heads_active_run_id_fkey FOREIGN KEY (active_run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: session_heads session_heads_lineage_tail_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.session_heads
    ADD CONSTRAINT session_heads_lineage_tail_id_fkey FOREIGN KEY (lineage_tail_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: session_run_aliases session_run_aliases_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.session_run_aliases
    ADD CONSTRAINT session_run_aliases_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id) ON DELETE RESTRICT;


--
-- Name: settlements settlements_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.settlements
    ADD CONSTRAINT settlements_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: terminal_delivery_jobs terminal_delivery_jobs_event_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.terminal_delivery_jobs
    ADD CONSTRAINT terminal_delivery_jobs_event_id_fkey FOREIGN KEY (event_id) REFERENCES runtime.generation_events(event_id);


--
-- Name: terminal_delivery_jobs terminal_delivery_jobs_job_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.terminal_delivery_jobs
    ADD CONSTRAINT terminal_delivery_jobs_job_id_fkey FOREIGN KEY (job_id) REFERENCES runtime.generation_jobs(job_id);


--
-- Name: terminal_delivery_jobs terminal_delivery_jobs_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.terminal_delivery_jobs
    ADD CONSTRAINT terminal_delivery_jobs_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: topic_events topic_events_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.topic_events
    ADD CONSTRAINT topic_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: turn_assessments turn_assessments_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_assessments
    ADD CONSTRAINT turn_assessments_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- Name: turn_outputs turn_outputs_job_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_outputs
    ADD CONSTRAINT turn_outputs_job_id_fkey FOREIGN KEY (job_id) REFERENCES runtime.generation_jobs(job_id);


--
-- Name: turn_outputs turn_outputs_run_id_fkey; Type: FK CONSTRAINT; Schema: runtime; Owner: -
--

ALTER TABLE ONLY runtime.turn_outputs
    ADD CONSTRAINT turn_outputs_run_id_fkey FOREIGN KEY (run_id) REFERENCES runtime.chapter_runs(id);


--
-- PostgreSQL database dump complete
--

\unrestrict RQCTestSchemaSnapshot
