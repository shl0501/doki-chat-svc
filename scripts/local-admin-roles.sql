-- 로컬 전용. 멱등. rqc(기존, 소유자=migration role) + 3개 role 추가.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_runtime') THEN
    CREATE ROLE rqc_runtime LOGIN PASSWORD 'rqc-local-only';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_content') THEN
    CREATE ROLE rqc_content LOGIN PASSWORD 'rqc-local-only';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_admin') THEN
    CREATE ROLE rqc_admin LOGIN PASSWORD 'rqc-local-only';
  END IF;
END $$;
GRANT CONNECT ON DATABASE rqc TO rqc_runtime, rqc_content, rqc_admin;
-- 세부 테이블 권한은 relationship-quest-admin-grant 가 rqc(owner)로 부여한다.
-- runtime/content 는 기존 로컬 관행대로 넓게 준다(로컬 한정).
GRANT USAGE ON SCHEMA public TO rqc_runtime, rqc_content, rqc_admin;
GRANT ALL ON ALL TABLES IN SCHEMA public TO rqc_runtime, rqc_content;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO rqc_runtime, rqc_content;
ALTER DEFAULT PRIVILEGES FOR ROLE rqc IN SCHEMA public
  GRANT ALL ON TABLES TO rqc_runtime, rqc_content;
ALTER DEFAULT PRIVILEGES FOR ROLE rqc IN SCHEMA public
  GRANT ALL ON SEQUENCES TO rqc_runtime, rqc_content;
