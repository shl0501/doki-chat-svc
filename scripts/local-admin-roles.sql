-- Local-only role bootstrap. The `dokilabs` cluster owner remains the migration role.
-- On a fresh Compose volume this creates login roles before Alembic runs. The
-- post-migration grant command reapplies the same policy to created objects.
DO $$
BEGIN
  IF current_database() <> 'chat_svc'
     OR current_user <> 'dokilabs'
     OR NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION USING MESSAGE =
      'local role bootstrap refused: expected the chat_svc database and local cluster owner';
  END IF;

  -- REASSIGN OWNED is current-database scoped for ordinary objects but also
  -- rewrites shared objects. Refuse before any mutation if an application role
  -- owns another database, a tablespace, or any other out-of-scope shared object.
  IF EXISTS (
    SELECT 1
    FROM pg_shdepend AS dependency
    JOIN pg_roles AS application_role
      ON application_role.oid = dependency.refobjid
    CROSS JOIN pg_database AS current_database_record
    WHERE current_database_record.datname = current_database()
      AND application_role.rolname IN ('rqc_runtime', 'rqc_content', 'rqc_admin')
      AND dependency.refclassid = 'pg_authid'::regclass
      AND dependency.deptype = 'o'
      AND dependency.dbid = 0
      AND NOT (
        dependency.classid = 'pg_database'::regclass
        AND dependency.objid = current_database_record.oid
      )
  ) THEN
    RAISE EXCEPTION USING MESSAGE =
      'local role bootstrap refused: application role owns an out-of-scope shared object';
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_runtime') THEN
    CREATE ROLE rqc_runtime LOGIN PASSWORD 'dokilabs-local';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_content') THEN
    CREATE ROLE rqc_content LOGIN PASSWORD 'dokilabs-local';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_admin') THEN
    CREATE ROLE rqc_admin LOGIN PASSWORD 'dokilabs-local';
  END IF;
END $$;

ALTER ROLE rqc_runtime NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE rqc_content NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE rqc_admin NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- This script runs only as the local cluster superuser. Repair ownership first so
-- no application login can self-grant privileges around the policy below.
ALTER DATABASE chat_svc OWNER TO dokilabs;
REASSIGN OWNED BY rqc_runtime, rqc_content, rqc_admin TO dokilabs;

-- Local initialization runs as the cluster owner, so it can safely remove every
-- direct membership and any grants delegated through an ADMIN OPTION edge.
DO $$
DECLARE
  membership record;
BEGIN
  FOR membership IN
    SELECT granted_role.rolname AS granted_role, member_role.rolname AS member_role
    FROM pg_auth_members
    JOIN pg_roles AS granted_role ON granted_role.oid = pg_auth_members.roleid
    JOIN pg_roles AS member_role ON member_role.oid = pg_auth_members.member
    WHERE member_role.rolname IN ('rqc_runtime', 'rqc_content', 'rqc_admin')
  LOOP
    EXECUTE format(
      'REVOKE %I FROM %I CASCADE',
      membership.granted_role,
      membership.member_role
    );
  END LOOP;
END $$;

REVOKE ALL PRIVILEGES ON DATABASE chat_svc FROM PUBLIC;
REVOKE ALL PRIVILEGES ON DATABASE chat_svc FROM rqc_runtime, rqc_content, rqc_admin;
GRANT CONNECT ON DATABASE chat_svc TO rqc_runtime, rqc_content, rqc_admin;

-- `public` exists during image initialization; close it immediately. Alembic
-- later creates its version table, which the post-migration grant exposes only
-- to the runtime and Admin roles.
REVOKE ALL PRIVILEGES ON SCHEMA public FROM PUBLIC;
REVOKE ALL PRIVILEGES ON SCHEMA public FROM rqc_runtime, rqc_content, rqc_admin;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public
  FROM rqc_runtime, rqc_content, rqc_admin;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public
  FROM rqc_runtime, rqc_content, rqc_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA public
  REVOKE ALL PRIVILEGES ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA public
  REVOKE ALL PRIVILEGES ON TABLES FROM rqc_runtime, rqc_content, rqc_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA public
  REVOKE ALL PRIVILEGES ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA public
  REVOKE ALL PRIVILEGES ON SEQUENCES FROM rqc_runtime, rqc_content, rqc_admin;

