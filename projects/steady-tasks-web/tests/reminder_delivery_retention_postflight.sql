-- Runs only in the disposable local PostgreSQL harness after migration 003.
\set ON_ERROR_STOP on

do $$
declare
  v_ids uuid[] := array[
    '10000000-0000-0000-0000-000000000011'::uuid,
    '10000000-0000-0000-0000-000000000012'::uuid,
    '10000000-0000-0000-0000-000000000013'::uuid
  ];
  v_before bigint;
  v_after bigint;
  v_claimed uuid[];
  v_enqueue_source text;
begin
  if (select count(*) from public.reminder_outbox where task_id=any(v_ids)
      and state in ('sent','suppressed','dead'))<>3 then
    raise exception 'migration compaction removed an old sent/suppressed/dead key';
  end if;
  if exists(select 1 from public.reminder_outbox where task_id=v_ids[1] and state='sent'
      and (attempts<>0 or lease_token is not null or lease_expires_at is not null
        or last_error_class is not null or sent_at is not null
        or created_at<now()-interval '1 minute' or updated_at<now()-interval '1 minute')) then
    raise exception 'old sent row did not compact or changed its terminal state/key';
  end if;
  if exists(select 1 from public.reminder_outbox where task_id=v_ids[2] and state='suppressed'
      and (attempts<>0 or lease_token is not null or lease_expires_at is not null
        or last_error_class is not null or sent_at is not null)) then
    raise exception 'old suppressed row did not compact or changed its terminal state/key';
  end if;
  if exists(select 1 from public.reminder_outbox where task_id=v_ids[3] and state='dead'
      and (attempts<>0 or lease_token is not null or lease_expires_at is not null
        or last_error_class is not null or sent_at is not null)) then
    raise exception 'old dead row did not compact or changed its terminal state/key';
  end if;

  select count(*) into v_before from public.reminder_outbox where task_id=any(v_ids);
  perform public.enqueue_due_reminders();
  select count(*) into v_after from public.reminder_outbox where task_id=any(v_ids);
  if v_before<>v_after then raise exception 'compacted key caused an automatic duplicate enqueue'; end if;
  select array_agg(id) into v_claimed from public.claim_reminder_jobs(100);
  if coalesce(v_claimed,'{}'::uuid[]) &&
      (select array_agg(id) from public.reminder_outbox where task_id=any(v_ids)
        and state in ('sent','suppressed','dead')) then
    raise exception 'compacted terminal row became claimable';
  end if;

  select pg_get_functiondef('public.enqueue_due_reminders()'::regprocedure) into v_enqueue_source;
  if v_enqueue_source ilike '%delete from public.reminder_outbox%' then
    raise exception 'enqueue function still contains age-based outbox deletion';
  end if;
  if (select count(*) from pg_constraint where conrelid='public.reminder_outbox'::regclass
      and contype='f' and confdeltype='c'
      and ((conname='reminder_outbox_task_id_fkey' and confrelid='public.tasks'::regclass)
        or (conname='reminder_outbox_destination_id_fkey' and confrelid='public.reminder_push_subscriptions'::regclass)))<>2 then
    raise exception 'expected task and subscription cascading FKs are missing';
  end if;
  if not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.reminder_outbox'::regclass) then
    raise exception 'outbox RLS state changed';
  end if;
end $$;

select 'PASS: old terminal keys compacted in place, deduplicated, non-claimable, and parent-cascaded with no TTL.' as result;
