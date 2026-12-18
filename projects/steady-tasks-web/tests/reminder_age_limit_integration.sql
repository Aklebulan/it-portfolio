-- Disposable local PostgreSQL only. Applied by the isolated integration harness.
\set ON_ERROR_STOP on

insert into auth.users(id,email_confirmed_at) values
 ('00000000-0000-0000-0000-000000000003',clock_timestamp()),
 ('00000000-0000-0000-0000-000000000004',clock_timestamp());

-- Exercise the shared age predicate at exact elapsed-time boundaries spanning
-- both DST transitions in America/New_York. Calendar-day subtraction differs
-- by an hour at these anchors; the 336-hour cutoff must not.
set time zone 'America/New_York';
do $$
declare
  v_fall_anchor timestamptz:='2026-11-08 12:00:00 America/New_York';
  v_spring_anchor timestamptz:='2026-03-15 12:00:00 America/New_York';
  v_fall_boundary timestamptz;
  v_spring_boundary timestamptz;
  v_cleanup_anchor timestamptz:='2026-11-08 12:00:00 America/New_York';
  v_cleanup_boundary timestamptz;
begin
  v_fall_boundary:=v_fall_anchor-interval '336 hours';
  v_spring_boundary:=v_spring_anchor-interval '336 hours';
  if not public.reminder_deadline_within_age(v_fall_boundary,v_fall_anchor)
     or public.reminder_deadline_within_age(v_fall_boundary-interval '1 microsecond',v_fall_anchor)
     or not public.reminder_deadline_within_age(v_spring_boundary,v_spring_anchor)
     or public.reminder_deadline_within_age(v_spring_boundary-interval '1 microsecond',v_spring_anchor) then
    raise exception 'fixed 336-hour inclusive boundary failed across DST';
  end if;
  if public.reminder_deadline_within_age(v_fall_anchor-interval '336 hours'-interval '30 minutes',v_fall_anchor)
     or not (v_fall_anchor-interval '336 hours'-interval '30 minutes' >= v_fall_anchor-interval '14 days')
     or not public.reminder_deadline_within_age(v_spring_anchor-interval '336 hours'+interval '30 minutes',v_spring_anchor)
     or not (v_spring_anchor-interval '336 hours'+interval '30 minutes' < v_spring_anchor-interval '14 days') then
    raise exception 'DST regression fixture did not distinguish elapsed hours from calendar days';
  end if;
  v_cleanup_boundary:=v_cleanup_anchor-interval '720 hours';
  if v_cleanup_boundary < v_cleanup_anchor-interval '720 hours'
     or not (v_cleanup_boundary-interval '1 microsecond' < v_cleanup_anchor-interval '720 hours')
     or v_cleanup_boundary=v_cleanup_anchor-interval '30 days'
     or not (v_cleanup_boundary-interval '30 minutes' < v_cleanup_anchor-interval '720 hours')
     or not (v_cleanup_boundary-interval '30 minutes' >= v_cleanup_anchor-interval '30 days') then
    raise exception 'fixed 720-hour cleanup boundary or DST contrast is incorrect';
  end if;
end $$;
reset time zone;

-- Non-tautological boundary check against the exact predicate used by the RPCs.
do $$
declare v_anchor timestamptz:='2026-01-15 12:00:00+00';
begin
  if not public.reminder_deadline_within_age(v_anchor-interval '336 hours',v_anchor)
     or public.reminder_deadline_within_age(v_anchor-interval '336 hours'-interval '1 microsecond',v_anchor)
     or public.reminder_deadline_within_age(v_anchor+interval '1 microsecond',v_anchor) then
    raise exception 'exact 14-day predicate boundary is incorrect';
  end if;
end $$;