-- This block is also safe to rerun manually after migration. Missing schemas on
-- first init are intentionally skipped; scripts.db_ops.role_grants applies
-- these existing/default ACLs immediately after Alembic creates them.
DO $$
DECLARE
  schema_name text;
  role_name text;
BEGIN
  FOREACH schema_name IN ARRAY ARRAY['admin', 'content', 'runtime'] LOOP
    IF to_regnamespace(schema_name) IS NULL THEN
      CONTINUE;
    END IF;

    EXECUTE format('REVOKE ALL PRIVILEGES ON SCHEMA %I FROM PUBLIC', schema_name);
    EXECUTE format(
      'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA %I FROM PUBLIC',
      schema_name
    );
    EXECUTE format(
      'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA %I FROM PUBLIC',
      schema_name
    );
    EXECUTE format(
      'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA %I '
      'REVOKE ALL PRIVILEGES ON TABLES FROM PUBLIC',
      schema_name
    );
    EXECUTE format(
      'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA %I '
      'REVOKE ALL PRIVILEGES ON SEQUENCES FROM PUBLIC',
      schema_name
    );

    FOREACH role_name IN ARRAY ARRAY['rqc_admin', 'rqc_content', 'rqc_runtime'] LOOP
      EXECUTE format(
        'REVOKE ALL PRIVILEGES ON SCHEMA %I FROM %I',
        schema_name,
        role_name
      );
      EXECUTE format(
        'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA %I FROM %I',
        schema_name,
        role_name
      );
      EXECUTE format(
        'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA %I FROM %I',
        schema_name,
        role_name
      );
      EXECUTE format(
        'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA %I '
        'REVOKE ALL PRIVILEGES ON TABLES FROM %I',
        schema_name,
        role_name
      );
      EXECUTE format(
        'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA %I '
        'REVOKE ALL PRIVILEGES ON SEQUENCES FROM %I',
        schema_name,
        role_name
      );
    END LOOP;
  END LOOP;

  IF to_regnamespace('admin') IS NOT NULL THEN
    EXECUTE 'GRANT USAGE ON SCHEMA admin TO rqc_admin';
    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA admin TO rqc_admin';
    EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA admin TO rqc_admin';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA admin '
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rqc_admin';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA admin '
      'GRANT USAGE, SELECT ON SEQUENCES TO rqc_admin';
  END IF;

  IF to_regnamespace('content') IS NOT NULL THEN
    EXECUTE 'GRANT USAGE ON SCHEMA content TO rqc_content, rqc_runtime';
    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA content '
      'TO rqc_content';
    EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA content TO rqc_content';
    EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA content TO rqc_runtime';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA content '
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rqc_content';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA content '
      'GRANT USAGE, SELECT ON SEQUENCES TO rqc_content';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA content '
      'GRANT SELECT ON TABLES TO rqc_runtime';
  END IF;

  IF to_regnamespace('runtime') IS NOT NULL THEN
    EXECUTE 'GRANT USAGE ON SCHEMA runtime TO rqc_runtime';
    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA runtime '
      'TO rqc_runtime';
    EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA runtime TO rqc_runtime';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA runtime '
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rqc_runtime';
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE dokilabs IN SCHEMA runtime '
      'GRANT USAGE, SELECT ON SEQUENCES TO rqc_runtime';
  END IF;

  EXECUTE 'GRANT USAGE ON SCHEMA public TO rqc_runtime, rqc_admin';
  IF to_regclass('public.alembic_version') IS NOT NULL THEN
    EXECUTE 'GRANT SELECT ON public.alembic_version TO rqc_runtime, rqc_admin';
  END IF;
END $$;
