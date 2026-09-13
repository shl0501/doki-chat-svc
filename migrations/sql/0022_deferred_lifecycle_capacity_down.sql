DROP TRIGGER IF EXISTS lifecycle_capacity ON runtime.lifecycle_commands;
DROP TRIGGER IF EXISTS lifecycle_capacity_probe ON runtime.lifecycle_commands;
DROP FUNCTION runtime.settle_lifecycle_capacity();
DROP FUNCTION runtime.probe_lifecycle_capacity();
CREATE TRIGGER lifecycle_capacity BEFORE INSERT OR UPDATE OF acked_at ON runtime.lifecycle_commands
FOR EACH ROW EXECUTE FUNCTION runtime.track_lifecycle_capacity();

