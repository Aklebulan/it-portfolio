-- Phone web-push reminders only. No email reminder destination or delivery path.
-- Apply after 202612120001_tasks.sql. Scheduler and VAPID secrets are separate setup.
create table public.reminder_push_subscriptions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  endpoint text not null unique check (char_length(endpoint) between 1 and 2048),
  p256dh text not null check (char_length(p256dh) between 40 and 100),
  auth_secret text not null check (char_length(auth_secret) between 16 and 64),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
create index reminder_push_subscriptions_user_active_idx on public.reminder_push_subscriptions(user_id) where revoked_at is null;
create table public.reminder_outbox (
  id uuid primary key default gen_random_uuid(),
  task_id uuid not null references public.tasks(id) on delete cascade,
  scheduled_deadline timestamptz not null,
  destination_id uuid not null references public.reminder_push_subscriptions(id) on delete cascade,
  state text not null default 'pending' check (state in ('pending','leased','retry','sent','suppressed','dead')),
  attempts integer not null default 0 check (attempts >= 0),
  next_attempt_at timestamptz not null default now(),
  lease_token uuid,
  lease_expires_at timestamptz,
  last_error_class text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  sent_at timestamptz,
  unique (task_id, scheduled_deadline, destination_id)
);
create index reminder_outbox_claim_idx on public.reminder_outbox(state,next_attempt_at,lease_expires_at,created_at) where state in ('pending','retry','leased');
create index reminder_outbox_retention_idx on public.reminder_outbox(state,updated_at);

alter table public.reminder_push_subscriptions enable row level security;
alter table public.reminder_push_subscriptions force row level security;
alter table public.reminder_outbox enable row level security;
alter table public.reminder_outbox force row level security;
revoke all on public.reminder_push_subscriptions, public.reminder_outbox from public, anon, authenticated, service_role;

-- Push endpoints are bearer-like secrets. Restrict to known browser push services,
-- HTTPS, no explicit port/userinfo/fragment, and bounded opaque key values.
create or replace function public.upsert_reminder_push_subscription(p_endpoint text,p_p256dh text,p_auth_secret text)
returns uuid language plpgsql security definer set search_path=pg_catalog,public,auth as $$
declare v_user uuid := auth.uid(); v_id uuid;
begin
  if v_user is null then raise exception 'authentication required'; end if;
  if p_endpoint is null or char_length(p_endpoint) not between 1 and 2048
    or p_endpoint !~* '^https://([a-z0-9-]+[.])*(fcm[.]googleapis[.]com|push[.]services[.]mozilla[.]com|web[.]push[.]apple[.]com|notify[.]windows[.]com)/[^[:space:]#]*([?][^[:space:]#]*)?$'
    or p_p256dh is null or p_p256dh !~ '^[A-Za-z0-9_-]{40,100}$'
    or p_auth_secret is null or p_auth_secret !~ '^[A-Za-z0-9_-]{16,64}$' then
    raise exception 'invalid push subscription';
  end if;
  insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret,revoked_at)
  values(v_user,p_endpoint,p_p256dh,p_auth_secret,null)
  on conflict(endpoint) do update set p256dh=excluded.p256dh,auth_secret=excluded.auth_secret,revoked_at=null
    where reminder_push_subscriptions.user_id=v_user returning id into v_id;
  if v_id is null then raise exception 'push endpoint already registered'; end if;
  return v_id;
end $$;

create or replace function public.revoke_reminder_push_subscription(p_endpoint text)
returns boolean language plpgsql security definer set search_path=pg_catalog,public,auth as $$
declare v_user uuid := auth.uid(); v_count integer;
begin
  if v_user is null then raise exception 'authentication required'; end if;
  if p_endpoint is null or char_length(p_endpoint)>2048 then raise exception 'invalid push endpoint'; end if;
  update public.reminder_push_subscriptions set revoked_at=coalesce(revoked_at,now())
    where endpoint=p_endpoint and user_id=v_user;
  get diagnostics v_count=row_count;
  return v_count=1;
end $$;

-- Idempotent queue: at most one notification per task/deadline/device subscription.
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
  delete from public.reminder_outbox where state in ('sent','suppressed') and updated_at<now()-interval '30 days'
    or state='dead' and updated_at<now()-interval '90 days';
  return v_inserted;
end $$;

