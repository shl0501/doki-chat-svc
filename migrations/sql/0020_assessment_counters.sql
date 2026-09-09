-- Credit identities remain the durable reservation record; one transition owner
-- maintains scalar counters. No accepted work is rejected during transfer/release.
CREATE OR REPLACE FUNCTION runtime.account_assessment_credit() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE OR REPLACE FUNCTION runtime.mark_assessment_credit_accounted() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 NEW.accounted:=true;
 IF TG_OP='INSERT' OR OLD.accounted IS NOT TRUE
   OR NEW.reservation_id IS DISTINCT FROM OLD.reservation_id THEN
  PERFORM runtime.lock_assessment_admission_policy();
  SELECT version INTO NEW.policy_version FROM runtime.assessment_admission_policy WHERE id=1;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER assessment_credit_mark BEFORE INSERT OR UPDATE OF state,accounted
 ON runtime.assessment_admission_credits FOR EACH ROW EXECUTE FUNCTION runtime.mark_assessment_credit_accounted();
CREATE TRIGGER assessment_credit_accounting AFTER INSERT OR UPDATE OF state,accounted
 ON runtime.assessment_admission_credits FOR EACH ROW EXECUTE FUNCTION runtime.account_assessment_credit();

CREATE OR REPLACE FUNCTION runtime.sync_assessment_counter_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO runtime.capacity_counters(scope,hard_limit,version)
 VALUES('assessment',NEW.global_limit,NEW.version)
 ON CONFLICT(scope) DO UPDATE SET hard_limit=excluded.hard_limit,version=excluded.version;
 RETURN NEW;
END $$;
CREATE TRIGGER assessment_counter_policy AFTER INSERT OR UPDATE OF global_limit,member_limit,version
 ON runtime.assessment_admission_policy FOR EACH ROW EXECUTE FUNCTION runtime.sync_assessment_counter_policy();

CREATE OR REPLACE FUNCTION runtime.backfill_assessment_capacity() RETURNS integer LANGUAGE plpgsql AS $$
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

CREATE OR REPLACE FUNCTION runtime.track_generation_admission() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE OR REPLACE FUNCTION runtime.track_assessment_admission() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE OR REPLACE FUNCTION runtime.release_assessment_admission() RETURNS trigger LANGUAGE plpgsql AS $$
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
