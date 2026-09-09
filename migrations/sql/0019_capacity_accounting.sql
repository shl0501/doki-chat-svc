-- Counter mutation has one database owner; callers lock their identity first.
CREATE OR REPLACE FUNCTION runtime.reserve_capacity(
 p_scope text, p_identity text, p_member text DEFAULT NULL, p_allow_debt boolean DEFAULT false
) RETURNS text LANGUAGE plpgsql AS $$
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

CREATE OR REPLACE FUNCTION runtime.release_capacity(p_id text,p_state text DEFAULT 'RESERVED')
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE selected_scope text;
BEGIN
 DELETE FROM runtime.capacity_reservations WHERE reservation_id=p_id AND state=p_state
 RETURNING scope INTO selected_scope;
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE runtime.capacity_counters SET used=used-1 WHERE scope=selected_scope AND used>0;
 IF NOT FOUND THEN RAISE EXCEPTION 'capacity counter invariant violated'; END IF;
 RETURN true;
END $$;

CREATE OR REPLACE FUNCTION runtime.track_lifecycle_capacity()
RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER lifecycle_capacity BEFORE INSERT OR UPDATE OF acked_at ON runtime.lifecycle_commands
FOR EACH ROW EXECUTE FUNCTION runtime.track_lifecycle_capacity();

CREATE OR REPLACE FUNCTION runtime.backfill_lifecycle_capacity(p_limit integer DEFAULT 100)
RETURNS integer LANGUAGE plpgsql AS $$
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
