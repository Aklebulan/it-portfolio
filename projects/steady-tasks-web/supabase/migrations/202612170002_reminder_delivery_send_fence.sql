-- Conservative provider-send fence and durable dedupe ledger.
-- Apply after 202612170001_prepare_reminder_delivery_owner_guard.sql.
-- A row enters sending atomically before the provider call. Sending is never
-- reclaimed; expiry changes it to uncertain for review, not to retry. This can
-- miss a reminder when a process dies after the transition but before sending,
-- intentionally preferring no automatic duplicate over guaranteed delivery.
-- Keep the existing task/subscription CASCADE foreign keys in force throughout
-- this migration. Parent deletion removes associated dedupe rows; missing or
-- altered constraints fail closed before any migration changes are applied.

begin;

-- Keep the exact parent/child definitions stable from preflight through commit.
do $lock_precheck$
begin
  if to_regclass('public.tasks') is null
     or to_regclass('public.reminder_push_subscriptions') is null
     or to_regclass('public.reminder_outbox') is null then
    raise exception 'refusing send-fence migration: expected reminder tables are missing';
  end if;
end
$lock_precheck$;
set local lock_timeout = '10s';
lock table public.tasks, public.reminder_push_subscriptions, public.reminder_outbox
  in access exclusive mode;

do $preflight$
declare
  v_state_type regtype;
  v_bad_states text;
  v_constraint_count integer;
  v_expected_constraint_count integer;
  v_unexpected_constraint_count integer;
  v_table_owner_count integer;
  v_table_relation_count integer;
  v_table_owner_name text;
  v_table_owner_oid oid;
  v_untrusted_member text;
