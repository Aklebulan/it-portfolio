-- Disposable PostgreSQL integration test only; creates roles/tables in public.
-- Run from this file with psql -v ON_ERROR_STOP=1 -d <empty-test-db> -f <path>.
CREATE ROLE service_role;
CREATE TABLE public.account_usernames (user_id uuid primary key, username text not null);
CREATE TABLE public.tasks (id integer primary key);

-- Reproduce the staging defect: no SELECT, but excessive table-level rights.
GRANT INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
  ON TABLE public.account_usernames TO service_role;
-- Sentinel grants: this migration must not change any other table's ACL.
GRANT SELECT, INSERT, DELETE, TRUNCATE ON TABLE public.tasks TO service_role;

DO $$
BEGIN
  IF current_setting('server_version_num')::integer >= 170000 THEN
    EXECUTE 'GRANT MAINTAIN ON TABLE public.account_usernames TO service_role';
  END IF;
END
$$;

\ir ../../supabase/migrations/202612180001_account_usernames_service_role_select.sql

DO $$
DECLARE
  privilege text;
BEGIN
  IF NOT has_table_privilege('service_role', 'public.account_usernames', 'SELECT') THEN
    RAISE EXCEPTION 'service_role must be able to SELECT username mappings';
  END IF;
  FOREACH privilege IN ARRAY ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'] LOOP
    IF has_table_privilege('service_role', 'public.account_usernames', privilege) THEN
      RAISE EXCEPTION 'service_role unexpectedly retains % on account_usernames', privilege;
    END IF;
  END LOOP;
  IF current_setting('server_version_num')::integer >= 170000
     AND has_table_privilege('service_role', 'public.account_usernames', 'MAINTAIN') THEN
    RAISE EXCEPTION 'service_role unexpectedly retains MAINTAIN on account_usernames';
  END IF;
  IF NOT has_table_privilege('service_role', 'public.tasks', 'SELECT')
     OR NOT has_table_privilege('service_role', 'public.tasks', 'INSERT')
     OR NOT has_table_privilege('service_role', 'public.tasks', 'DELETE')
     OR NOT has_table_privilege('service_role', 'public.tasks', 'TRUNCATE') THEN
    RAISE EXCEPTION 'migration changed sentinel privileges on unrelated public.tasks';
  END IF;
END
$$;
