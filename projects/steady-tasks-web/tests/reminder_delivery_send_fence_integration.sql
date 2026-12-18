-- Runs only inside tests/test_reminder_delivery_send_fence_integration.sh's
-- disposable, local PostgreSQL cluster. Never use on hosted/project databases.
\set ON_ERROR_STOP on

insert into auth.users(id,email_confirmed_at) values
  ('00000000-0000-0000-0000-000000000001',now()),
  ('00000000-0000-0000-0000-000000000002',now()),
  ('00000000-0000-0000-0000-000000000003',now());

-- The browser/service boundary and table ACLs stay as previously configured.
-- Service access to the outbox remains via SECURITY DEFINER RPCs, never direct
-- table grants. Authenticated task privileges remain column/owner restricted.
do $$
declare v_role text; v_priv text;
begin
  if not has_function_privilege('service_role','public.begin_reminder_delivery(uuid,uuid)','EXECUTE') then
    raise exception 'service_role cannot execute begin_reminder_delivery';
  end if;
  if has_function_privilege('anon','public.begin_reminder_delivery(uuid,uuid)','EXECUTE')
     or has_function_privilege('authenticated','public.begin_reminder_delivery(uuid,uuid)','EXECUTE') then
    raise exception 'browser role can execute begin_reminder_delivery';
  end if;
  foreach v_role in array array['anon','authenticated','service_role'] loop
    foreach v_priv in array array['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'] loop
      if has_table_privilege(v_role,'public.reminder_outbox',v_priv)
         or has_table_privilege(v_role,'public.reminder_push_subscriptions',v_priv) then
        raise exception 'retention migration widened direct table grants for role % privilege %',v_role,v_priv;
      end if;
    end loop;
  end loop;
  if not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.tasks'::regclass)
     or not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.reminder_outbox'::regclass)
     or not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.reminder_push_subscriptions'::regclass) then
    raise exception 'task/reminder RLS is not enabled and forced';
  end if;
  if not has_table_privilege('authenticated','public.tasks','SELECT')
     or not has_table_privilege('authenticated','public.tasks','DELETE')
     or not has_column_privilege('authenticated','public.tasks','user_id','INSERT')
     or not has_column_privilege('authenticated','public.tasks','title','INSERT')
     or not has_column_privilege('authenticated','public.tasks','deadline','INSERT')
     or not has_column_privilege('authenticated','public.tasks','title','UPDATE')
     or has_table_privilege('anon','public.tasks','SELECT') then
    raise exception 'retention migration changed the baseline owner-scoped task grants';
  end if;
end $$;

-- A lease that has not crossed begin() is safe to reclaim, and its old token
-- cannot begin or finish after the replacement token is installed.
do $$
declare
  v_task uuid := '10000000-0000-0000-0000-000000000001';
  v_sub uuid;
  v_job uuid;
  v_old_token uuid;
  v_new_token uuid;
  v_ids uuid[];
begin
  insert into public.tasks(id,user_id,title,deadline)
    values(v_task,'00000000-0000-0000-0000-000000000001','lease fencing',now()-interval '1 minute');
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values('00000000-0000-0000-0000-000000000001','https://fcm.googleapis.com/fcm/send/fence',repeat('A',50),repeat('B',20))
    returning id into v_sub;
  if public.enqueue_due_reminders()<>1 then raise exception 'expected one initial enqueue'; end if;
  select id,lease_token into v_job,v_old_token from public.claim_reminder_jobs(10);
  if v_job is null or v_old_token is null then raise exception 'initial claim missing'; end if;
  update public.reminder_outbox set lease_expires_at=now()-interval '1 second' where id=v_job;
  select lease_token into v_new_token from public.claim_reminder_jobs(10) where id=v_job;
  if v_new_token is null or v_new_token=v_old_token then raise exception 'expired leased row was not safely reclaimed with new fencing token'; end if;
  if public.begin_reminder_delivery(v_job,v_old_token) then raise exception 'old lease token crossed send fence'; end if;
  if public.finish_reminder_delivery(v_job,v_old_token) then raise exception 'old lease token finished reclaimed job'; end if;
  if not public.begin_reminder_delivery(v_job,v_new_token) then raise exception 'current valid lease did not cross send fence'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='sending'
      and lease_token=v_new_token and lease_expires_at is not null and attempts=2) then
    raise exception 'sending fence metadata was compacted';
  end if;
  if exists(select 1 from public.claim_reminder_jobs(10) where id=v_job) then raise exception 'sending row was reclaimed before timeout'; end if;

  -- An expired sending row is uncertain, never leased again. Preserve its
  -- token until a late success settles it; sent then compacts atomically.
  update public.reminder_outbox set lease_expires_at=now()-interval '1 second' where id=v_job;
  select array_agg(id) into v_ids from public.claim_reminder_jobs(10);
  if coalesce(v_ids,'{}'::uuid[]) @> array[v_job] then raise exception 'timed-out sending row was re-leased'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='uncertain' and lease_token=v_new_token
      and lease_expires_at is not null and last_error_class='provider_outcome_unknown' and attempts=2) then
    raise exception 'timed-out sending row did not preserve uncertainty/fence metadata';
  end if;
  if not public.finish_reminder_delivery(v_job,v_new_token) then raise exception 'late success could not settle matching uncertain token'; end if;
  if exists(select 1 from public.reminder_outbox where id=v_job and
      (state<>'sent' or lease_token is not null or lease_expires_at is not null or attempts<>0
       or last_error_class is not null or sent_at is not null)) then
    raise exception 'late finish did not persist compact sent state';
  end if;
  if public.finish_reminder_delivery(v_job,v_new_token) then raise exception 'duplicate finish unexpectedly succeeded'; end if;
