-- One immutable, case-insensitive username per verified Supabase Auth user.
-- Apply after the existing tasks migration. Username-to-email resolution is
-- intentionally server-only (SUPABASE_SERVICE_ROLE_KEY / SUPABASE_SECRET_KEY).
create table if not exists public.account_usernames (
  user_id uuid primary key references auth.users(id) on delete cascade,
  username text not null,
  username_key text not null,
  created_at timestamptz not null default now(),
  constraint account_usernames_username_format check (username ~ '^[A-Za-z][A-Za-z0-9_]{2,19}$'),
  constraint account_usernames_key_matches check (username_key = lower(username)),
  constraint account_usernames_username_key_unique unique (username_key)
);

alter table public.account_usernames enable row level security;
alter table public.account_usernames force row level security;
revoke all on public.account_usernames from public, anon, authenticated;
grant select on public.account_usernames to authenticated;

-- A user can inspect only their own row; no public username directory exists.
drop policy if exists "Users read their own username" on public.account_usernames;
create policy "Users read their own username" on public.account_usernames
  for select to authenticated using ((select auth.uid()) = user_id);

-- The SECURITY DEFINER RPC is the sole write path. It checks the authenticated
-- identity and Auth confirmation at write time, so an unverified signup cannot
-- reserve a name even if it obtains an access token.
create or replace function public.claim_account_username(requested_username text)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $$
declare
  caller_id uuid := auth.uid();
  is_verified boolean;
  normalized text;
begin
  if caller_id is null then
    raise exception 'authentication required' using errcode = '42501';
  end if;
  select (email_confirmed_at is not null) into is_verified
    from auth.users where id = caller_id;
  if coalesce(is_verified, false) is not true then
    raise exception 'verified email required' using errcode = '42501';
  end if;
  if requested_username is null or requested_username !~ '^[A-Za-z][A-Za-z0-9_]{2,19}$' then
    raise exception 'invalid username' using errcode = '22023';
  end if;
  normalized := lower(requested_username);
  insert into public.account_usernames(user_id, username, username_key)
    values (caller_id, requested_username, normalized);
  return requested_username;
end;
$$;

revoke all on function public.claim_account_username(text) from public, anon;
grant execute on function public.claim_account_username(text) to authenticated;

-- Server-side username login uses only user_id to resolve a name, then reads
-- the verified email through Supabase Auth Admin API. Do not grant browser roles
-- any access to other users' rows; service-role credentials stay server-only.
comment on table public.account_usernames is 'Private username claims; no public username-to-email lookup.';
