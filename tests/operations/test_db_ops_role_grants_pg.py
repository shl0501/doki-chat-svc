from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from psycopg import errors, sql

from scripts.db_ops.role_grants import (
    AdminGrantError,
    AdminGrantSettings,
    grant_admin_privileges,
)

pytestmark = pytest.mark.pg

ROLE_PREFIX = "rqc_role_grant_"
ROLE_PASSWORD = "rqc-role-grant-disposable-only"


def _driver_cursor(engine: sa.Engine):
    raw = engine.raw_connection()
    return raw, raw.cursor()


def _execute_identifier_statement(engine: sa.Engine, statement: sql.Composed) -> None:
    raw, cursor = _driver_cursor(engine)
    try:
        cursor.execute(statement)
        raw.commit()
    finally:
        cursor.close()
        raw.close()


def _assert_insufficient_privilege(engine: sa.Engine, statement: str) -> None:
    with engine.connect() as connection:
        with pytest.raises(sa.exc.ProgrammingError) as raised:
            connection.execute(sa.text(statement))
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege)


def _grant_probe(
    engine: sa.Engine,
    *,
    privilege: str,
    object_name: str,
    role: str,
) -> None:
    _execute_identifier_statement(
        engine,
        sql.SQL("GRANT {} ON {} TO {}").format(
            sql.SQL(privilege),
            sql.SQL(object_name),
            sql.Identifier(role),
        ),
    )


def _grant_default_probe(
    engine: sa.Engine,
    *,
    schema: str,
    privilege: str,
    role: str | None,
) -> None:
    grantee: sql.Identifier | sql.SQL = sql.SQL("PUBLIC") if role is None else sql.Identifier(role)
    _execute_identifier_statement(
        engine,
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT {} ON TABLES TO {}").format(
            sql.Identifier(schema),
            sql.SQL(privilege),
            grantee,
        ),
    )