end $$;

-- Send-side failures remain uncertain even when requested permanent/revoke;
-- no subscription revocation or automatic retry occurs after begin().
do $$
declare
  v_task uuid := '10000000-0000-0000-0000-000000000002';
  v_sub uuid;
  v_job uuid;
  v_token uuid;
  v_outcome text;
begin
  insert into public.tasks(id,user_id,title,deadline)
    values(v_task,'00000000-0000-0000-0000-000000000001','provider ambiguity',now()-interval '1 minute');
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values('00000000-0000-0000-0000-000000000001','https://fcm.googleapis.com/fcm/send/ambiguous',repeat('C',50),repeat('D',20))
    returning id into v_sub;
  perform public.enqueue_due_reminders();
  select c.id,c.lease_token into v_job,v_token from public.claim_reminder_jobs(10) c
    join public.reminder_outbox o on o.id=c.id where o.task_id=v_task;
  select destination_id into v_sub from public.reminder_outbox where id=v_job;
  if not public.begin_reminder_delivery(v_job,v_token) then raise exception 'send-failure fixture could not begin'; end if;
  v_outcome:=public.fail_reminder_delivery(v_job,v_token,'push_provider_transport_error',true,true);
  if v_outcome<>'uncertain' then raise exception 'send-side failure returned %, expected uncertain',v_outcome; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='uncertain' and lease_token=v_token
      and last_error_class='push_provider_transport_error' and attempts=1) then
    raise exception 'send-side failure did not preserve uncertain fence metadata';
  end if;
  if exists(select 1 from public.reminder_push_subscriptions where id=v_sub and revoked_at is not null) then
    raise exception 'ambiguous provider result revoked the subscription';
  end if;
  if exists(select 1 from public.claim_reminder_jobs(10) where id=v_job) then raise exception 'uncertain send-failure was auto-retried'; end if;
end $$;

-- Simulate old terminal metadata on deadlines still inside the 14-day send
-- window. The proposed cleanup is deadline-based at 30 days, not metadata-age.
do $$
declare
  v_sub uuid;
  v_task_sent uuid := '10000000-0000-0000-0000-000000000011';
  v_task_suppressed uuid := '10000000-0000-0000-0000-000000000012';
  v_task_dead uuid := '10000000-0000-0000-0000-000000000013';
  v_sent uuid;
  v_suppressed uuid;
  v_dead uuid;
  v_before bigint;
  v_after bigint;
