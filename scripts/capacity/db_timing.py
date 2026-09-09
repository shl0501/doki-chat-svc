"""Disposable-only row insertion clocks, conservative bounds including commit delay.

Tables/triggers belong only to the harness databases and are never migrations.
Each source row timestamp precedes its commit, so measured downstream lag is an
upper bound on lag after the source commit becomes visible. No cross-host clock.
"""

from scripts.capacity.measure import distribution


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
