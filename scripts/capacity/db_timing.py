"""Disposable-only row insertion clocks, conservative bounds including commit delay.

Tables/triggers belong only to the harness databases and are never migrations.
Each source row timestamp precedes its commit, so measured downstream lag is an
upper bound on lag after the source commit becomes visible. No cross-host clock.
"""

from scripts.capacity.measure import distribution

LOCK_PROBE_SCHEMA = "capacity_fixture"
LOCK_PROBE_KEYS = ("probe-a", "probe-b")


def _install_lock_probe(conn):
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {LOCK_PROBE_SCHEMA}")
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {LOCK_PROBE_SCHEMA}.lock_probe (probe_key text PRIMARY KEY)"
    )
    for key in LOCK_PROBE_KEYS:
        conn.execute(
            f"INSERT INTO {LOCK_PROBE_SCHEMA}.lock_probe VALUES (%s) ON CONFLICT DO NOTHING",
            (key,),
        )
    conn.commit()


def _take_lock(conn, *, mode, key):
    if mode == "row":
        conn.execute(
            f"SELECT 1 FROM {LOCK_PROBE_SCHEMA}.lock_probe WHERE probe_key = %s FOR UPDATE",
            (key,),
        )
    elif mode == "advisory":
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))
    else:
        raise ValueError("unknown lock probe mode")


def observe_blocked_session(conn, pid):
    """Read why one backend waits. Records lock identity, never SQL text or parameters."""
    row = conn.execute(
        """
        SELECT a.state, a.wait_event_type, a.wait_event,
               cardinality(pg_blocking_pids(a.pid)) AS blocker_count,
               (SELECT string_agg(DISTINCT l.locktype, ',' ORDER BY l.locktype)
                  FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted) AS awaited_locktypes,
               (SELECT string_agg(DISTINCT coalesce(l.relation::regclass::text,
                                                    l.objid::text), ',')
                  FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted) AS awaited_keys,
               (SELECT string_agg(DISTINCT l.mode, ',')
                  FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted) AS awaited_modes,
               (SELECT max(extract(epoch FROM now() - b.xact_start))::float8
                  FROM pg_stat_activity b
                 WHERE b.pid = ANY (pg_blocking_pids(a.pid))) AS blocker_transaction_age_seconds
          FROM pg_stat_activity a WHERE a.pid = %s
        """,
        (pid,),
    ).fetchone()
    if row is None:
        return None
    names = (
        "state", "wait_event_type", "wait_event", "blocker_count",
        "awaited_locktypes", "awaited_keys", "awaited_modes",
        "blocker_transaction_age_seconds",
    )
    return dict(zip(names, row, strict=False))


def lock_probe(dsn, *, mode="row", same_key=True, lock_timeout_seconds=5.0, settle_seconds=0.3):
    """Reproduce one blocking pair under a barrier instead of hoping load creates it.

    Two waiters on the same key must block and two on different keys must not, so a
    run that reports no blocking is evidence about the key, not about timing luck.
    The probe owns its own connections: it never borrows the application pool, and
    its connections count against the same host connection budget.
    """
    import threading
    import time

    import psycopg

    holding, release = threading.Event(), threading.Event()
    failures = []
    waiter_key = LOCK_PROBE_KEYS[0] if same_key else LOCK_PROBE_KEYS[1]

    def blocker():
        try:
            with psycopg.connect(dsn) as conn:
                _take_lock(conn, mode=mode, key=LOCK_PROBE_KEYS[0])
                holding.set()
                release.wait(timeout=lock_timeout_seconds + settle_seconds + 5)
                conn.rollback()
        except Exception as exc:  # noqa: BLE001 - reported, never rendered with a DSN
            failures.append(type(exc).__name__)
            holding.set()

    with psycopg.connect(dsn) as setup:
        _install_lock_probe(setup)
    worker = threading.Thread(target=blocker, daemon=True)
    worker.start()
    if not holding.wait(timeout=10):
        release.set()
        worker.join(timeout=5)
        return {"mode": mode, "same_key": same_key, "error": "blocker did not acquire"}
    evidence, blocked, waited = None, False, None
    try:
        with psycopg.connect(dsn) as waiter, psycopg.connect(dsn) as observer:
            # SET takes no bind parameters; the value is a local integer, never input.
            waiter.execute(f"SET lock_timeout = {int(lock_timeout_seconds * 1000)}")
            pid = waiter.info.backend_pid
            started = time.monotonic()
            evidence_box = []
            sampler = threading.Thread(
                target=lambda: evidence_box.append(_sample(observer, pid, settle_seconds)),
                daemon=True,
            )
            sampler.start()
            try:
                _take_lock(waiter, mode=mode, key=waiter_key)
            except psycopg.errors.LockNotAvailable:
                blocked = True
            waited = time.monotonic() - started
            sampler.join(timeout=5)
            evidence = evidence_box[0] if evidence_box else None
            waiter.rollback()
    finally:
        release.set()
        worker.join(timeout=5)
    return {
        "mode": mode,
        "same_key": same_key,
        "blocked": blocked,
        "waited_seconds": round(waited, 3) if waited is not None else None,
        "lock_timeout_seconds": lock_timeout_seconds,
        "waiter_evidence": evidence,
        "blocker_failures": failures,
        "scope": (
            "harness-owned probe keys in a disposable database; no application row, "
            "SQL parameter or user text is read or recorded"
        ),
    }


