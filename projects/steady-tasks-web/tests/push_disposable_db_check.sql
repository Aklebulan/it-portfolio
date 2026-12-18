-- Local disposable PostgreSQL fixture only. Never run against a live project.
\set ON_ERROR_STOP on
create role anon nologin;
create role authenticated nologin;
create role service_role nologin;
create schema auth;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
create table public.tasks(id uuid primary key, user_id uuid, deadline timestamptz, completed_at timestamptz);
\ir ../supabase/migrations/202612140002_phone_web_push.sql
\ir ../supabase/migrations/202612170001_prepare_reminder_delivery_owner_guard.sql
insert into auth.users values ('00000000-0000-0000-0000-000000000001'), ('00000000-0000-0000-0000-000000000002');
select set_config('test.uid','00000000-0000-0000-0000-000000000001',false);
select public.upsert_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test', repeat('A',50), repeat('B',20));
do $$ begin
  if not public.revoke_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test') then raise exception 'first revoke failed'; end if;
  if not public.revoke_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test') then raise exception 'repeat revoke failed'; end if;
  perform set_config('test.uid','00000000-0000-0000-0000-000000000002',false);
  if public.revoke_reminder_push_subscription('https://fcm.googleapis.com/fcm/send/test') then raise exception 'other user could revoke'; end if;
end $$;
do $$
declare
  v_task uuid := gen_random_uuid();
  v_destination uuid;
  v_job uuid := gen_random_uuid();
  v_token uuid := gen_random_uuid();
begin
  insert into public.tasks(id,user_id,deadline)
    values(v_task,'00000000-0000-0000-0000-000000000001',now()-interval '1 minute');
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values('00000000-0000-0000-0000-000000000002','https://fcm.googleapis.com/fcm/send/other-user',repeat('C',50),repeat('D',20))
    returning id into v_destination;
  insert into public.reminder_outbox(id,task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select v_job,v_task,t.deadline,v_destination,'leased',v_token,now()+interval '5 minutes'
    from public.tasks t where t.id=v_task;
  if public.prepare_reminder_delivery(v_job,v_token) is not null then
    raise exception 'cross-user reminder returned a delivery payload';
  end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='suppressed') then
    raise exception 'cross-user reminder was not suppressed';
  end if;
  -- A same-owner job must still reach the delivery preparation step.
  v_task := gen_random_uuid();
  v_job := gen_random_uuid();
  v_token := gen_random_uuid();
  insert into public.tasks(id,user_id,deadline)
    values(v_task,'00000000-0000-0000-0000-000000000002',now()-interval '1 minute');
  insert into public.reminder_outbox(id,task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select v_job,v_task,t.deadline,v_destination,'leased',v_token,now()+interval '5 minutes'
    from public.tasks t where t.id=v_task;
  if public.prepare_reminder_delivery(v_job,v_token) is null then
    raise exception 'same-owner reminder was incorrectly suppressed';
  end if;
end $$;