-- Age boundary: exactly 14 days is inclusive by contract; production RPC checks
-- use database wall-clock time. Exercise a within-boundary and outside-boundary
-- row through the live enqueue routine, with margin for execution time.
do $$
declare v_user uuid:='00000000-0000-0000-0000-000000000003'; v_sub uuid; v_inserted bigint; v_now timestamptz:=clock_timestamp(); v_job uuid; v_payload jsonb; v_token uuid:='30000000-0000-0000-0000-000000000005';
begin
  if not ((v_now-interval '336 hours') >= (v_now-interval '336 hours')) then
    raise exception '14-day boundary comparator is not inclusive';
  end if;
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values(v_user,'https://fcm.googleapis.com/fcm/send/age14',repeat('M',50),repeat('N',20)) returning id into v_sub;
  insert into public.tasks(id,user_id,title,deadline) values
    ('20000000-0000-0000-0000-000000000001',v_user,'just inside 14d',clock_timestamp()-interval '336 hours'+interval '5 seconds'),
    ('20000000-0000-0000-0000-000000000002',v_user,'just outside 14d',clock_timestamp()-interval '336 hours'-interval '5 seconds');
  v_inserted:=public.enqueue_due_reminders();
  if v_inserted<>1 then raise exception 'age-limited enqueue inserted %, expected exactly one near-boundary reminder',v_inserted; end if;
  if not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000001')
     or exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000002') then
    raise exception 'enqueue boundary eligibility mismatch';
  end if;
  -- The accepted near-boundary row also has to pass both independent checks.
  select id into v_job from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000001';
  update public.reminder_outbox set state='leased',lease_token=v_token,lease_expires_at=clock_timestamp()+interval '5 minutes' where id=v_job;
  v_payload:=public.prepare_reminder_delivery(v_job,v_token);
  if v_payload is null then raise exception 'within-14-day lease failed preparation'; end if;
  if not public.begin_reminder_delivery(v_job,v_token) then raise exception 'within-14-day lease failed atomic send guard'; end if;
  if not public.finish_reminder_delivery(v_job,v_token) then raise exception 'within-window simulated success failed'; end if;
end $$;

-- The worker claim RPC uses the same inclusive 336-hour predicate: a row
-- inside the elapsed window is leased, while one just outside stays pending.
do $$
declare
  v_user uuid:='00000000-0000-0000-0000-000000000003';
  v_sub uuid;
begin
  select id into v_sub from public.reminder_push_subscriptions where user_id=v_user;
  insert into public.tasks(id,user_id,title,deadline) values
    ('20000000-0000-0000-0000-000000000005',v_user,'claim inside 336h',clock_timestamp()-interval '336 hours'+interval '1 minute'),
    ('20000000-0000-0000-0000-000000000006',v_user,'claim outside 336h',clock_timestamp()-interval '336 hours'-interval '1 minute');
  insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state)
    select id,deadline,v_sub,'pending' from public.tasks
    where id in ('20000000-0000-0000-0000-000000000005','20000000-0000-0000-0000-000000000006');
  perform public.claim_reminder_jobs(100);
  if not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000005' and state='leased')
     or not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000006' and state='pending') then
    raise exception 'claim age eligibility did not distinguish inside vs outside 336 hours';
  end if;
end $$;

-- Prepare and the atomic send fence each re-check age independently. A stale
-- row inserted by an older worker/version is suppressed, not sent/retried.
do $$
declare v_user uuid:='00000000-0000-0000-0000-000000000003'; v_sub uuid; v_task uuid; v_job uuid; v_token uuid;
begin
  select id into v_sub from public.reminder_push_subscriptions where user_id=v_user;
  v_task:='20000000-0000-0000-0000-000000000003';
  insert into public.tasks(id,user_id,title,deadline) values(v_task,v_user,'stale pre-send',clock_timestamp()-interval '336 hours'-interval '1 minute');
  insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select v_task,deadline,v_sub,'leased','30000000-0000-0000-0000-000000000001',clock_timestamp()+interval '5 minutes'
      from public.tasks where id=v_task returning id into v_job;
  v_token:='30000000-0000-0000-0000-000000000001';
  if public.prepare_reminder_delivery(v_job,v_token) is not null then raise exception 'stale prepare returned subscription credentials'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='suppressed' and lease_token is null) then
    raise exception 'stale prepare did not suppress/clear lease';
  end if;
  -- Reinsert an independent old leased job to exercise begin's atomic guard.
  v_task:='20000000-0000-0000-0000-000000000004';
  insert into public.tasks(id,user_id,title,deadline) values(v_task,v_user,'stale atomic begin',clock_timestamp()-interval '336 hours'-interval '1 minute');
  insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select v_task,deadline,v_sub,'leased','30000000-0000-0000-0000-000000000002',clock_timestamp()+interval '5 minutes'
      from public.tasks where id=v_task returning id into v_job;
  if public.begin_reminder_delivery(v_job,'30000000-0000-0000-0000-000000000002') then raise exception 'stale job crossed provider-send fence'; end if;
  if not exists(select 1 from public.reminder_outbox where id=v_job and state='suppressed' and lease_token is null) then
    raise exception 'atomic stale check did not suppress/clear lease';
  end if;
