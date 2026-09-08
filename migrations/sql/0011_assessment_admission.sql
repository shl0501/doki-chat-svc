-- Fence old writers before snapshotting accepted work or installing triggers.
-- A busy deployment fails atomically instead of silently missing a committed row.
SET LOCAL lock_timeout = '5s';
LOCK TABLE runtime.generation_jobs, runtime.chapter_runs, runtime.assessment_jobs IN ACCESS EXCLUSIVE MODE;
CREATE INDEX idx_inline_generation_expired_lease ON runtime.generation_jobs(lease_expires_at,job_id)
 WHERE execution_mode='inline' AND status IN ('GENERATING_TEXT','TEXT_COMMITTED','PREPARING_TURN_OUTPUT')
 AND lease_expires_at IS NOT NULL;
CREATE TABLE runtime.assessment_admission_policy (
 id integer PRIMARY KEY CHECK(id=1), mode text NOT NULL DEFAULT 'shadow' CHECK(mode IN ('off','shadow','enforce')),
 global_limit integer NOT NULL DEFAULT 200 CHECK(global_limit>0), member_limit integer NOT NULL DEFAULT 10 CHECK(member_limit>0 AND member_limit<=global_limit),
 enforce_members jsonb NOT NULL DEFAULT '[]', version integer NOT NULL DEFAULT 0,
 shadow_rejected bigint NOT NULL DEFAULT 0,
 CHECK(jsonb_typeof(enforce_members)='array'), CHECK(mode<>'enforce' OR jsonb_array_length(enforce_members)>0)
);
INSERT INTO runtime.assessment_admission_policy(id) VALUES (1);
CREATE TABLE runtime.assessment_admission_policy_audit (
 version integer PRIMARY KEY, actor text NOT NULL, reason text NOT NULL, policy jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE runtime.assessment_admission_credits (
 run_id text NOT NULL REFERENCES runtime.chapter_runs(id) ON DELETE CASCADE,
 turn_no integer NOT NULL CHECK(turn_no>0), user_id text NOT NULL,
 reservation_id text NOT NULL, generation_job_id text, generation_attempt integer,
 state text NOT NULL CHECK(state IN ('RESERVED','ASSESSMENT','RELEASED')),
 release_reason text, created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(run_id,turn_no)
);
CREATE INDEX idx_admission_active_member ON runtime.assessment_admission_credits(user_id) WHERE state <> 'RELEASED';
CREATE FUNCTION runtime.lock_assessment_admission_policy(bounded boolean DEFAULT false) RETURNS void LANGUAGE plpgsql AS $$
DECLARE previous_timeout text;
BEGIN
 previous_timeout := current_setting('lock_timeout');
 IF bounded THEN PERFORM set_config('lock_timeout','250ms',true); END IF;
 INSERT INTO runtime.assessment_admission_policy(id) VALUES(1) ON CONFLICT DO NOTHING;
 PERFORM id FROM runtime.assessment_admission_policy WHERE id=1 FOR UPDATE;
 IF bounded THEN PERFORM set_config('lock_timeout',previous_timeout,true); END IF;
END $$;
CREATE FUNCTION runtime.track_generation_admission() RETURNS trigger LANGUAGE plpgsql AS $$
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
 SELECT count(*),count(*) FILTER(WHERE user_id=r.user_id) INTO total,member_total
 FROM runtime.assessment_admission_credits WHERE state<>'RELEASED';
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
 generation_attempt=excluded.generation_attempt,state='RESERVED',release_reason=NULL,updated_at=clock_timestamp();
 RETURN NEW;
END $$;
CREATE FUNCTION runtime.track_assessment_admission() RETURNS trigger LANGUAGE plpgsql AS $$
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
 PERFORM runtime.lock_assessment_admission_policy();
 -- Old APIs/direct commit paths have already accepted work. Account for them,
 -- never reject or discard an accepted dialogue while saving its assessment job.
 INSERT INTO runtime.assessment_admission_credits(run_id,turn_no,user_id,reservation_id,state)
 VALUES(NEW.run_id,NEW.turn_no,r.user_id,'assessment:'||NEW.run_id||':'||NEW.turn_no,'ASSESSMENT')
 ON CONFLICT(run_id,turn_no) DO UPDATE SET state='ASSESSMENT',release_reason=NULL,updated_at=clock_timestamp();
 RETURN NEW;
END $$;
CREATE FUNCTION runtime.release_assessment_admission() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.assessed_through_turn=OLD.assessed_through_turn AND NEW.status=OLD.status THEN RETURN NEW; END IF;
 IF NEW.status='ABANDONED' OR NEW.assessed_through_turn>OLD.assessed_through_turn THEN
   PERFORM runtime.lock_assessment_admission_policy();
   UPDATE runtime.assessment_admission_credits SET state='RELEASED',
      release_reason=CASE WHEN NEW.status='ABANDONED' THEN 'abandoned' ELSE 'projected' END,updated_at=clock_timestamp()
   WHERE run_id=NEW.id AND state<>'RELEASED' AND (NEW.status='ABANDONED' OR turn_no<=NEW.assessed_through_turn);
 END IF;
 RETURN NEW;
END $$;
-- Existing accepted work must count before any enforcement is enabled.
INSERT INTO runtime.assessment_admission_credits(run_id,turn_no,user_id,reservation_id,generation_job_id,generation_attempt,state)
SELECT g.run_id,g.turn_no,r.user_id,g.job_id||':'||g.attempts,g.job_id,g.attempts,'RESERVED'
FROM runtime.generation_jobs g JOIN runtime.chapter_runs r ON r.id=g.run_id
JOIN runtime.run_content_snapshots pins ON pins.run_id=r.id JOIN content.chapter_versions v ON v.id=pins.chapter_version_id
WHERE g.turn_no>r.assessed_through_turn AND g.turn_no>0 AND r.status<>'ABANDONED'
AND g.status IN ('PENDING','GENERATING_TEXT','TEXT_COMMITTED','PREPARING_TURN_OUTPUT')
AND jsonb_typeof(v.payload #> '{splitPromptBundle,assessment}')='object'
ON CONFLICT DO NOTHING;
INSERT INTO runtime.assessment_admission_credits(run_id,turn_no,user_id,reservation_id,state)
SELECT j.run_id,j.turn_no,r.user_id,'assessment:'||j.run_id||':'||j.turn_no,'ASSESSMENT'
FROM runtime.assessment_jobs j JOIN runtime.chapter_runs r ON r.id=j.run_id
JOIN runtime.run_content_snapshots pins ON pins.run_id=r.id JOIN content.chapter_versions v ON v.id=pins.chapter_version_id
WHERE j.turn_no>r.assessed_through_turn AND j.turn_no>0 AND r.status<>'ABANDONED'
AND jsonb_typeof(v.payload #> '{splitPromptBundle,assessment}')='object'
ON CONFLICT(run_id,turn_no) DO UPDATE SET state='ASSESSMENT';
CREATE TRIGGER generation_assessment_admission AFTER INSERT OR UPDATE OF status,attempts ON runtime.generation_jobs
 FOR EACH ROW EXECUTE FUNCTION runtime.track_generation_admission();
CREATE TRIGGER assessment_admission_transfer AFTER INSERT ON runtime.assessment_jobs
 FOR EACH ROW EXECUTE FUNCTION runtime.track_assessment_admission();
CREATE TRIGGER assessment_admission_release AFTER UPDATE OF status,assessed_through_turn ON runtime.chapter_runs
 FOR EACH ROW EXECUTE FUNCTION runtime.release_assessment_admission();