create or replace function public.claim_reminder_jobs(p_limit integer default 50)
returns table(id uuid,lease_token uuid) language plpgsql security definer set search_path=pg_catalog,public as $$
begin
  if p_limit is null or p_limit<1 or p_limit>100 then raise exception 'invalid batch size'; end if;
  return query with chosen as (
    select q.id from public.reminder_outbox q
    where ((q.state in ('pending','retry') and q.next_attempt_at<=now()) or (q.state='leased' and q.lease_expires_at<=now()))
    order by q.next_attempt_at,q.created_at for update skip locked limit p_limit
  ) update public.reminder_outbox q set state='leased',attempts=q.attempts+1,lease_token=gen_random_uuid(),
    lease_expires_at=now()+interval '5 minutes',updated_at=now()
    from chosen c where q.id=c.id returning q.id,q.lease_token;
end $$;

create or replace function public.prepare_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public,auth as $$
declare q public.reminder_outbox%rowtype; v_endpoint text; v_p256dh text; v_auth text;
begin
  select * into q from public.reminder_outbox where id=p_job_id and state='leased'
    and lease_token=p_lease_token and lease_expires_at>now() for update;
  if not found then return null; end if;
  if not exists(select 1 from public.tasks t where t.id=q.task_id and t.completed_at is null
      and t.deadline=q.scheduled_deadline and t.deadline<=now()) then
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
end $$;

create or replace function public.finish_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns boolean language plpgsql security definer set search_path=pg_catalog,public as $$
declare v_count integer;
begin
  update public.reminder_outbox set state='sent',sent_at=now(),updated_at=now(),lease_token=null,lease_expires_at=null,last_error_class=null
    where id=p_job_id and state='leased' and lease_token=p_lease_token and lease_expires_at>now();
  get diagnostics v_count=row_count;
  return v_count=1;
end $$;

create or replace function public.fail_reminder_delivery(p_job_id uuid,p_lease_token uuid,p_error_class text,p_permanent boolean default false,p_revoke_destination boolean default false)
returns text language plpgsql security definer set search_path=pg_catalog,public as $$
declare q public.reminder_outbox%rowtype; v_state text; v_safe text; v_delay integer;
begin
  select * into q from public.reminder_outbox where id=p_job_id and state='leased' and lease_token=p_lease_token and lease_expires_at>now() for update;
  if not found then return 'stale_lease'; end if;
  v_safe:=case when p_error_class in ('invalid_push_destination','push_endpoint_gone','push_provider_http_error','push_provider_transport_error','configuration_error','dispatcher_error') then p_error_class else 'dispatcher_error' end;
  if p_revoke_destination and q.destination_id is not null then
    update public.reminder_push_subscriptions set revoked_at=coalesce(revoked_at,now()) where id=q.destination_id;
  end if;
  v_state:=case when coalesce(p_permanent,false) or q.attempts>=8 then 'dead' else 'retry' end;
  v_delay:=least(3600,greatest(1,(30*power(2,least(q.attempts-1,7))*(0.8+random()*0.4))::integer));
  update public.reminder_outbox set state=v_state,next_attempt_at=case when v_state='retry' then now()+make_interval(secs=>v_delay) else next_attempt_at end,
    last_error_class=v_safe,lease_token=null,lease_expires_at=null,updated_at=now() where id=q.id;
  return v_state;
end $$;

revoke all on function public.upsert_reminder_push_subscription(text,text,text) from public,anon;
revoke all on function public.revoke_reminder_push_subscription(text) from public,anon;
grant execute on function public.upsert_reminder_push_subscription(text,text,text) to authenticated;
grant execute on function public.revoke_reminder_push_subscription(text) to authenticated;
revoke all on function public.enqueue_due_reminders() from public,anon,authenticated;
revoke all on function public.claim_reminder_jobs(integer) from public,anon,authenticated;
revoke all on function public.prepare_reminder_delivery(uuid,uuid) from public,anon,authenticated;
revoke all on function public.finish_reminder_delivery(uuid,uuid) from public,anon,authenticated;
revoke all on function public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean) from public,anon,authenticated;
grant execute on function public.enqueue_due_reminders() to service_role;
grant execute on function public.claim_reminder_jobs(integer) to service_role;
grant execute on function public.prepare_reminder_delivery(uuid,uuid) to service_role;
grant execute on function public.finish_reminder_delivery(uuid,uuid) to service_role;
grant execute on function public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean) to service_role;
