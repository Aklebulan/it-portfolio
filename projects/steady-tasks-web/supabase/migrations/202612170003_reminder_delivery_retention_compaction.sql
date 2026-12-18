-- Keep only the dedupe key and terminal state while both parents exist.
-- Apply after 202612170002_reminder_delivery_send_fence.sql.
-- Deletion of a task/subscription (including account deletion through either
-- parent's auth.users cascade) deletes its dedupe rows. No age-based expiry.
-- Terminal compaction is a BEFORE-row trigger so it is atomic with the state
-- transition. sending/uncertain are deliberately excluded: their lease token
-- and timing/error details are needed to preserve the send fence/review path.

begin;

-- Serialize with parent deletion, worker RPCs, and outbox writers throughout
-- orphan checks, cleanup, FK verification/controlled repair, and postflight.
-- Parent tables are locked first to follow FK/cascade order. Busy databases
-- abort on timeout.
set local lock_timeout = '10s';
lock table auth.users, public.tasks, public.reminder_push_subscriptions,
  public.reminder_outbox in access exclusive mode;

do $preflight$
declare
  v_bad_states text;
  v_key_attnums smallint[];
  v_relevant_fk_count integer;
  v_expected_fk_count integer;
  v_bad_columns integer;
  v_parent_relevant_fk_count integer;
  v_parent_fk_count integer;
  v_unresolved_orphan_count bigint;
  v_table_owner_count integer;
  v_table_relation_count integer;
  v_table_owner_name text;
  v_table_owner_oid oid;
  v_untrusted_member text;
begin
  if to_regclass('public.reminder_outbox') is null
     or to_regclass('public.tasks') is null
     or to_regclass('public.reminder_push_subscriptions') is null
     or to_regclass('auth.users') is null then
    raise exception 'refusing retention migration: expected reminder/account tables are missing';
  end if;

  -- Keep the exact migration-owner allowlist for these private public tables.
  -- A differently named BYPASSRLS owner is untrusted and must fail closed.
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
    raise exception 'refusing retention migration: reminder tables must share the allowlisted postgres owner';
  end if;
  -- Table owners bypass RLS. Reject non-superuser membership paths that grant
  -- owner privileges (including SET ROLE paths), not only known role names.
  select r.rolname into v_untrusted_member
  from pg_roles r
  where r.oid<>v_table_owner_oid and not r.rolsuper
    and (pg_has_role(r.oid,v_table_owner_oid,'MEMBER') or pg_has_role(r.oid,v_table_owner_oid,'USAGE'))
  limit 1;
  if v_untrusted_member is not null then
    raise exception 'refusing retention migration: non-superuser role % can assume or inherit the reminder-table owner',v_untrusted_member;
  end if;

  -- Verify the original outbox's required shape, nullability, identity/default
  -- behavior. UUID id is DEFAULT-generated (not an identity); the dedupe tuple
  -- has no default. Required defaulted fields stay writable during compaction.
  with expected(column_name, column_type, is_not_null, has_default, expected_default) as (
    values
      ('id','uuid'::regtype,true,true,'gen_random_uuid()'),
      ('task_id','uuid'::regtype,true,false,null::text),
      ('scheduled_deadline','timestamp with time zone'::regtype,true,false,null::text),
      ('destination_id','uuid'::regtype,true,false,null::text),
      ('state','text'::regtype,true,true,'''pending''::text'),
      ('attempts','integer'::regtype,true,true,'0'),
      ('next_attempt_at','timestamp with time zone'::regtype,true,true,'now()'),
      ('lease_token','uuid'::regtype,false,false,null::text),
      ('lease_expires_at','timestamp with time zone'::regtype,false,false,null::text),
      ('last_error_class','text'::regtype,false,false,null::text),
      ('created_at','timestamp with time zone'::regtype,true,true,'now()'),
      ('updated_at','timestamp with time zone'::regtype,true,true,'now()'),
      ('sent_at','timestamp with time zone'::regtype,false,false,null::text)
  )
  select count(*) into v_bad_columns
  from expected e
  left join pg_attribute a on a.attrelid='public.reminder_outbox'::regclass
    and a.attname=e.column_name and a.attnum>0 and not a.attisdropped
  left join pg_attrdef d on d.adrelid=a.attrelid and d.adnum=a.attnum
  where a.attname is null or a.atttypid<>e.column_type
     or a.attnotnull is distinct from e.is_not_null
     or a.attidentity<>''
     or (e.has_default and d.oid is null)
     or (not e.has_default and d.oid is not null)
     or (e.expected_default is not null and pg_get_expr(d.adbin,d.adrelid)<>e.expected_default);
  if v_bad_columns<>0 then
    raise exception 'refusing retention migration: reminder_outbox columns/nullability/defaults/identity differ from the expected baseline';
  end if;

  select string_agg(distinct state, ', ' order by state) into v_bad_states
  from public.reminder_outbox
  where state not in ('pending','leased','retry','sending','uncertain','sent','suppressed','dead');
  if v_bad_states is not null then
    raise exception 'refusing retention migration: unexpected outbox states: %',v_bad_states;
  end if;
  if not exists (
    select 1 from pg_constraint c
    where c.conrelid='public.reminder_outbox'::regclass
      and c.conname='reminder_outbox_state_check' and c.contype='c' and c.convalidated
  ) then
    raise exception 'refusing retention migration: validated reminder_outbox_state_check is missing';
  end if;
  if not exists (
    select 1 from pg_constraint c
    where c.conrelid='public.reminder_outbox'::regclass and c.contype='u'
      and not c.condeferrable and array_length(c.conkey,1)=3
      and (select array_agg(a.attname::text order by a.attname::text)
           from unnest(c.conkey) k(attnum)
           join pg_attribute a on a.attrelid=c.conrelid and a.attnum=k.attnum)
          =array['destination_id','scheduled_deadline','task_id']::text[]
  ) then
    raise exception 'refusing retention migration: immediate task/deadline/subscription unique constraint is missing';
  end if;

  select array_agg(a.attnum::smallint order by a.attname)
    into v_key_attnums
  from pg_attribute a
  where a.attrelid='public.reminder_outbox'::regclass
    and a.attname in ('task_id','destination_id') and a.attnum>0 and not a.attisdropped;
  select count(*) into v_relevant_fk_count
  from pg_constraint c
  where c.conrelid='public.reminder_outbox'::regclass and c.contype='f'
    and c.conkey && v_key_attnums;
  select count(*) into v_expected_fk_count
  from pg_constraint c
  join pg_attribute child on child.attrelid=c.conrelid and child.attnum=c.conkey[1]
  join pg_attribute parent on parent.attrelid=c.confrelid and parent.attname='id'
  where c.conrelid='public.reminder_outbox'::regclass and c.contype='f'
    and c.convalidated and not c.condeferrable
    and array_length(c.conkey,1)=1 and array_length(c.confkey,1)=1
    and c.conkey=ARRAY[child.attnum]::smallint[]
    and c.confkey=ARRAY[parent.attnum]::smallint[]
    and c.confmatchtype='s' and c.confupdtype='a' and c.confdeltype='c'
    and ((c.conname='reminder_outbox_task_id_fkey' and child.attname='task_id'
          and c.confrelid='public.tasks'::regclass)
      or (c.conname='reminder_outbox_destination_id_fkey' and child.attname='destination_id'
          and c.confrelid='public.reminder_push_subscriptions'::regclass));
  if v_relevant_fk_count not in (0,2) or v_relevant_fk_count<>v_expected_fk_count then
    raise exception 'refusing retention migration: outbox task/subscription foreign keys are neither absent nor the expected CASCADE pair';
  end if;

  -- Account deletion currently cascades into both parent tables. Keep that
  -- property intact so the restored outbox cascades erase the corresponding key.
  select count(*) into v_parent_relevant_fk_count
  from pg_constraint c
  where c.contype='f'
    and ((c.conrelid='public.tasks'::regclass and c.conkey && ARRAY[(
            select attnum from pg_attribute where attrelid='public.tasks'::regclass and attname='user_id'
          )]::smallint[])
      or (c.conrelid='public.reminder_push_subscriptions'::regclass and c.conkey && ARRAY[(
            select attnum from pg_attribute where attrelid='public.reminder_push_subscriptions'::regclass and attname='user_id'
          )]::smallint[]));
  select count(*) into v_parent_fk_count
  from pg_constraint c
  join pg_attribute child on child.attrelid=c.conrelid and child.attnum=c.conkey[1]
  join pg_attribute parent on parent.attrelid=c.confrelid and parent.attname='id'
  where c.contype='f' and c.convalidated and not c.condeferrable
    and array_length(c.conkey,1)=1 and array_length(c.confkey,1)=1
    and c.conkey=ARRAY[child.attnum]::smallint[]
    and c.confkey=ARRAY[parent.attnum]::smallint[]
    and c.confmatchtype='s' and c.confupdtype='a' and c.confdeltype='c'
    and c.conname in ('tasks_user_id_fkey','reminder_push_subscriptions_user_id_fkey')
    and c.confrelid='auth.users'::regclass and child.attname='user_id'
    and ((c.conrelid='public.tasks'::regclass and c.conname='tasks_user_id_fkey')
      or (c.conrelid='public.reminder_push_subscriptions'::regclass
          and c.conname='reminder_push_subscriptions_user_id_fkey'));
  if v_parent_relevant_fk_count<>2 or v_parent_fk_count<>2 then
    raise exception 'refusing retention migration: task/subscription account CASCADE foreign keys differ from baseline';
  end if;

  if not (select relrowsecurity and relforcerowsecurity
          from pg_class where oid='public.tasks'::regclass)
     or not (select relrowsecurity and relforcerowsecurity
             from pg_class where oid='public.reminder_outbox'::regclass)
     or not (select relrowsecurity and relforcerowsecurity
             from pg_class where oid='public.reminder_push_subscriptions'::regclass) then
    raise exception 'refusing retention migration: task/reminder tables must retain enabled and forced RLS';
  end if;

  -- Orphan ordinary rows may be discarded under the approved parent-delete
  -- policy. Unresolved provider outcomes need a deliberate resolution first.
  select count(*) into v_unresolved_orphan_count
  from public.reminder_outbox q
  where q.state in ('sending','uncertain')
    and (not exists (select 1 from public.tasks t where t.id=q.task_id)
      or not exists (select 1 from public.reminder_push_subscriptions s where s.id=q.destination_id));
  if v_unresolved_orphan_count<>0 then
    raise exception 'refusing retention migration: unresolved sending/uncertain orphan rows require explicit provider-outcome and privacy resolution';
  end if;
end
$preflight$;

-- The normal migration path retains both parent cascades from migration 002.
-- If controlled/manual schema drift removed them, ordinary orphan records are
-- erased per the approved parent-deletion privacy policy, but unresolved send
-- outcomes remain protected by the fail-closed check above.
delete from public.reminder_outbox q
where not exists (select 1 from public.tasks t where t.id=q.task_id)
   or not exists (select 1 from public.reminder_push_subscriptions s where s.id=q.destination_id);

-- Normally these constraints remain untouched from migration 002. The
-- conditional additions repair only the supported absent-FK schema-drift case,
-- after the orphan policy above has succeeded.
do $constraints$
begin
  if not exists (select 1 from pg_constraint where conrelid='public.reminder_outbox'::regclass
                 and conname='reminder_outbox_task_id_fkey') then
    alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey
      foreign key(task_id) references public.tasks(id) on delete cascade;
  end if;
  if not exists (select 1 from pg_constraint where conrelid='public.reminder_outbox'::regclass
                 and conname='reminder_outbox_destination_id_fkey') then
    alter table public.reminder_outbox add constraint reminder_outbox_destination_id_fkey
      foreign key(destination_id) references public.reminder_push_subscriptions(id) on delete cascade;
  end if;
end
$constraints$;

create or replace function public.compact_terminal_reminder_delivery()
returns trigger language plpgsql set search_path=pg_catalog,public as $$
begin
  if new.state in ('sent','suppressed','dead') then
    -- Preserve state + composite dedupe tuple. Other fields are non-key
    -- operational/history metadata and are discarded. Required NOT NULL fields
    -- receive harmless current/default values; terminal state never becomes
    -- claimable, so compaction cannot requeue a delivery.
    new.attempts:=0;
    new.next_attempt_at:=now();
    new.lease_token:=null;
    new.lease_expires_at:=null;
    new.last_error_class:=null;
    new.created_at:=now();
    new.updated_at:=now();
    new.sent_at:=null;
  end if;
  return new;
end
$$;
revoke all on function public.compact_terminal_reminder_delivery() from public,anon,authenticated,service_role;

drop trigger if exists reminder_outbox_compact_terminal_metadata on public.reminder_outbox;
create trigger reminder_outbox_compact_terminal_metadata
before insert or update on public.reminder_outbox
for each row execute function public.compact_terminal_reminder_delivery();

-- Compact existing terminal rows under the same trigger used for future
-- transitions. UPDATE locks each ledger row; sending/uncertain are not selected.
update public.reminder_outbox
set updated_at=now()
where state in ('sent','suppressed','dead');

comment on table public.reminder_outbox is
  'Reminder queue plus compact dedupe ledger. Terminal keys remain only while both task and subscription exist; parent deletion cascades remove them. No age-based cleanup.';
comment on function public.compact_terminal_reminder_delivery() is
  'Atomically clears non-key metadata for sent/suppressed/dead rows; preserves sending/uncertain fences and the task/deadline/subscription dedupe tuple.';

-- Postflight verifies referential deletion and that no key is left orphaned.
do $postflight$
declare v_fk_count integer; v_relevant_fk_count integer; v_orphan_count bigint;
begin
  select count(*) into v_relevant_fk_count
  from pg_constraint c
  where c.conrelid='public.reminder_outbox'::regclass and c.contype='f'
    and c.conkey && (select array_agg(a.attnum::smallint)
                     from pg_attribute a where a.attrelid=c.conrelid
                       and a.attname in ('task_id','destination_id'));
  select count(*) into v_fk_count
  from pg_constraint c
  join pg_attribute child on child.attrelid=c.conrelid and child.attnum=c.conkey[1]
  join pg_attribute parent on parent.attrelid=c.confrelid and parent.attname='id'
  where c.conrelid='public.reminder_outbox'::regclass and c.contype='f'
    and c.convalidated and not c.condeferrable
    and array_length(c.conkey,1)=1 and array_length(c.confkey,1)=1
    and c.conkey=ARRAY[child.attnum]::smallint[]
    and c.confkey=ARRAY[parent.attnum]::smallint[]
    and c.confmatchtype='s' and c.confupdtype='a' and c.confdeltype='c'
    and ((c.conname='reminder_outbox_task_id_fkey' and child.attname='task_id'
          and c.confrelid='public.tasks'::regclass)
      or (c.conname='reminder_outbox_destination_id_fkey' and child.attname='destination_id'
          and c.confrelid='public.reminder_push_subscriptions'::regclass));
  if v_relevant_fk_count<>2 or v_fk_count<>2 then
    raise exception 'retention migration postflight: expected exactly two validated task/subscription CASCADE foreign keys';
  end if;
  select count(*) into v_orphan_count from public.reminder_outbox q
  where not exists(select 1 from public.tasks t where t.id=q.task_id)
     or not exists(select 1 from public.reminder_push_subscriptions s where s.id=q.destination_id);
  if v_orphan_count<>0 then raise exception 'retention migration postflight: orphan dedupe rows remain'; end if;
end
$postflight$;

commit;