begin
  if to_regclass('public.reminder_outbox') is null
     or to_regclass('public.tasks') is null
     or to_regclass('public.reminder_push_subscriptions') is null then
    raise exception 'refusing send-fence migration: expected reminder tables are missing';
  end if;
  if to_regprocedure('public.cleanup_expired_reminder_deliveries(integer)') is not null then
    raise exception 'refusing send-fence migration: age-limit migration 004 is present; reapplying 002 would remove its send-age guards';
  end if;

  -- These public tables must use the explicit migration-owner allowlist below.
  -- Reject custom roles even when their names seem harmless: a BYPASSRLS owner
  -- can bypass forced row security just like other table owners.
  select count(distinct c.relowner), count(*)
    into v_table_owner_count, v_table_relation_count
  from pg_class c
  where c.oid in ('public.tasks'::regclass,
                  'public.reminder_push_subscriptions'::regclass,
                  'public.reminder_outbox'::regclass)
    and c.relkind='r';
  select r.rolname,c.relowner into v_table_owner_name,v_table_owner_oid
  from pg_class c join pg_roles r on r.oid=c.relowner
  where c.oid='public.tasks'::regclass;
  if v_table_relation_count<>3 or v_table_owner_count<>1
     or v_table_owner_name is distinct from 'postgres' then
    raise exception 'refusing send-fence migration: reminder tables must share the allowlisted postgres owner';
  end if;
  -- Table owners bypass RLS. Reject non-superuser membership paths that grant
  -- owner privileges (including SET ROLE paths), not only known role names.
  select r.rolname into v_untrusted_member
  from pg_roles r
  where r.oid<>v_table_owner_oid and not r.rolsuper
    and (pg_has_role(r.oid,v_table_owner_oid,'MEMBER') or pg_has_role(r.oid,v_table_owner_oid,'USAGE'))
  limit 1;
  if v_untrusted_member is not null then
    raise exception 'refusing send-fence migration: non-superuser role % can assume or inherit the reminder-table owner',v_untrusted_member;
  end if;

  select a.atttypid into v_state_type
  from pg_attribute a
  where a.attrelid='public.reminder_outbox'::regclass and a.attname='state'
    and a.attnum>0 and not a.attisdropped;
  if v_state_type is distinct from 'text'::regtype then
    raise exception 'refusing send-fence migration: reminder_outbox.state is not text';
  end if;

  select string_agg(distinct state, ', ' order by state) into v_bad_states
  from public.reminder_outbox
  where state not in ('pending','leased','retry','sending','uncertain','sent','suppressed','dead');
  if v_bad_states is not null then
    raise exception 'refusing send-fence migration: unexpected outbox states: %', v_bad_states;
  end if;

  -- Both exact, validated, single-column CASCADE constraints must already be
  -- present. Keep them in force: dropping either here creates a data-integrity
  -- and privacy gap if a later migration fails.
  select count(*) into v_constraint_count
  from pg_constraint c
  where c.conrelid='public.reminder_outbox'::regclass
    and c.conname in ('reminder_outbox_task_id_fkey','reminder_outbox_destination_id_fkey');
  select count(*) into v_expected_constraint_count
  from pg_constraint c
  join pg_attribute child on child.attrelid=c.conrelid and child.attnum=c.conkey[1]
  join pg_attribute parent on parent.attrelid=c.confrelid and parent.attname='id'
  where c.conrelid='public.reminder_outbox'::regclass
    and c.contype='f' and c.convalidated and not c.condeferrable
    and array_length(c.conkey,1)=1 and array_length(c.confkey,1)=1
    and c.conkey=ARRAY[child.attnum]::smallint[]
    and c.confkey=ARRAY[parent.attnum]::smallint[]
    and c.confmatchtype='s' and c.confupdtype='a' and c.confdeltype='c'
    and ((c.conname='reminder_outbox_task_id_fkey' and child.attname='task_id'
          and c.confrelid='public.tasks'::regclass)
      or (c.conname='reminder_outbox_destination_id_fkey' and child.attname='destination_id'
          and c.confrelid='public.reminder_push_subscriptions'::regclass));
  if v_constraint_count<>2 or v_expected_constraint_count<>2 then
    raise exception 'refusing send-fence migration: outbox deletion constraints must be the validated task/subscription CASCADE pair';
  end if;
  select count(*) into v_unexpected_constraint_count
  from pg_constraint c
  where c.conrelid='public.reminder_outbox'::regclass and c.contype='f'
    and (c.conkey && array[(select a.attnum from pg_attribute a where a.attrelid=c.conrelid and a.attname='task_id')]::smallint[]
      or c.conkey && array[(select a.attnum from pg_attribute a where a.attrelid=c.conrelid and a.attname='destination_id')]::smallint[])
    and c.conname not in ('reminder_outbox_task_id_fkey','reminder_outbox_destination_id_fkey');
  if v_unexpected_constraint_count<>0 then
    raise exception 'refusing send-fence migration: unexpected foreign key on an outbox dedupe-key column';
  end if;

  -- The enqueue RPC depends on an immediate, non-partial unique constraint.
  -- Reject schema drift rather than applying a migration that cannot enqueue.
  if not exists (
    select 1 from pg_constraint c
    where c.conrelid='public.reminder_outbox'::regclass
      and c.contype='u' and not c.condeferrable
      and array_length(c.conkey, 1)=3
      and (select array_agg(a.attname::text order by a.attname::text)
           from unnest(c.conkey) as k(attnum)
           join pg_attribute a on a.attrelid=c.conrelid and a.attnum=k.attnum)
          = array['destination_id','scheduled_deadline','task_id']::text[]
  ) then
    raise exception 'refusing send-fence migration: missing immediate dedupe unique constraint';
  end if;

  if to_regprocedure('public.enqueue_due_reminders()') is null
     or to_regprocedure('public.claim_reminder_jobs(integer)') is null
     or to_regprocedure('public.finish_reminder_delivery(uuid,uuid)') is null
     or to_regprocedure('public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)') is null then
    raise exception 'refusing send-fence migration: expected reminder RPC is missing';
  end if;
end
$preflight$;

alter table public.reminder_outbox
  drop constraint if exists reminder_outbox_state_check;
alter table public.reminder_outbox
  add constraint reminder_outbox_state_check
  check (state in ('pending','leased','retry','sending','uncertain','sent','suppressed','dead'));