begin
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values('00000000-0000-0000-0000-000000000001','https://fcm.googleapis.com/fcm/send/retention',repeat('E',50),repeat('F',20))
    returning id into v_sub;
  insert into public.tasks(id,user_id,title,deadline) values
    (v_task_sent,'00000000-0000-0000-0000-000000000001','old sent',now()-interval '10 days'),
    (v_task_suppressed,'00000000-0000-0000-0000-000000000001','old suppressed',now()-interval '10 days'),
    (v_task_dead,'00000000-0000-0000-0000-000000000001','old dead',now()-interval '10 days');
  perform public.enqueue_due_reminders();
  select id into v_sent from public.reminder_outbox where task_id=v_task_sent and destination_id=v_sub;
  select id into v_suppressed from public.reminder_outbox where task_id=v_task_suppressed and destination_id=v_sub;
  select id into v_dead from public.reminder_outbox where task_id=v_task_dead and destination_id=v_sub;
  alter table public.reminder_outbox disable trigger reminder_outbox_compact_terminal_metadata;
  update public.reminder_outbox set state='sent',attempts=4,next_attempt_at=now()-interval '100 days',
    lease_token=gen_random_uuid(),lease_expires_at=now()-interval '100 days',last_error_class='old_sent',
    created_at=now()-interval '100 days',updated_at=now()-interval '100 days',sent_at=now()-interval '100 days' where id=v_sent;
  update public.reminder_outbox set state='suppressed',attempts=4,next_attempt_at=now()-interval '100 days',
    lease_token=gen_random_uuid(),lease_expires_at=now()-interval '100 days',last_error_class='old_suppressed',
    created_at=now()-interval '100 days',updated_at=now()-interval '100 days',sent_at=now()-interval '100 days' where id=v_suppressed;
  update public.reminder_outbox set state='dead',attempts=8,next_attempt_at=now()-interval '100 days',
    lease_token=gen_random_uuid(),lease_expires_at=now()-interval '100 days',last_error_class='old_dead',
    created_at=now()-interval '100 days',updated_at=now()-interval '100 days',sent_at=now()-interval '100 days' where id=v_dead;
  alter table public.reminder_outbox enable trigger reminder_outbox_compact_terminal_metadata;
  select count(*) into v_before from public.reminder_outbox where id in(v_sent,v_suppressed,v_dead);
  perform public.enqueue_due_reminders();
  select count(*) into v_after from public.reminder_outbox where id in(v_sent,v_suppressed,v_dead);
  if v_before<>3 or v_after<>3 then raise exception 'old terminal dedupe keys were removed'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_sent and updated_at<now()-interval '30 days')
     or not exists(select 1 from public.reminder_outbox where id=v_suppressed and updated_at<now()-interval '30 days')
     or not exists(select 1 from public.reminder_outbox where id=v_dead and updated_at<now()-interval '90 days') then
    raise exception 'legacy-age fixture was not preserved before compaction migration';
  end if;
end $$;

-- Completion/deadline changes/revocation are still suppressed. Actual deletion
-- removes the associated key; there is no orphan UUID retained as a tombstone.
do $$
declare
  v_user uuid := '00000000-0000-0000-0000-000000000002';
  v_task_completed uuid := '10000000-0000-0000-0000-000000000021';
  v_task_changed uuid := '10000000-0000-0000-0000-000000000022';
  v_task_revoked uuid := '10000000-0000-0000-0000-000000000023';
  v_task_deleted uuid := '10000000-0000-0000-0000-000000000024';
  v_task_subdeleted uuid := '10000000-0000-0000-0000-000000000025';
  v_sub uuid;
  v_sub_revoked uuid;
  v_sub_deleted uuid;
  v_job uuid;
  v_token uuid;