def test_real_admin_grant_is_repeatable_and_covers_existing_and_future_objects(
    pg_admin_clean: sa.Engine,
) -> None:
    owner_url = pg_admin_clean.url
    owner_role = owner_url.username
    assert owner_role
    token = uuid.uuid4().hex
    runtime_role = f"{ROLE_PREFIX}runtime_{token}"
    content_role = f"{ROLE_PREFIX}content_{token}"
    admin_role = f"{ROLE_PREFIX}admin_{token}"
    outsider_role = f"{ROLE_PREFIX}outsider_{token}"
    vendor_role = f"{ROLE_PREFIX}vendor_{token}"
    role_urls = {
        role: owner_url.set(username=role, password=ROLE_PASSWORD)
        for role in (runtime_role, content_role, admin_role, outsider_role, vendor_role)
    }
    for role in role_urls:
        _execute_identifier_statement(
            pg_admin_clean,
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role),
                sql.Literal(ROLE_PASSWORD),
            ),
        )
    application_engines: dict[str, sa.Engine] = {}
    try:
        invalid_environment = {
            "RQC_DATABASE_URL": role_urls[runtime_role].render_as_string(hide_password=False),
            "RQC_MIGRATION_DATABASE_URL": owner_url.render_as_string(hide_password=False),
            "RQC_CONTENT_DATABASE_URL": role_urls[content_role].render_as_string(
                hide_password=False
            ),
            "RQC_ADMIN_DATABASE_URL": role_urls[content_role].render_as_string(hide_password=False),
        }
        with pytest.raises(AdminGrantError, match="distinct PostgreSQL roles"):
            AdminGrantSettings.from_env(invalid_environment)
        with pg_admin_clean.connect() as connection:
            assert (
                connection.execute(
                    sa.text("SELECT has_schema_privilege(:role, 'admin', 'USAGE')"),
                    {"role": admin_role},
                ).scalar_one()
                is False
            )

        settings = AdminGrantSettings.from_env(
            {
                "RQC_DATABASE_URL": role_urls[runtime_role].render_as_string(hide_password=False),
                "RQC_MIGRATION_DATABASE_URL": owner_url.render_as_string(hide_password=False),
                "RQC_CONTENT_DATABASE_URL": role_urls[content_role].render_as_string(
                    hide_password=False
                ),
                "RQC_ADMIN_DATABASE_URL": role_urls[admin_role].render_as_string(
                    hide_password=False
                ),
            }
        )

        with pg_admin_clean.begin() as connection:
            connection.execute(sa.text("CREATE TABLE public.vendor_ownership_probe (id INTEGER)"))
        _execute_identifier_statement(
            pg_admin_clean,
            sql.SQL("ALTER TABLE public.vendor_ownership_probe OWNER TO {}").format(
                sql.Identifier(vendor_role)
            ),
        )

        # An unrelated extension/vendor may legitimately own an object in public.
        # It is not an application-role escape and convergence must leave it owned.
        grant_admin_privileges(settings)
        with pg_admin_clean.connect() as connection:
            assert (
                connection.execute(
                    sa.text(
                        "SELECT pg_get_userbyid(relowner) FROM pg_class "
                        "WHERE oid = 'public.vendor_ownership_probe'::regclass"
                    )
                ).scalar_one()
                == vendor_role
            )

        # Ownership is an ACL bypass: owners can always alter or grant access to
        # their objects. Reject every contaminated application owner before the
        # first privilege mutation, leaving this sentinel legacy ACL untouched.
        _grant_probe(
            pg_admin_clean,
            privilege="DELETE",
            object_name="runtime.chapter_runs",
            role=content_role,
        )
        with pg_admin_clean.begin() as connection:
            connection.execute(
                sa.text("CREATE TABLE content.ownership_preflight_probe (id INTEGER)")
            )
            connection.execute(sa.text("CREATE SEQUENCE content.ownership_sequence_probe"))
            connection.execute(
                sa.text("CREATE TABLE public.application_ownership_probe (id INTEGER)")
            )
        ownership_cases = (
            (
                sql.SQL("ALTER SCHEMA content OWNER TO {}").format(sql.Identifier(runtime_role)),
                sql.SQL("ALTER SCHEMA content OWNER TO {}").format(sql.Identifier(owner_role)),
            ),
            (
                sql.SQL("ALTER TABLE content.ownership_preflight_probe OWNER TO {}").format(
                    sql.Identifier(runtime_role)
                ),
                sql.SQL("ALTER TABLE content.ownership_preflight_probe OWNER TO {}").format(
                    sql.Identifier(owner_role)
                ),
            ),
            (
                sql.SQL("ALTER SEQUENCE content.ownership_sequence_probe OWNER TO {}").format(
                    sql.Identifier(runtime_role)
                ),
                sql.SQL("ALTER SEQUENCE content.ownership_sequence_probe OWNER TO {}").format(
                    sql.Identifier(owner_role)
                ),
            ),
            (
                sql.SQL("ALTER TABLE public.application_ownership_probe OWNER TO {}").format(
                    sql.Identifier(runtime_role)
                ),
                sql.SQL("ALTER TABLE public.application_ownership_probe OWNER TO {}").format(
                    sql.Identifier(owner_role)
                ),
            ),
        )
        for contaminate, repair in ownership_cases:
            _execute_identifier_statement(pg_admin_clean, contaminate)
            try:
                with pytest.raises(AdminGrantError):
                    grant_admin_privileges(settings)
                with pg_admin_clean.connect() as connection:
                    assert (
                        connection.execute(
                            sa.text(
                                "SELECT has_table_privilege("
                                ":role, 'runtime.chapter_runs', 'DELETE')"
                            ),
                            {"role": content_role},
                        ).scalar_one()
                        is True
                    )
            finally:
                _execute_identifier_statement(pg_admin_clean, repair)
        with pg_admin_clean.begin() as connection:
            connection.execute(sa.text("DROP TABLE content.ownership_preflight_probe"))
            connection.execute(sa.text("DROP SEQUENCE content.ownership_sequence_probe"))
            connection.execute(sa.text("DROP TABLE public.application_ownership_probe"))

        # Direct and transitive memberships can bypass every object-level revoke.
        # The migration owner validates and fails before changing ACLs; the cluster
        # administrator must remove the unsafe membership before retrying.
        _execute_identifier_statement(
            pg_admin_clean,
            sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(content_role), sql.Identifier(runtime_role)
            ),
        )
        with pytest.raises(AdminGrantError):
            grant_admin_privileges(settings)
        _execute_identifier_statement(
            pg_admin_clean,
            sql.SQL("REVOKE {} FROM {}").format(
                sql.Identifier(content_role), sql.Identifier(runtime_role)
            ),
        )

        for granted_role, member_role in (
            (content_role, outsider_role),
            (outsider_role, runtime_role),
        ):
            _execute_identifier_statement(
                pg_admin_clean,
                sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(granted_role), sql.Identifier(member_role)
                ),
            )
        with pytest.raises(AdminGrantError):
            grant_admin_privileges(settings)
        for granted_role, member_role in (
            (outsider_role, runtime_role),
            (content_role, outsider_role),
        ):
            _execute_identifier_statement(
                pg_admin_clean,
                sql.SQL("REVOKE {} FROM {}").format(
                    sql.Identifier(granted_role), sql.Identifier(member_role)
                ),
            )

        _execute_identifier_statement(
            pg_admin_clean,
            sql.SQL("ALTER ROLE {} CREATEDB").format(sql.Identifier(runtime_role)),
        )
        with pytest.raises(AdminGrantError):
            grant_admin_privileges(settings)
        _execute_identifier_statement(
            pg_admin_clean,
            sql.SQL("ALTER ROLE {} NOCREATEDB").format(sql.Identifier(runtime_role)),
        )

        # Seed the exact legacy cross-schema grants this command must remove. A
        # grant-only implementation would leave these mutations usable forever.
        _grant_probe(
            pg_admin_clean,
            privilege="UPDATE",
            object_name="content.content_release_head",
            role=runtime_role,
        )
        for role in (content_role, admin_role):
            _grant_probe(
                pg_admin_clean,
                privilege="DELETE",
                object_name="runtime.chapter_runs",
                role=role,
            )
        _grant_probe(
            pg_admin_clean,
            privilege="UPDATE",
            object_name="content.content_release_head",
            role=admin_role,
        )
        with pg_admin_clean.begin() as connection:
            connection.execute(sa.text("GRANT USAGE ON SCHEMA content, runtime TO PUBLIC"))
            connection.execute(
                sa.text("GRANT SELECT ON ALL TABLES IN SCHEMA content, runtime TO PUBLIC")
            )
        _grant_default_probe(
            pg_admin_clean,
            schema="content",
            privilege="UPDATE",
            role=runtime_role,
        )
        _grant_default_probe(
            pg_admin_clean,
            schema="runtime",
            privilege="DELETE",
            role=content_role,
        )
        _grant_default_probe(
            pg_admin_clean,
            schema="runtime",
            privilege="DELETE",
            role=admin_role,
        )
        _grant_default_probe(
            pg_admin_clean,
            schema="content",
            privilege="UPDATE",
            role=admin_role,
        )
        for schema in ("admin", "content", "runtime"):
            _grant_default_probe(
                pg_admin_clean,
                schema=schema,
                privilege="SELECT",
                role=None,
            )

        first = grant_admin_privileges(settings)
        second = grant_admin_privileges(settings)

        assert first == second
        assert first.statement_count > 5
        with pg_admin_clean.begin() as connection:
            for schema in ("admin", "content", "runtime"):
                connection.execute(
                    sa.text(
                        f"CREATE TABLE {schema}.privilege_future_probe "
                        "(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
                        "value TEXT NOT NULL)"
                    )
                )
            connection.execute(
                sa.text("CREATE TABLE public.privilege_future_probe (id INTEGER PRIMARY KEY)")
            )

        with pg_admin_clean.connect() as connection:
            for role in (runtime_role, content_role):
                assert (
                    connection.execute(
                        sa.text("SELECT has_schema_privilege(:role, 'admin', 'USAGE')"),
                        {"role": role},
                    ).scalar_one()
                    is False
                )
            for role in (runtime_role, content_role, admin_role, outsider_role):
                assert (
                    connection.execute(
                        sa.text("SELECT has_database_privilege(:role, current_database(), 'TEMP')"),
                        {"role": role},
                    ).scalar_one()
                    is False
                )
            assert (
                connection.execute(
                    sa.text("SELECT has_database_privilege(:role, current_database(), 'CONNECT')"),
                    {"role": outsider_role},
                ).scalar_one()
                is False
            )
            assert (
                connection.execute(
                    sa.text(
                        "SELECT count(*) FROM pg_database AS database "
                        "CROSS JOIN LATERAL aclexplode("
                        "COALESCE(database.datacl, acldefault('d', database.datdba))) AS acl "
                        "WHERE database.datname = current_database() "
                        "AND acl.grantee = 0 "
                        "AND acl.privilege_type IN ('CONNECT', 'TEMPORARY')"
                    )
                ).scalar_one()
                == 0
            )
            for schema in ("admin", "content", "runtime", "public"):
                assert (
                    connection.execute(
                        sa.text("SELECT has_schema_privilege(:role, :schema, 'USAGE')"),
                        {"role": outsider_role, "schema": schema},
                    ).scalar_one()
                    is False
                )
            for table in (
                "admin.privilege_future_probe",
                "content.privilege_future_probe",
                "runtime.privilege_future_probe",
            ):
                assert (
                    connection.execute(
                        sa.text("SELECT has_table_privilege(:role, :table, 'SELECT')"),
                        {"role": outsider_role, "table": table},
                    ).scalar_one()
                    is False
                )

        application_engines = {
            role: sa.create_engine(role_urls[role])
            for role in (runtime_role, content_role, admin_role)
        }
        runtime_engine = application_engines[runtime_role]
        content_engine = application_engines[content_role]
        admin_engine = application_engines[admin_role]

        # Exercise the new table using the runtime login, including its real FK.
        # This ACL-only fixture rolls back without leaving an incomplete run.
        with runtime_engine.connect() as connection:
            run_id = f"grant-run-{token}"
            requested_run_id = f"grant-session-{token}"
            connection.execute(
                sa.text(
                    "INSERT INTO runtime.chapter_runs "
                    "(id, user_id, character_uid, chapter_uid, content_release_id) "
                    "VALUES (:run_id, :user_id, :character_uid, :chapter_uid, :release_id)"
                ),
                {
                    "run_id": run_id,
                    "user_id": f"grant-user-{token}",
                    "character_uid": uuid.uuid4(),
                    "chapter_uid": uuid.uuid4(),
                    "release_id": f"grant-release-{token}",
                },
            )
            connection.execute(
                sa.text(
                    "INSERT INTO runtime.session_run_aliases (requested_run_id, run_id) "
                    "VALUES (:requested_run_id, :run_id)"
                ),
                {"requested_run_id": requested_run_id, "run_id": run_id},
            )
            assert (
                connection.execute(
                    sa.text(
                        "SELECT run_id FROM runtime.session_run_aliases "
                        "WHERE requested_run_id = :requested_run_id"
                    ),
                    {"requested_run_id": requested_run_id},
                ).scalar_one()
                == run_id
            )

        for engine in (content_engine, admin_engine):
            _assert_insufficient_privilege(engine, "SELECT * FROM runtime.session_run_aliases")
            _assert_insufficient_privilege(
                engine,
                "INSERT INTO runtime.session_run_aliases (requested_run_id, run_id) "
                "VALUES ('forbidden-session', 'forbidden-run')",
            )

        with runtime_engine.begin() as connection:
            assert (
                connection.execute(
                    sa.text("SELECT count(*) FROM content.content_release_head")
                ).scalar_one()
                >= 0
            )
            identifier = connection.execute(
                sa.text(
                    "INSERT INTO runtime.privilege_future_probe (value) "
                    "VALUES ('runtime-default-grant') RETURNING id"
                )
            ).scalar_one()
            assert identifier == 1
            connection.execute(sa.text("DELETE FROM runtime.chapter_runs WHERE FALSE"))

        with content_engine.begin() as connection:
            identifier = connection.execute(
                sa.text(
                    "INSERT INTO content.privilege_future_probe (value) "
                    "VALUES ('content-default-grant') RETURNING id"
                )
            ).scalar_one()
            assert identifier == 1
            connection.execute(
                sa.text(
                    "UPDATE content.content_release_head SET release_id = release_id WHERE FALSE"
                )
            )

        with runtime_engine.connect() as connection:
            assert (
                connection.execute(
                    sa.text("SELECT value FROM content.privilege_future_probe WHERE id = 1")
                ).scalar_one()
                == "content-default-grant"
            )

        with admin_engine.begin() as connection:
            assert (
                connection.execute(sa.text("SELECT version_num FROM public.alembic_version"))
                .scalars()
                .one()
                == "0029_generation_text_fingerprint"
            )
            identifier = connection.execute(
                sa.text(
                    "INSERT INTO admin.privilege_future_probe (value) "
                    "VALUES ('future-default-grant') RETURNING id"
                )
            ).scalar_one()
            assert identifier == 1
            assert (
                connection.execute(
                    sa.text("SELECT value FROM admin.privilege_future_probe WHERE id = :id"),
                    {"id": identifier},
                ).scalar_one()
                == "future-default-grant"
            )
            connection.execute(sa.text("DELETE FROM admin.audit_events WHERE FALSE"))

        _assert_insufficient_privilege(
            runtime_engine,
            "UPDATE content.content_release_head SET release_id = release_id",
        )
        _assert_insufficient_privilege(
            runtime_engine,
            "UPDATE content.privilege_future_probe SET value = value",
        )
        _assert_insufficient_privilege(runtime_engine, "DELETE FROM admin.audit_events")
        _assert_insufficient_privilege(content_engine, "DELETE FROM runtime.chapter_runs")
        _assert_insufficient_privilege(
            content_engine,
            "DELETE FROM runtime.privilege_future_probe",
        )
        _assert_insufficient_privilege(content_engine, "DELETE FROM admin.audit_events")
        _assert_insufficient_privilege(admin_engine, "DELETE FROM runtime.chapter_runs")
        _assert_insufficient_privilege(
            admin_engine,
            "DELETE FROM runtime.privilege_future_probe",
        )
        _assert_insufficient_privilege(
            admin_engine,
            "UPDATE content.content_release_head SET release_id = release_id",
        )
        _assert_insufficient_privilege(
            admin_engine,
            "UPDATE content.privilege_future_probe SET value = value",
        )
        _assert_insufficient_privilege(admin_engine, "SELECT * FROM public.privilege_future_probe")
        for role, engine in application_engines.items():
            _assert_insufficient_privilege(
                engine,
                f"CREATE TEMP TABLE {role.replace('-', '_')}_must_not_create (id INTEGER)",
            )
        _assert_insufficient_privilege(
            runtime_engine,
            "CREATE TABLE runtime.runtime_must_not_create (id INTEGER)",
        )
        _assert_insufficient_privilege(
            content_engine,
            "CREATE TABLE content.content_must_not_create (id INTEGER)",
        )
        _assert_insufficient_privilege(
            admin_engine,
            "CREATE TABLE admin.admin_must_not_create (id INTEGER)",
        )

    finally:
        for engine in application_engines.values():
            engine.dispose()
        with pg_admin_clean.begin() as connection:
            for schema in ("admin", "content", "runtime"):
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {schema}.privilege_future_probe"))
            connection.execute(sa.text("DROP TABLE IF EXISTS content.ownership_preflight_probe"))
            connection.execute(sa.text("DROP SEQUENCE IF EXISTS content.ownership_sequence_probe"))
            connection.execute(sa.text("DROP TABLE IF EXISTS public.application_ownership_probe"))
            connection.execute(sa.text("DROP TABLE IF EXISTS public.vendor_ownership_probe"))
            connection.execute(sa.text("DROP TABLE IF EXISTS public.privilege_future_probe"))
        for role in reversed(tuple(role_urls)):
            for statement in (
                sql.SQL("DROP OWNED BY {} CASCADE").format(sql.Identifier(role)),
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)),
            ):
                _execute_identifier_statement(pg_admin_clean, statement)