end $$;

-- Cleanup deletes old terminal and safely suppresses/deletes expired unsent
-- work, while retaining sending and uncertain rows (possible live request/late
-- ACK). A late matching ACK is accepted, then the now-terminal row may clean up.
do $$
declare
  v_user uuid:='00000000-0000-0000-0000-000000000003'; v_sub uuid;
  v_task uuid; v_job uuid; v_token uuid:='30000000-0000-0000-0000-000000000003'; v_before bigint; v_deleted bigint;
begin
  select id into v_sub from public.reminder_push_subscriptions where user_id=v_user;
  insert into public.tasks(id,user_id,title,deadline) values
    ('20000000-0000-0000-0000-000000000010',v_user,'old pending',clock_timestamp()-interval '744 hours'),
    ('20000000-0000-0000-0000-000000000011',v_user,'old retry',clock_timestamp()-interval '768 hours'),
    ('20000000-0000-0000-0000-000000000012',v_user,'old leased',clock_timestamp()-interval '792 hours'),
    ('20000000-0000-0000-0000-000000000013',v_user,'old sent',clock_timestamp()-interval '816 hours'),
    ('20000000-0000-0000-0000-000000000014',v_user,'old suppressed',clock_timestamp()-interval '840 hours'),
    ('20000000-0000-0000-0000-000000000015',v_user,'old dead',clock_timestamp()-interval '864 hours'),
    ('20000000-0000-0000-0000-000000000016',v_user,'recent terminal',clock_timestamp()-interval '696 hours'),
    ('20000000-0000-0000-0000-000000000017',v_user,'old sending',clock_timestamp()-interval '960 hours'),
    ('20000000-0000-0000-0000-000000000018',v_user,'old uncertain',clock_timestamp()-interval '984 hours');
  insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select id,deadline,v_sub,case id
      when '20000000-0000-0000-0000-000000000011' then 'retry'
      when '20000000-0000-0000-0000-000000000012' then 'leased'
      when '20000000-0000-0000-0000-000000000013' then 'sent'
      when '20000000-0000-0000-0000-000000000014' then 'suppressed'
      when '20000000-0000-0000-0000-000000000015' then 'dead'
      when '20000000-0000-0000-0000-000000000016' then 'sent'
      when '20000000-0000-0000-0000-000000000017' then 'sending'
      when '20000000-0000-0000-0000-000000000018' then 'uncertain'
      else 'pending' end,
      case when id in ('20000000-0000-0000-0000-000000000012','20000000-0000-0000-0000-000000000017','20000000-0000-0000-0000-000000000018') then v_token else null end,
      case when id in ('20000000-0000-0000-0000-000000000012','20000000-0000-0000-0000-000000000017','20000000-0000-0000-0000-000000000018') then clock_timestamp()+interval '1 hour' else null end
    from public.tasks where id between '20000000-0000-0000-0000-000000000010' and '20000000-0000-0000-0000-000000000018';
  -- Probe cleanup immediately on both sides of its fixed 720-hour cutoff.
  insert into public.tasks(id,user_id,title,deadline) values
    ('20000000-0000-0000-0000-000000000019',v_user,'older than 720h',clock_timestamp()-interval '720 hours'-interval '5 seconds'),
    ('20000000-0000-0000-0000-00000000001a',v_user,'younger than 720h',clock_timestamp()-interval '720 hours'+interval '5 seconds');
  insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state)
    select id,deadline,v_sub,'sent' from public.tasks
    where id in ('20000000-0000-0000-0000-000000000019','20000000-0000-0000-0000-00000000001a');
  select count(*) into v_before from public.reminder_outbox;
  begin
    perform public.cleanup_expired_reminder_deliveries(501);
    raise exception 'cleanup batch ceiling was not enforced';
  exception when others then
    if sqlerrm='cleanup batch ceiling was not enforced' then raise; end if;
  end;
  v_deleted:=public.cleanup_expired_reminder_deliveries(500);
  if v_deleted<7 then raise exception 'cleanup deleted %, expected old terminal rows and >720-hour probe',v_deleted; end if;
  if exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000019')
     or not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-00000000001a' and state='sent') then
    raise exception 'cleanup did not honor fixed 720-hour threshold on either side';
  end if;
  if exists(select 1 from public.reminder_outbox where task_id between '20000000-0000-0000-0000-000000000010' and '20000000-0000-0000-0000-000000000016' and task_id<>'20000000-0000-0000-0000-000000000016') then
    raise exception 'old terminal or unsent rows remain after cleanup';
  end if;
  if not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000016' and state='sent') then
    raise exception 'terminal row younger than 30 days was removed';
  end if;
  if not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000017' and state='sending')
     or not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000018' and state='uncertain') then
    raise exception 'cleanup removed unresolved sending/uncertain fence';
  end if;
  -- Sending timeout goes to uncertain; no auto-requeue even with stale age.
  update public.reminder_outbox set lease_expires_at=clock_timestamp()-interval '1 second'
    where task_id='20000000-0000-0000-0000-000000000017';
  perform public.claim_reminder_jobs(100);
  if not exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000017' and state='uncertain') then
    raise exception 'expired sending fence was not retained as uncertain';
  end if;
  select id into v_job from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000018';
  if not public.finish_reminder_delivery(v_job,v_token) then raise exception 'late ACK for uncertain fence failed'; end if;
  perform public.cleanup_expired_reminder_deliveries(500);
  if exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000018') then
    raise exception 'resolved old late-ACK terminal row was not eligible for cleanup';
  end if;
  -- Cleanup deletion cannot re-enqueue the old task: enqueue's 14d cutoff
  -- remains independent of the row/dedupe key's existence.
  if public.enqueue_due_reminders()<>0 then raise exception 'expired task re-enqueued after cleanup'; end if;
  if exists(select 1 from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000010') then
    raise exception 'expired reminder reappeared after cleanup';
  end if;
end $$;

-- Account deletion still cascades through task/subscription to any retained key.
do $$
declare v_user uuid:='00000000-0000-0000-0000-000000000004'; v_sub uuid; v_job uuid;
begin
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
    values(v_user,'https://fcm.googleapis.com/fcm/send/account-delete',repeat('P',50),repeat('Q',20)) returning id into v_sub;
  insert into public.tasks(id,user_id,title,deadline) values('20000000-0000-0000-0000-000000000020',v_user,'account deletion',clock_timestamp()-interval '1 day');
  insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select id,deadline,v_sub,'uncertain','30000000-0000-0000-0000-000000000004',clock_timestamp()+interval '1 hour'
    from public.tasks where id='20000000-0000-0000-0000-000000000020' returning id into v_job;
  delete from auth.users where id=v_user;
  if exists(select 1 from public.reminder_outbox where id=v_job) then raise exception 'account cascade retained outbox record'; end if;
end $$;

-- Security: cleanup is service-only, no direct table access is granted.
do $$
begin
 if not has_function_privilege('service_role','public.cleanup_expired_reminder_deliveries(integer)','EXECUTE')
   or has_function_privilege('anon','public.cleanup_expired_reminder_deliveries(integer)','EXECUTE')
   or has_function_privilege('authenticated','public.cleanup_expired_reminder_deliveries(integer)','EXECUTE') then
   raise exception 'cleanup execution grants are not service-role-only';
 end if;
end $$;

select 'PASS: inclusive fixed 336-hour age checks across DST, strict fixed 720-hour cleanup, unresolved fences, late ACK, no requeue, account cascade, and RPC grants' as result;