begin
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values(v_user,'https://fcm.googleapis.com/fcm/send/lifecycle',repeat('G',50),repeat('H',20)) returning id into v_sub;
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values(v_user,'https://fcm.googleapis.com/fcm/send/revoked',repeat('I',50),repeat('J',20)) returning id into v_sub_revoked;
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values(v_user,'https://fcm.googleapis.com/fcm/send/subdeleted',repeat('K',50),repeat('L',20)) returning id into v_sub_deleted;
  insert into public.tasks(id,user_id,title,deadline) values
    (v_task_completed,v_user,'completed',now()-interval '1 minute'),
    (v_task_changed,v_user,'changed',now()-interval '1 minute'),
    (v_task_revoked,v_user,'revoked',now()-interval '1 minute'),
    (v_task_deleted,v_user,'deleted task',now()-interval '1 minute'),
    (v_task_subdeleted,v_user,'deleted subscription',now()-interval '1 minute');
  perform public.enqueue_due_reminders();
  perform public.claim_reminder_jobs(50);

  select id,lease_token into v_job,v_token from public.reminder_outbox
    where task_id=v_task_completed and destination_id=v_sub and state='leased';
  update public.tasks set completed_at=now() where id=v_task_completed;
  if public.prepare_reminder_delivery(v_job,v_token) is not null then raise exception 'completed task returned payload'; end if;
  if public.begin_reminder_delivery(v_job,v_token) then raise exception 'completed task crossed send fence'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='suppressed'
      and attempts=0 and lease_token is null and lease_expires_at is null and last_error_class is null
      and sent_at is null) then raise exception 'completed task did not become compact suppressed key'; end if;

  select id,lease_token into v_job,v_token from public.reminder_outbox
    where task_id=v_task_changed and destination_id=v_sub and state='leased';
  update public.tasks set deadline=now()-interval '2 minutes' where id=v_task_changed;
  if public.prepare_reminder_delivery(v_job,v_token) is not null then raise exception 'changed deadline returned payload'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='suppressed'
      and attempts=0 and lease_token is null and last_error_class is null) then
    raise exception 'changed deadline was not compactly suppressed';
  end if;

  select id,lease_token into v_job,v_token from public.reminder_outbox
    where task_id=v_task_revoked and destination_id=v_sub_revoked and state='leased';
  update public.reminder_push_subscriptions set revoked_at=now() where id=v_sub_revoked;
  if public.prepare_reminder_delivery(v_job,v_token) is not null then raise exception 'revoked subscription returned payload'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='suppressed'
      and attempts=0 and lease_token is null and last_error_class is null) then
    raise exception 'revoked subscription did not compact suppression row';
  end if;
  update public.reminder_push_subscriptions set revoked_at=null where id=v_sub_revoked;
  perform public.enqueue_due_reminders();
  if (select count(*) from public.reminder_outbox where task_id=v_task_revoked
       and scheduled_deadline=(select deadline from public.tasks where id=v_task_revoked)
       and destination_id=v_sub_revoked)<>1 then
    raise exception 'reactivated existing subscription bypassed its retained dedupe key';
  end if;

  select id into v_job from public.reminder_outbox where task_id=v_task_deleted and destination_id=v_sub;
  delete from public.tasks where id=v_task_deleted;
  if exists(select 1 from public.reminder_outbox where task_id=v_task_deleted) then
    raise exception 'task deletion did not cascade its dedupe rows';
  end if;
  delete from public.reminder_push_subscriptions where id=v_sub_deleted;
  if exists(select 1 from public.reminder_outbox where destination_id=v_sub_deleted) then
    raise exception 'subscription deletion did not cascade its dedupe rows';
  end if;

  -- Account deletion cascades through tasks and subscriptions and clears every
  -- outbox record for that account.
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values('00000000-0000-0000-0000-000000000003','https://fcm.googleapis.com/fcm/send/account-delete',repeat('M',50),repeat('N',20));
  insert into public.tasks(id,user_id,title,deadline)
    values('10000000-0000-0000-0000-000000000026','00000000-0000-0000-0000-000000000003','account delete',now()-interval '1 minute');
  perform public.enqueue_due_reminders();
  if not exists(select 1 from public.reminder_outbox where task_id='10000000-0000-0000-0000-000000000026') then
    raise exception 'account-delete fixture was not enqueued';
  end if;
  delete from auth.users where id='00000000-0000-0000-0000-000000000003';
  if exists(select 1 from public.reminder_outbox where task_id='10000000-0000-0000-0000-000000000026')
     or exists(select 1 from public.tasks where user_id='00000000-0000-0000-0000-000000000003')
     or exists(select 1 from public.reminder_push_subscriptions where user_id='00000000-0000-0000-0000-000000000003') then
    raise exception 'account deletion retained task/subscription/reminder data';
  end if;
end $$;

-- A live sending row keeps its fence while parents exist; parent deletion is
-- authoritative and cascades it away under the approved removal policy.
do $$
declare
  v_user uuid := '00000000-0000-0000-0000-000000000002';
  v_task uuid := '10000000-0000-0000-0000-000000000031';
  v_sub uuid;
  v_job uuid;
  v_token uuid;
begin
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values(v_user,'https://fcm.googleapis.com/fcm/send/in-progress-delete',repeat('P',50),repeat('Q',20)) returning id into v_sub;
  insert into public.tasks(id,user_id,title,deadline) values(v_task,v_user,'in progress delete',now()-interval '1 minute');
  perform public.enqueue_due_reminders();
  select c.id,c.lease_token into v_job,v_token from public.claim_reminder_jobs(50) c
    join public.reminder_outbox o on o.id=c.id where o.task_id=v_task;
  if not public.begin_reminder_delivery(v_job,v_token) then raise exception 'sending fixture could not cross fence'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='sending'
       and lease_token=v_token and lease_expires_at is not null and attempts=1) then
    raise exception 'sending fence metadata was compacted';
  end if;
  delete from public.tasks where id=v_task;
  if exists(select 1 from public.reminder_outbox where id=v_job) then
    raise exception 'task deletion did not remove in-progress row under approved cascade policy';
  end if;
end $$;

select 'PASS: send fence, timeout uncertainty, terminal compaction, no automatic retry, task/subscription/account cascades, and service-only RPC grants.' as result;