comment on table public.reminder_outbox is
  'Reminder queue and durable dedupe ledger. Terminal rows are not age-deleted; task/subscription deletion cascades to their outbox rows.';
comment on column public.reminder_outbox.state is
  'sending is a provider-call fence and is never reclaimed; uncertain requires operator review and is never automatically retried.';

create index if not exists reminder_outbox_sending_timeout_idx
  on public.reminder_outbox(lease_expires_at) where state='sending';

-- Deliberately no age-based deletion: sent, suppressed, and dead records block
-- re-enqueue for the same task/deadline/subscription indefinitely.
create or replace function public.enqueue_due_reminders() returns bigint
language plpgsql security definer set search_path=pg_catalog,public,auth as $$
declare v_inserted bigint;
begin
  with candidates as (
    select t.id task_id,t.deadline,s.id destination_id
    from public.tasks t
    join public.reminder_push_subscriptions s on s.user_id=t.user_id and s.revoked_at is null
    where t.completed_at is null and t.deadline<=now()
  ), inserted as (
    insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id)
    select task_id,deadline,destination_id from candidates
    on conflict(task_id,scheduled_deadline,destination_id) do nothing returning 1
  ) select count(*) into v_inserted from inserted;
  return v_inserted;
end $$;

-- Expired leased jobs have not crossed the provider-call fence and remain safe
-- to reclaim. Expired sending jobs only become uncertain, never leased again.
create or replace function public.claim_reminder_jobs(p_limit integer default 50)
returns table(id uuid,lease_token uuid) language plpgsql security definer set search_path=pg_catalog,public as $$
begin
  if p_limit is null or p_limit<1 or p_limit>100 then raise exception 'invalid batch size'; end if;

  update public.reminder_outbox q
    set state='uncertain',
        last_error_class='provider_outcome_unknown',
        updated_at=now()
    where q.state='sending' and q.lease_expires_at<=now();

  return query with chosen as (
    select q.id from public.reminder_outbox q
    where ((q.state in ('pending','retry') and q.next_attempt_at<=now())
       or (q.state='leased' and q.lease_expires_at<=now()))
    order by q.next_attempt_at,q.created_at for update skip locked limit p_limit
  ) update public.reminder_outbox q set state='leased',attempts=q.attempts+1,lease_token=gen_random_uuid(),
    lease_expires_at=now()+interval '5 minutes',updated_at=now()
    from chosen c where q.id=c.id returning q.id,q.lease_token;
end $$;

-- Only a currently valid lease and still-eligible task/subscription may cross
-- the fence. The worker MUST send only when this returns explicitly true.
create or replace function public.begin_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns boolean language plpgsql security definer set search_path=pg_catalog,public as $$
declare v_count integer;
begin
  update public.reminder_outbox q
    set state='sending',updated_at=now()
    where q.id=p_job_id and q.state='leased' and q.lease_token=p_lease_token
      and q.lease_expires_at>now()
      and exists (
        select 1 from public.tasks t
        join public.reminder_push_subscriptions s on s.id=q.destination_id and s.user_id=t.user_id
        where t.id=q.task_id and t.completed_at is null
          and t.deadline=q.scheduled_deadline and t.deadline<=now()
          and s.revoked_at is null
      );
  get diagnostics v_count=row_count;
  return v_count=1;
end $$;

-- A provider success can settle a sending row even if its lease deadline
-- elapsed meanwhile. Accept the same token from uncertain as a late success;
-- any operator requeue must rotate the token to fence this old worker.
create or replace function public.finish_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns boolean language plpgsql security definer set search_path=pg_catalog,public as $$
declare v_count integer;
begin
  update public.reminder_outbox
    set state='sent',sent_at=now(),updated_at=now(),lease_token=null,lease_expires_at=null,last_error_class=null
    where id=p_job_id and state in ('sending','uncertain') and lease_token=p_lease_token;
  get diagnostics v_count=row_count;
  return v_count=1;
end $$;

