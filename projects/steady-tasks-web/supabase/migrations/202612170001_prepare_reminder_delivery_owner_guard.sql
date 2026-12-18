-- Narrow forward fix for databases that already applied 202612140002_phone_web_push.sql.
-- Replaces only prepare_reminder_delivery; the exact original body is required.
-- CREATE OR REPLACE retains the function OID, owner, and ACL. Re-running this
-- migration is a verified no-op only when the exact corrected body is installed.
do $migration$
declare
  v_function oid;
  v_owner oid;
  v_acl aclitem[];
  v_config text[];
  v_source text;
  v_language oid;
  v_owner_name text;
  v_untrusted_member text;
  v_expected_columns integer;
  v_seen_columns integer;
begin
  v_function := to_regprocedure('public.prepare_reminder_delivery(uuid,uuid)');
  if v_function is null then
    raise exception 'refusing reminder-delivery upgrade: expected function is missing';
  end if;

  select p.proowner, p.proacl, p.proconfig, p.prosrc, p.prolang
    into v_owner, v_acl, v_config, v_source, v_language
  from pg_proc p
  where p.oid = v_function
    and p.pronamespace = 'public'::regnamespace
    and p.proname = 'prepare_reminder_delivery'
    and p.pronargs = 2
    and p.proargtypes[0] = 'uuid'::regtype
    and p.proargtypes[1] = 'uuid'::regtype
    and p.proargnames = array['p_job_id','p_lease_token']::text[]
    and p.prorettype = 'jsonb'::regtype
    and not p.proretset
    and p.pronargdefaults = 0;
  if not found then
    raise exception 'refusing reminder-delivery upgrade: function signature differs from the expected version';
  end if;

  -- SECURITY DEFINER ownership is a privilege boundary: owners bypass RLS
  -- (including FORCE RLS when they are superusers). Allow only the explicitly
  -- approved migration owner, postgres; reject aliases, service roles, and
  -- roles that can inherit or SET ROLE to that owner. Hosted ownership must be
  -- verified before rollout; this is a fail-closed compatibility assumption.
  select rolname into v_owner_name from pg_roles where oid=v_owner;
  if v_owner_name is distinct from 'postgres' then
    raise exception 'refusing reminder-delivery upgrade: function owner must be the allowlisted postgres role';
  end if;
  select r.rolname into v_untrusted_member
  from pg_roles r
  where r.oid<>v_owner and not r.rolsuper
    and (pg_has_role(r.oid,v_owner,'MEMBER') or pg_has_role(r.oid,v_owner,'USAGE'))
  limit 1;
  if v_untrusted_member is not null then
    raise exception 'refusing reminder-delivery upgrade: non-superuser role % can assume or inherit the function owner',v_untrusted_member;
  end if;

  select oid into strict v_language from pg_language where lanname = 'plpgsql';
  if (select p.prolang from pg_proc p where p.oid = v_function) <> v_language
     or not (select p.prosecdef from pg_proc p where p.oid = v_function)
     or coalesce(array_to_string(v_config, ','), '') !~ '^search_path=pg_catalog,\s*public,\s*auth$' then
    raise exception 'refusing reminder-delivery upgrade: language, SECURITY DEFINER, or search_path differs';
  end if;

  -- Verify every table/column/type used by the old and replacement function.
  -- This intentionally does not claim that unrelated schema or migration-ledger
  -- state has been checked.
  with expected(rel_name, column_name, column_type) as (
    values
      ('public.tasks','id','uuid'::regtype),
      ('public.tasks','user_id','uuid'::regtype),
      ('public.tasks','deadline','timestamp with time zone'::regtype),
      ('public.tasks','completed_at','timestamp with time zone'::regtype),
      ('public.reminder_outbox','id','uuid'::regtype),
      ('public.reminder_outbox','task_id','uuid'::regtype),
      ('public.reminder_outbox','scheduled_deadline','timestamp with time zone'::regtype),
      ('public.reminder_outbox','destination_id','uuid'::regtype),
      ('public.reminder_outbox','state','text'::regtype),
      ('public.reminder_outbox','lease_token','uuid'::regtype),
      ('public.reminder_outbox','lease_expires_at','timestamp with time zone'::regtype),
      ('public.reminder_outbox','updated_at','timestamp with time zone'::regtype),
      ('public.reminder_push_subscriptions','id','uuid'::regtype),
      ('public.reminder_push_subscriptions','user_id','uuid'::regtype),
      ('public.reminder_push_subscriptions','endpoint','text'::regtype),
      ('public.reminder_push_subscriptions','p256dh','text'::regtype),
      ('public.reminder_push_subscriptions','auth_secret','text'::regtype),
      ('public.reminder_push_subscriptions','revoked_at','timestamp with time zone'::regtype)
  )
  select count(*), count(a.attname)
    into v_expected_columns, v_seen_columns
  from expected e
  left join pg_class c on c.oid = to_regclass(e.rel_name) and c.relkind = 'r'
  left join pg_attribute a on a.attrelid = c.oid
    and a.attname = e.column_name and a.atttypid = e.column_type
    and a.attnum > 0 and not a.attisdropped;
  if v_seen_columns <> v_expected_columns then
    raise exception 'refusing reminder-delivery upgrade: required table schema differs';
  end if;

  -- The MD5s are fingerprints of pg_proc.prosrc for the original migration and
  -- this corrected body. Any third version fails closed rather than being
  -- overwritten. The target fingerprint permits safe reapplication.
  if md5(v_source) = 'a846daeb555dc2204accf300dd91de46' then
    execute $ddl$
      create or replace function public.prepare_reminder_delivery(p_job_id uuid,p_lease_token uuid)
      returns jsonb language plpgsql security definer set search_path=pg_catalog,public,auth as $fn$
      declare q public.reminder_outbox%rowtype; v_endpoint text; v_p256dh text; v_auth text;
      begin
        select * into q from public.reminder_outbox where id=p_job_id and state='leased'
          and lease_token=p_lease_token and lease_expires_at>now() for update;
        if not found then return null; end if;
        if not exists(select 1 from public.tasks t where t.id=q.task_id and t.completed_at is null
            and t.deadline=q.scheduled_deadline and t.deadline<=now()
            and exists(select 1 from public.reminder_push_subscriptions s
              where s.id=q.destination_id and s.user_id=t.user_id)) then
          update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=now() where id=q.id;
          return null;
        end if;
        select s.endpoint,s.p256dh,s.auth_secret into v_endpoint,v_p256dh,v_auth
          from public.reminder_push_subscriptions s
          where s.id=q.destination_id and s.revoked_at is null;
        if v_endpoint is null then
          update public.reminder_outbox set state='suppressed',lease_token=null,lease_expires_at=null,updated_at=now() where id=q.id;
          return null;
        end if;
        return jsonb_build_object('subscription',jsonb_build_object('endpoint',v_endpoint,
          'keys',jsonb_build_object('p256dh',v_p256dh,'auth',v_auth)));
      end $fn$
    $ddl$;
  elsif md5(v_source) <> '33945bea28ca37f0bbe3b3c1261cb467' then
    raise exception 'refusing reminder-delivery upgrade: installed function body is neither the original nor the corrected version';
  end if;

  -- Fail if replacement changed ownership, grants, security, or search_path.
  if not exists (
    select 1 from pg_proc p
    where p.oid = v_function
      and p.proowner = v_owner
      and p.proacl is not distinct from v_acl
      and p.proconfig is not distinct from v_config
      and p.prosecdef
      and p.prolang = v_language
      and md5(p.prosrc) = '33945bea28ca37f0bbe3b3c1261cb467'
  ) then
    raise exception 'reminder-delivery upgrade postcondition failed; owner, grants, or function properties changed';
  end if;
end
$migration$;
