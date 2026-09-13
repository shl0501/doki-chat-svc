-- The lifecycle counter is one row. A BEFORE INSERT trigger that mutates it
-- takes that row's lock for the rest of the inserting transaction, so every
-- lifecycle admission serialises behind every other one for as long as its
-- transaction lasts. With admission now settling the command in the same
-- transaction, that was the whole Chat end path: six threads, one at a time.
--
-- The accounting keeps its exact semantics (one reservation per unacked
-- command, released on the exact ACK, the same hard limit) but moves to a
-- deferred constraint trigger, which runs at commit. The counter row is then
-- held only for the commit itself. The cutover probe stays where it was: it
-- reads and never locks.

CREATE OR REPLACE FUNCTION runtime.probe_lifecycle_capacity()
RETURNS trigger LANGUAGE plpgsql AS $$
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

CREATE OR REPLACE FUNCTION runtime.settle_lifecycle_capacity()
RETURNS trigger LANGUAGE plpgsql AS $$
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

DROP TRIGGER IF EXISTS lifecycle_capacity ON runtime.lifecycle_commands;
-- The counter row is created here once, so admission never has to.
INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES('lifecycle',10000)
 ON CONFLICT DO NOTHING;
CREATE TRIGGER lifecycle_capacity_probe BEFORE INSERT ON runtime.lifecycle_commands
FOR EACH ROW EXECUTE FUNCTION runtime.probe_lifecycle_capacity();
CREATE CONSTRAINT TRIGGER lifecycle_capacity
AFTER INSERT OR UPDATE OF acked_at ON runtime.lifecycle_commands
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION runtime.settle_lifecycle_capacity();