def _sample(observer, pid, settle_seconds):
    import time

    time.sleep(settle_seconds)
    observer.rollback()
    return observe_blocked_session(observer, pid)


def install(config):
    import psycopg

    for role, key in [("chat", "RQC_DATABASE_URL"), ("api", "API_DATABASE_URL")]:
        dsn = (
            config[key]
            .replace("postgresql+psycopg:", "postgresql:")
            .replace("postgresql+asyncpg:", "postgresql:")
        )
        with psycopg.connect(dsn) as conn:
            conn.execute("CREATE SCHEMA capacity_fixture")
            conn.execute("""CREATE TABLE capacity_fixture.row_clock (
                kind text NOT NULL, run_id text, turn_no integer, turn_id text,
                segment_index integer, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
            )""")
            if role == "chat":
                conn.execute("""CREATE FUNCTION capacity_fixture.capture() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                  IF TG_TABLE_NAME='assessment_results' THEN
                    INSERT INTO capacity_fixture.row_clock(kind,run_id,turn_no)
                    VALUES ('raw',NEW.run_id,NEW.turn_no);
                  ELSIF TG_TABLE_NAME='turn_assessments' THEN
                    INSERT INTO capacity_fixture.row_clock(kind,run_id,turn_no)
                    VALUES ('projection',NEW.run_id,NEW.turn_no);
                  ELSIF NEW.event_type='output_ready' THEN
                    INSERT INTO capacity_fixture.row_clock(kind,run_id,turn_no,turn_id)
                    VALUES ('terminal',NEW.run_id,NULL,NEW.job_id);
                  END IF;
                  RETURN NEW;
                END $$""")
                for table in ["assessment_results", "turn_assessments", "generation_events"]:
                    conn.execute(f"""CREATE TRIGGER capacity_row_clock AFTER INSERT
                        ON runtime.{table}
                        FOR EACH ROW EXECUTE FUNCTION capacity_fixture.capture()""")
            else:
                conn.execute("""CREATE FUNCTION capacity_fixture.capture() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                  IF NEW.chat_stream_turn_id IS NOT NULL THEN
                    INSERT INTO capacity_fixture.row_clock(kind,turn_id,segment_index)
                    VALUES ('history',NEW.chat_stream_turn_id,NEW.chat_segment_index);
                  END IF;
                  RETURN NEW;
                END $$""")
                conn.execute("""CREATE TRIGGER capacity_row_clock AFTER INSERT ON chatting_history
                    FOR EACH ROW EXECUTE FUNCTION capacity_fixture.capture()""")


def summarize(runtime_path):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "chat") as conn:
        projection = _rows(
            conn,
            """WITH ready AS (
            SELECT run_id,turn_no,max(recorded_at) OVER
                (PARTITION BY run_id ORDER BY turn_no) ready_at
            FROM capacity_fixture.row_clock WHERE kind='raw'
        ) SELECT p.run_id,p.turn_no,
                extract(epoch FROM p.recorded_at-r.ready_at)::float8 seconds
        FROM capacity_fixture.row_clock p JOIN ready r USING(run_id,turn_no)
            WHERE p.kind='projection' """,
        )
        terminals = {
            row["turn_id"]: row["recorded_at"]
            for row in _rows(
                conn,
                "SELECT turn_id,recorded_at FROM capacity_fixture.row_clock WHERE kind='terminal'",
            )
        }
    with _connection(runtime_path, "api") as conn:
        histories = _rows(
            conn,
            """SELECT t.generation_job_id,min(h.recorded_at) AS first_at,
            max(h.recorded_at) AS last_at FROM capacity_fixture.row_clock h
            JOIN chat_stream_turn t ON t.id=h.turn_id WHERE h.kind='history'
            GROUP BY t.generation_job_id""",
        )
    history, missing = [], []
    for row in histories:
        terminal = terminals.get(row["generation_job_id"])
        if terminal is None:
            missing.append(row["generation_job_id"])
        else:
            history.append((row["last_at"] - terminal).total_seconds())
    projection_seconds = [row["seconds"] for row in projection]
    return {
        "scope": "same PG clock; source insertion precedes commit, downstream lag upper bound",
        "projection": distribution(projection_seconds),
        "history": distribution(history),
        "missing_history_sources": missing,
        "invalid_negative_intervals": sum(x < 0 for x in projection_seconds + history),
    }
