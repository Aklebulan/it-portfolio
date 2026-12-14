-- Local disposable PostgreSQL fixture only. Never run against a live project.
create role anon nologin;
create role authenticated nologin;
create role service_role nologin;
create schema auth;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
create table public.tasks(id uuid primary key, user_id uuid, deadline timestamptz, completed_at timestamptz);
\ir ../supabase/migrations/202612140002_phone_web_push.sql
insert into auth.users values ('00000000-0000-0000-0000-000000000001'), ('00000000-0000-0000-0000-000000000002');
select set_config('test.uid','00000000-0000-0000-0000-000000000001',false);
select public.upsert_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test', repeat('A',50), repeat('B',20));
do $$ begin
  if not public.revoke_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test') then raise exception 'first revoke failed'; end if;
  if not public.revoke_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test') then raise exception 'repeat revoke failed'; end if;
  perform set_config('test.uid','00000000-0000-0000-0000-000000000002',false);
  if public.revoke_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test') then raise exception 'other user could revoke'; end if;
end $$;