-- Failures before begin retain the existing safe retry/dead policy. Anything
-- reported after begin is ambiguous: mark uncertain, preserve the fence token,
-- and never retry or revoke a subscription automatically.
create or replace function public.fail_reminder_delivery(p_job_id uuid,p_lease_token uuid,p_error_class text,p_permanent boolean default false,p_revoke_destination boolean default false)
returns text language plpgsql security definer set search_path=pg_catalog,public as $$
declare q public.reminder_outbox%rowtype; v_state text; v_safe text; v_delay integer;
begin
  select * into q from public.reminder_outbox
    where id=p_job_id and state in ('leased','sending','uncertain') and lease_token=p_lease_token
    for update;
  if not found then return 'stale_lease'; end if;

  v_safe:=case when p_error_class in ('invalid_push_destination','push_endpoint_gone','push_provider_http_error','push_provider_transport_error','configuration_error','dispatcher_error') then p_error_class else 'dispatcher_error' end;

  if q.state in ('sending','uncertain') then
    update public.reminder_outbox
      set state='uncertain',last_error_class=v_safe,updated_at=now()
      where id=q.id and state in ('sending','uncertain') and lease_token=p_lease_token;
    return 'uncertain';
  end if;

  if q.lease_expires_at is null or q.lease_expires_at<=now() then return 'stale_lease'; end if;
  if p_revoke_destination and q.destination_id is not null then
    update public.reminder_push_subscriptions set revoked_at=coalesce(revoked_at,now()) where id=q.destination_id;
  end if;
  v_state:=case when coalesce(p_permanent,false) or q.attempts>=8 then 'dead' else 'retry' end;
  v_delay:=least(3600,greatest(1,(30*power(2,least(q.attempts-1,7))*(0.8+random()*0.4))::integer));
  update public.reminder_outbox set state=v_state,next_attempt_at=case when v_state='retry' then now()+make_interval(secs=>v_delay) else next_attempt_at end,
    last_error_class=v_safe,lease_token=null,lease_expires_at=null,updated_at=now() where id=q.id;
  return v_state;
end $$;

-- Match the pre-existing RPC's service-only execute policy; the CREATE OR REPLACE
-- operations above retain their owner and ACL. The new transition RPC is closed
-- to browser/public roles and callable only by the service role.
revoke all on function public.begin_reminder_delivery(uuid,uuid) from public,anon,authenticated;
grant execute on function public.begin_reminder_delivery(uuid,uuid) to service_role;

-- Verify the new RPC's hardening and ensure replaced RPCs were not widened.
do $postflight$
declare
  v_begin oid := 'public.begin_reminder_delivery(uuid,uuid)'::regprocedure;
  v_oid oid;
begin
  if not (select p.prosecdef and p.proconfig @> array['search_path=pg_catalog, public']::text[]
          from pg_proc p where p.oid=v_begin) then
    raise exception 'begin_reminder_delivery security postcondition failed';
  end if;
  if not has_function_privilege('service_role',v_begin,'EXECUTE')
     or has_function_privilege('anon',v_begin,'EXECUTE')
     or has_function_privilege('authenticated',v_begin,'EXECUTE') then
    raise exception 'begin_reminder_delivery execute grants are not service-role-only';
  end if;

  foreach v_oid in array array[
    'public.enqueue_due_reminders()'::regprocedure,
    'public.claim_reminder_jobs(integer)'::regprocedure,
    'public.finish_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure
  ] loop
    if not (select p.prosecdef and p.proconfig @> case
                when v_oid='public.enqueue_due_reminders()'::regprocedure
                  then array['search_path=pg_catalog, public, auth']::text[]
                else array['search_path=pg_catalog, public']::text[] end
            from pg_proc p where p.oid=v_oid)
       or not has_function_privilege('service_role',v_oid,'EXECUTE')
       or has_function_privilege('anon',v_oid,'EXECUTE')
       or has_function_privilege('authenticated',v_oid,'EXECUTE') then
      raise exception 'reminder RPC security/execute postcondition failed for %',v_oid::regprocedure;
    end if;
  end loop;
end
$postflight$;

commit;
