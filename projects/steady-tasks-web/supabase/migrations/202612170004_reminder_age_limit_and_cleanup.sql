-- Local candidate only: enforce a 14-day maximum reminder age and provide
-- bounded cleanup. Apply after 202612170003_reminder_delivery_retention_compaction.sql.
-- 14-day boundary is inclusive and measured as fixed elapsed time: deadline >=
-- the database wall-clock instant captured for that check minus 336 hours.
-- Cleanup is a proposed fixed 720 hours after scheduled_deadline, not approved
-- for deployment. Calendar-day intervals are intentionally avoided across DST.
-- sending/uncertain rows are never deleted: external outcome and late ACK may
-- remain unresolved indefinitely. They require explicit operator resolution.

begin;

do $preflight$
declare
  v_fn oid;
  v_bad integer;
  v_owner oid;
begin
  if to_regclass('public.reminder_outbox') is null
     or to_regclass('public.tasks') is null
     or to_regclass('public.reminder_push_subscriptions') is null then
    raise exception 'refusing age-limit migration: expected reminder tables are missing';
  end if;

  with expected(rel_name, col_name, typ) as (values
    ('public.tasks','id','uuid'::regtype),
    ('public.tasks','user_id','uuid'::regtype),
    ('public.tasks','deadline','timestamp with time zone'::regtype),
    ('public.tasks','completed_at','timestamp with time zone'::regtype),
    ('public.reminder_push_subscriptions','id','uuid'::regtype),
    ('public.reminder_push_subscriptions','user_id','uuid'::regtype),
    ('public.reminder_push_subscriptions','revoked_at','timestamp with time zone'::regtype),
    ('public.reminder_outbox','id','uuid'::regtype),
    ('public.reminder_outbox','task_id','uuid'::regtype),
    ('public.reminder_outbox','scheduled_deadline','timestamp with time zone'::regtype),
    ('public.reminder_outbox','destination_id','uuid'::regtype),
    ('public.reminder_outbox','state','text'::regtype),
    ('public.reminder_outbox','attempts','integer'::regtype),
    ('public.reminder_outbox','next_attempt_at','timestamp with time zone'::regtype),
    ('public.reminder_outbox','lease_token','uuid'::regtype),
    ('public.reminder_outbox','lease_expires_at','timestamp with time zone'::regtype),
    ('public.reminder_outbox','last_error_class','text'::regtype),
    ('public.reminder_outbox','created_at','timestamp with time zone'::regtype),
    ('public.reminder_outbox','updated_at','timestamp with time zone'::regtype),
    ('public.reminder_outbox','sent_at','timestamp with time zone'::regtype)
  ) select count(*) into v_bad from expected e
    left join pg_attribute a on a.attrelid=to_regclass(e.rel_name)
      and a.attname=e.col_name and a.attnum>0 and not a.attisdropped
    where a.attname is null or a.atttypid<>e.typ;
  if v_bad<>0 then raise exception 'refusing age-limit migration: required reminder schema differs'; end if;

  -- Reject missing/changed RPC signatures or security posture before replacement.
  if to_regprocedure('public.enqueue_due_reminders()') is null
     or to_regprocedure('public.claim_reminder_jobs(integer)') is null
     or to_regprocedure('public.prepare_reminder_delivery(uuid,uuid)') is null
     or to_regprocedure('public.begin_reminder_delivery(uuid,uuid)') is null
     or to_regprocedure('public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)') is null then
    raise exception 'refusing age-limit migration: expected reminder RPC is missing';
  end if;
  -- Only replace the exact audited migration-003 source and its owner. This
  -- prevents a same-signature but unexpected body from being silently overwritten.
  if (select md5(prosrc) from pg_proc where oid='public.enqueue_due_reminders()'::regprocedure) <> 'be4153827a0f6a19ba43bf2f475ba520'
     or (select md5(prosrc) from pg_proc where oid='public.claim_reminder_jobs(integer)'::regprocedure) <> '37fb397b157873ce2294e0da02a814b1'
     or (select md5(prosrc) from pg_proc where oid='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure) <> '33945bea28ca37f0bbe3b3c1261cb467'
     or (select md5(prosrc) from pg_proc where oid='public.begin_reminder_delivery(uuid,uuid)'::regprocedure) <> 'cdbce15314a0b86eabf086c18d3a5071'
     or (select md5(prosrc) from pg_proc where oid='public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure) <> '3c2954a7363aff43739ceb225a3aed59' then
    raise exception 'refusing age-limit migration: pre-004 reminder RPC source differs from audited migration 003';
  end if;
  select proowner into v_owner from pg_proc where oid='public.enqueue_due_reminders()'::regprocedure;
  if v_owner <> current_user::regrole::oid
     or exists(select 1 from pg_proc where oid in (
       'public.enqueue_due_reminders()'::regprocedure,'public.claim_reminder_jobs(integer)'::regprocedure,
       'public.prepare_reminder_delivery(uuid,uuid)'::regprocedure,'public.begin_reminder_delivery(uuid,uuid)'::regprocedure,
       'public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure
     ) and proowner<>v_owner) then
    raise exception 'refusing age-limit migration: reminder RPC owners differ from expected migration owner';
  end if;

  if not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.tasks'::regclass)
     or not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.reminder_outbox'::regclass)
     or not (select relrowsecurity and relforcerowsecurity from pg_class where oid='public.reminder_push_subscriptions'::regclass) then
    raise exception 'refusing age-limit migration: task/reminder tables must retain enabled and forced RLS';
  end if;

  foreach v_fn in array array[
    'public.enqueue_due_reminders()'::regprocedure,
    'public.claim_reminder_jobs(integer)'::regprocedure,
    'public.prepare_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.begin_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure
  ] loop
    if not (select p.prosecdef and p.prolang=(select oid from pg_language where lanname='plpgsql')
            and case when v_fn='public.enqueue_due_reminders()'::regprocedure
                then p.proconfig @> array['search_path=pg_catalog, public, auth']::text[]
              when v_fn='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure
                then p.proconfig @> array['search_path=pg_catalog, public, auth']::text[]
              else p.proconfig @> array['search_path=pg_catalog, public']::text[] end
            from pg_proc p where p.oid=v_fn)
       or not has_function_privilege('service_role',v_fn,'EXECUTE')
       or has_function_privilege('anon',v_fn,'EXECUTE')
       or has_function_privilege('authenticated',v_fn,'EXECUTE')
       or exists(select 1 from pg_proc p, lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
         where p.oid=v_fn and a.privilege_type='EXECUTE'
           and a.grantee not in (p.proowner,'service_role'::regrole::oid))
       or not exists(select 1 from pg_proc p, lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
         where p.oid=v_fn and a.grantee='service_role'::regrole::oid
           and a.privilege_type='EXECUTE' and not a.is_grantable) then
      raise exception 'refusing age-limit migration: unexpected RPC security, search_path, or grants for %',v_fn::regprocedure;
    end if;
  end loop;

  if not exists(select 1 from pg_constraint c where c.conrelid='public.reminder_outbox'::regclass
      and c.contype='u' and not c.condeferrable and array_length(c.conkey,1)=3
      and (select array_agg(a.attname::text order by a.attname::text) from unnest(c.conkey) k(attnum)
           join pg_attribute a on a.attrelid=c.conrelid and a.attnum=k.attnum)
          =array['destination_id','scheduled_deadline','task_id']::text[]) then
    raise exception 'refusing age-limit migration: immediate dedupe unique constraint is missing';
  end if;
  if (select count(*) from pg_constraint c where c.conrelid='public.reminder_outbox'::regclass
      and c.contype='f' and c.convalidated and c.confdeltype='c'
      and ((c.conname='reminder_outbox_task_id_fkey' and c.confrelid='public.tasks'::regclass)
        or (c.conname='reminder_outbox_destination_id_fkey' and c.confrelid='public.reminder_push_subscriptions'::regclass)))<>2 then
    raise exception 'refusing age-limit migration: validated task/subscription cascade constraints differ';
  end if;
  if not exists(select 1 from pg_trigger where tgrelid='public.reminder_outbox'::regclass
      and tgname='reminder_outbox_compact_terminal_metadata' and not tgisinternal and tgenabled<>'D') then
    raise exception 'refusing age-limit migration: terminal compaction trigger is missing or disabled';
  end if;
  -- Never replace an unknown existing routine: CREATE OR REPLACE can retain
  -- unexpected EXECUTE grants. This one-shot migration fails closed on rerun.
  if to_regprocedure('public.cleanup_expired_reminder_deliveries(integer)') is not null then
    raise exception 'refusing age-limit migration: cleanup RPC already exists; inspect owner/source/ACL manually';
  end if;
  if to_regprocedure('public.reminder_deadline_within_age(timestamp with time zone,timestamp with time zone)') is not null then
    raise exception 'refusing age-limit migration: age predicate helper already exists';
  end if;
end
$preflight$;

-- Save function owner/ACL/config across CREATE OR REPLACE; this is a transaction-
-- local snapshot and is dropped automatically when the migration commits.
create temporary table reminder_age_rpc_snapshot (
  oid oid primary key, proowner oid not null, proacl aclitem[], proconfig text[]
) on commit drop;
insert into reminder_age_rpc_snapshot(oid,proowner,proacl,proconfig)
select p.oid,p.proowner,p.proacl,p.proconfig from pg_proc p where p.oid in (
  'public.enqueue_due_reminders()'::regprocedure,
  'public.claim_reminder_jobs(integer)'::regprocedure,
  'public.prepare_reminder_delivery(uuid,uuid)'::regprocedure,
  'public.begin_reminder_delivery(uuid,uuid)'::regprocedure,
  'public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure
);

-- Central predicate so every gate and exact-boundary test use the same rule.
-- It is an internal helper: browser/service callers cannot invoke it directly.
create function public.reminder_deadline_within_age(p_deadline timestamptz,p_checked_at timestamptz)
returns boolean language sql immutable set search_path=pg_catalog as $$
  select p_deadline<=p_checked_at and p_deadline>=p_checked_at-interval '336 hours'
$$;
revoke all on function public.reminder_deadline_within_age(timestamptz,timestamptz) from public,anon,authenticated,service_role;

-- Enqueue only tasks due within the inclusive 14-day age window. Capture one
-- wall-clock instant per invocation (not transaction-start now()) so both sides
-- of the inclusive boundary use exactly the same comparison instant.
create or replace function public.enqueue_due_reminders() returns bigint
language plpgsql security definer set search_path=pg_catalog,public,auth as $$
declare
  v_inserted bigint;
  v_checked_at timestamptz := clock_timestamp();
begin
  with candidates as (
    select t.id task_id,t.deadline,s.id destination_id
    from public.tasks t
    join public.reminder_push_subscriptions s on s.user_id=t.user_id and s.revoked_at is null
    where t.completed_at is null and public.reminder_deadline_within_age(t.deadline,v_checked_at)
  ), inserted as (
    insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id)
    select task_id,deadline,destination_id from candidates
    on conflict(task_id,scheduled_deadline,destination_id) do nothing returning 1
  ) select count(*) into v_inserted from inserted;
  return v_inserted;
end $$;

-- Do not hand stale pending/retry/leased jobs to a worker, even before cleanup.
-- Expired leased rows are only reclaimable while still within the age window.
create or replace function public.claim_reminder_jobs(p_limit integer default 50)
returns table(id uuid,lease_token uuid) language plpgsql security definer set search_path=pg_catalog,public as $$
begin
  if p_limit is null or p_limit<1 or p_limit>100 then raise exception 'invalid batch size'; end if;
  update public.reminder_outbox q set state='uncertain',last_error_class='provider_outcome_unknown',updated_at=clock_timestamp()
    where q.state='sending' and q.lease_expires_at<=clock_timestamp();
  return query with chosen as (
    select q.id from public.reminder_outbox q
    where public.reminder_deadline_within_age(q.scheduled_deadline,clock_timestamp())
      and ((q.state in ('pending','retry') and q.next_attempt_at<=clock_timestamp())
        or (q.state='leased' and q.lease_expires_at<=clock_timestamp()))
    order by q.next_attempt_at,q.created_at for update skip locked limit p_limit
  ) update public.reminder_outbox q set state='leased',attempts=q.attempts+1,lease_token=gen_random_uuid(),
    lease_expires_at=clock_timestamp()+interval '5 minutes',updated_at=clock_timestamp()
    from chosen c where q.id=c.id returning q.id,q.lease_token;
end $$;

-- Preparation is a non-send check and does not authorize the provider call.
-- If stale or otherwise invalid, suppress the row and clear its lease atomically.
create or replace function public.prepare_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public,auth as $$
declare q public.reminder_outbox%rowtype; v_endpoint text; v_p256dh text; v_auth text; v_checked_at timestamptz;
begin
  select * into q from public.reminder_outbox where id=p_job_id and state='leased'
    and lease_token=p_lease_token and lease_expires_at>clock_timestamp() for update;
  if not found then return null; end if;
  v_checked_at:=clock_timestamp();
  if q.lease_expires_at<=v_checked_at then return null; end if;
  if not public.reminder_deadline_within_age(q.scheduled_deadline,v_checked_at)
     or not exists(select 1 from public.tasks t where t.id=q.task_id and t.completed_at is null
        and t.deadline=q.scheduled_deadline and t.deadline<=v_checked_at
        and t.deadline>=v_checked_at-interval '336 hours'
        and exists(select 1 from public.reminder_push_subscriptions s
          where s.id=q.destination_id and s.user_id=t.user_id)) then
    update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=clock_timestamp() where id=q.id;
    return null;
  end if;
  select s.endpoint,s.p256dh,s.auth_secret into v_endpoint,v_p256dh,v_auth
    from public.reminder_push_subscriptions s
    where s.id=q.destination_id and s.revoked_at is null;
  if v_endpoint is null then
    update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=clock_timestamp() where id=q.id;
    return null;
  end if;
  return jsonb_build_object('subscription',jsonb_build_object('endpoint',v_endpoint,
    'keys',jsonb_build_object('p256dh',v_p256dh,'auth',v_auth)));
end $$;

-- The atomic send fence performs its own age check; preparation can be followed
-- by a delay. The row is locked before reading wall time to avoid stale checks
-- after concurrent cleanup/lease changes. A successful transition is retained
-- as sending indefinitely until resolved, because a provider call may outlive
-- its nominal lease and a late acknowledgement must still be accepted.
create or replace function public.begin_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns boolean language plpgsql security definer set search_path=pg_catalog,public as $$
declare
  q public.reminder_outbox%rowtype;
  v_checked_at timestamptz;
  v_count integer;
  v_user_id uuid;
  v_deadline timestamptz;
  v_completed_at timestamptz;
  v_revoked_at timestamptz;
begin
  select * into q from public.reminder_outbox where id=p_job_id and state='leased'
    and lease_token=p_lease_token for update;
  if not found then return false; end if;
  -- Serialize against task edits and subscription revocation before checking.
  -- A successful begin is the authorization point; edits after it can still
  -- race an external provider call already authorized by this transaction.
  select t.user_id,t.deadline,t.completed_at into v_user_id,v_deadline,v_completed_at
    from public.tasks t where t.id=q.task_id for share;
  if not found then
    update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=clock_timestamp() where id=q.id;
    return false;
  end if;
  select s.revoked_at into v_revoked_at from public.reminder_push_subscriptions s
    where s.id=q.destination_id and s.user_id=v_user_id for share;
  if not found then
    update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=clock_timestamp() where id=q.id;
    return false;
  end if;
  -- Capture wall time only after any row-lock waits.
  v_checked_at:=clock_timestamp();
  if q.lease_expires_at<=v_checked_at
     or not public.reminder_deadline_within_age(q.scheduled_deadline,v_checked_at)
     or v_completed_at is not null or v_deadline<>q.scheduled_deadline
     or not public.reminder_deadline_within_age(v_deadline,v_checked_at)
     or v_revoked_at is not null then
    update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=v_checked_at where id=q.id;
    return false;
  end if;
  update public.reminder_outbox set state='sending',updated_at=v_checked_at
    where id=q.id and state='leased' and lease_token=p_lease_token;
  get diagnostics v_count=row_count;
  return v_count=1;
end $$;

-- A leased/pre-send failure after the 14-day cutoff must not create a retry.
-- Once sending has begun its ambiguity rules remain unchanged.
create or replace function public.fail_reminder_delivery(p_job_id uuid,p_lease_token uuid,p_error_class text,p_permanent boolean default false,p_revoke_destination boolean default false)
returns text language plpgsql security definer set search_path=pg_catalog,public as $$
declare q public.reminder_outbox%rowtype; v_state text; v_safe text; v_delay integer; v_now timestamptz;
begin
  select * into q from public.reminder_outbox where id=p_job_id and state in ('leased','sending','uncertain') and lease_token=p_lease_token for update;
  if not found then return 'stale_lease'; end if;
  v_now:=clock_timestamp();
  v_safe:=case when p_error_class in ('invalid_push_destination','push_endpoint_gone','push_provider_http_error','push_provider_transport_error','configuration_error','dispatcher_error') then p_error_class else 'dispatcher_error' end;
  if q.state in ('sending','uncertain') then
    update public.reminder_outbox set state='uncertain',last_error_class=v_safe,updated_at=v_now
      where id=q.id and state in ('sending','uncertain') and lease_token=p_lease_token;
    return 'uncertain';
  end if;
  if q.lease_expires_at is null or q.lease_expires_at<=v_now then return 'stale_lease'; end if;
  if not public.reminder_deadline_within_age(q.scheduled_deadline,v_now) then
    update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=v_now where id=q.id;
    return 'suppressed';
  end if;
  if p_revoke_destination and q.destination_id is not null then
    update public.reminder_push_subscriptions set revoked_at=coalesce(revoked_at,v_now) where id=q.destination_id;
  end if;
  v_state:=case when coalesce(p_permanent,false) or q.attempts>=8 then 'dead' else 'retry' end;
  v_delay:=least(3600,greatest(1,(30*power(2,least(q.attempts-1,7))*(0.8+random()*0.4))::integer));
  update public.reminder_outbox set state=v_state,next_attempt_at=case when v_state='retry' then v_now+make_interval(secs=>v_delay) else next_attempt_at end,
    last_error_class=v_safe,lease_token=null,lease_expires_at=null,updated_at=v_now where id=q.id;
  return v_state;
end $$;

-- At most p_limit rows are modified. Skipped locks are retried next worker tick.
-- The deadline-leading partial index bounds selection; sending/uncertain persist.
create index reminder_outbox_cleanup_deadline_idx
  on public.reminder_outbox(scheduled_deadline,id)
  where state in ('pending','retry','leased','sent','suppressed','dead');

create function public.cleanup_expired_reminder_deliveries(p_limit integer default 500)
returns bigint language plpgsql security definer set search_path=pg_catalog,public as $$
declare
  v_cutoff timestamptz:=clock_timestamp()-interval '720 hours';
  v_changed bigint;
  v_suppressed bigint;
begin
  if p_limit is null or p_limit<1 or p_limit>500 then raise exception 'invalid cleanup batch size'; end if;
  with stale as (
    select id from public.reminder_outbox
    where state in ('pending','retry','leased') and scheduled_deadline<v_cutoff
    order by scheduled_deadline,id for update skip locked limit p_limit
  ) update public.reminder_outbox q set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=clock_timestamp()
    from stale where q.id=stale.id;
  get diagnostics v_suppressed=row_count;

  with doomed as (
    select id from public.reminder_outbox
    where state in ('sent','suppressed','dead') and scheduled_deadline<v_cutoff
    order by scheduled_deadline,id for update skip locked limit greatest(0,p_limit-v_suppressed)
  ) delete from public.reminder_outbox q using doomed where q.id=doomed.id;
  get diagnostics v_changed=row_count;
  return v_suppressed+v_changed;
end $$;
revoke all on function public.cleanup_expired_reminder_deliveries(integer) from public,anon,authenticated;
grant execute on function public.cleanup_expired_reminder_deliveries(integer) to service_role;

comment on function public.enqueue_due_reminders() is
  'Enqueues due reminders only while scheduled deadline is within the inclusive fixed-elapsed 336-hour age window, measured using database wall time.';
comment on function public.prepare_reminder_delivery(uuid,uuid) is
  'Returns credentials only for a valid lease and task within the inclusive fixed-elapsed 336-hour age window; this is not the send authorization.';
comment on function public.begin_reminder_delivery(uuid,uuid) is
  'Atomic provider-send fence with independent inclusive fixed-elapsed 336-hour freshness check; sending/uncertain are never automatically retried.';
comment on function public.cleanup_expired_reminder_deliveries(integer) is
  'Proposed cleanup: terminal and safely suppressed unsent rows expire strictly more than fixed-elapsed 720 hours after scheduled deadline; sending/uncertain are retained indefinitely pending resolution.';
comment on table public.reminder_outbox is
  'Reminder outbox with inclusive fixed-elapsed 336-hour enqueue/send age limit. Proposed cleanup removes terminal rows strictly more than fixed-elapsed 720 hours after scheduled deadline; sending/uncertain rows have no safe finite retention while provider outcome or late ACK is unresolved.';

-- Preserve service-only execution posture after replacement and new RPC.
do $postflight$
declare v_oid oid;
begin
  if (select count(*) from reminder_age_rpc_snapshot)<>5
     or exists(select 1 from reminder_age_rpc_snapshot s left join pg_proc p on p.oid=s.oid
       where p.oid is null or p.proowner is distinct from s.proowner
         or p.proacl is distinct from s.proacl or p.proconfig is distinct from s.proconfig
         or not p.prosecdef) then
    raise exception 'age-limit migration changed an existing RPC owner, ACL, or function configuration';
  end if;
  foreach v_oid in array array[
    'public.enqueue_due_reminders()'::regprocedure,
    'public.claim_reminder_jobs(integer)'::regprocedure,
    'public.prepare_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.begin_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure,
    'public.cleanup_expired_reminder_deliveries(integer)'::regprocedure
  ] loop
    if not (select p.prosecdef from pg_proc p where p.oid=v_oid)
       or not has_function_privilege('service_role',v_oid,'EXECUTE') then
      raise exception 'age-limit migration postflight failed for %',v_oid::regprocedure;
    end if;
  end loop;
  if has_function_privilege('anon','public.cleanup_expired_reminder_deliveries(integer)','EXECUTE')
     or has_function_privilege('authenticated','public.cleanup_expired_reminder_deliveries(integer)','EXECUTE') then
    raise exception 'cleanup RPC must be service-role-only';
  end if;
end
$postflight$;

commit;
