-- Private per-user task storage. Run once in Supabase SQL Editor or via Supabase CLI.
create table if not exists public.tasks (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  title text not null check (char_length(btrim(title)) between 1 and 120),
  created_at timestamptz not null default now(),
  deadline timestamptz not null,
  completed_at timestamptz
);

create index if not exists tasks_user_created_idx on public.tasks (user_id, created_at desc);

alter table public.tasks enable row level security;
alter table public.tasks force row level security;

-- No anonymous access. Authenticated users may access only rows owned by auth.uid().
revoke all on public.tasks from public, anon, authenticated;
grant select on public.tasks to authenticated;
grant insert (user_id, title, deadline) on public.tasks to authenticated;
grant update (title, deadline, completed_at) on public.tasks to authenticated;
grant delete on public.tasks to authenticated;

-- Remove any legacy/custom policies first: permissive RLS policies are OR-combined,
-- so an older broad policy would otherwise silently defeat these owner checks.
do $$
declare
  existing_policy text;
begin
  for existing_policy in
    select policyname from pg_policies
    where schemaname = 'public' and tablename = 'tasks'
  loop
    execute format('drop policy %I on public.tasks', existing_policy);
  end loop;
end
$$;

create policy "Users read their own tasks" on public.tasks
  for select to authenticated using ((select auth.uid()) = user_id);

drop policy if exists "Users create their own tasks" on public.tasks;
create policy "Users create their own tasks" on public.tasks
  for insert to authenticated with check ((select auth.uid()) = user_id);

drop policy if exists "Users update their own tasks" on public.tasks;
create policy "Users update their own tasks" on public.tasks
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users delete their own tasks" on public.tasks;
create policy "Users delete their own tasks" on public.tasks
  for delete to authenticated using ((select auth.uid()) = user_id);
