#!/usr/bin/env bash
# Isolated PostgreSQL adversarial integration scenarios for migrations 002-004.
# This is deliberately not a chronological full replay; it never connects to hosted services.
# See test_chronological_migration_rehearsal.sh for fresh-ledger timestamp order.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PG_BIN="${PG_BIN:-/usr/lib/postgresql/17/bin}"
TMP="$(mktemp -d /tmp/reminder-send-fence.XXXXXX)"
SOCKET="$TMP/socket"
DATA="$TMP/data"
LOG="$TMP/postgres.log"
PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"

cleanup() {
  if [[ -d "$DATA" ]]; then
    "$PG_BIN/pg_ctl" -D "$DATA" -m immediate -w stop >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

for bin in initdb pg_ctl psql; do
  [[ -x "$PG_BIN/$bin" ]] || { echo "Missing PostgreSQL binary: $PG_BIN/$bin" >&2; exit 1; }
done
mkdir -p "$SOCKET"
"$PG_BIN/initdb" -D "$DATA" --no-locale --encoding=UTF8 --auth-local=trust --auth-host=reject >/dev/null
"$PG_BIN/pg_ctl" -D "$DATA" -l "$LOG" -o "-k $SOCKET -p $PORT -c listen_addresses=''" -w start >/dev/null
PSQL=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U "$(id -un)" -d postgres)

"${PSQL[@]}" <<'SQL'
create role anon nologin;
create role authenticated nologin;
create role service_role nologin;
create role postgres superuser login;
create role owner_plain nologin;
create role owner_bypass nologin bypassrls;
create role owner_controlled nologin;
create schema auth;
create table auth.users(id uuid primary key,email_confirmed_at timestamptz);
create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
SQL
# Apply the migration chain as the allowlisted owner, matching the deployment
# identity instead of initdb's arbitrary OS-account superuser.
PSQL=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U postgres -d postgres)

for migration in \
  "$ROOT"/supabase/migrations/202612120001_tasks.sql \
  "$ROOT"/supabase/migrations/202612140001_account_usernames.sql \
  "$ROOT"/supabase/migrations/202612140002_phone_web_push.sql; do
  "${PSQL[@]}" -f "$migration" >/dev/null
done
# Model the documented hosted owner explicitly; initdb uses the current OS
# account instead, so the disposable fixture must not inherit that alias.
"${PSQL[@]}" <<'SQL'
alter function public.prepare_reminder_delivery(uuid,uuid) owner to postgres;
SQL
"${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170001_prepare_reminder_delivery_owner_guard.sql" >/dev/null
"${PSQL[@]}" <<'SQL'
alter table public.tasks owner to postgres;
alter table public.reminder_push_subscriptions owner to postgres;
alter table public.reminder_outbox owner to postgres;
SQL

# Migration 002 must reject a missing or altered parent CASCADE FK before
# changing anything. Compare relevant catalog/comment/function state across
# each expected failure, then restore the disposable fixture to baseline.
snapshot_002_sql=$(cat <<'SQL'
select
  coalesce((select string_agg(c.conname||':'||pg_get_constraintdef(c.oid)||':'||c.convalidated::text||':'||
      c.condeferrable::text||':'||c.condeferred::text||':'||c.confmatchtype::text||':'||c.confupdtype::text||':'||
      c.confdeltype::text||':'||c.conkey::text||':'||c.confkey::text,';' order by c.conname)
    from pg_constraint c where c.conrelid='public.reminder_outbox'::regclass
      and c.conname in ('reminder_outbox_task_id_fkey','reminder_outbox_destination_id_fkey')),'') ||
  '|owners=' || (select string_agg(c.relname||':'||pg_get_userbyid(c.relowner),',' order by c.relname)
    from pg_class c where c.oid in ('public.tasks'::regclass,'public.reminder_push_subscriptions'::regclass,
      'public.reminder_outbox'::regclass)) ||
  '|table_comment=' || coalesce(obj_description('public.reminder_outbox'::regclass,'pg_class'),'NULL') ||
  '|state_comment=' || coalesce(col_description('public.reminder_outbox'::regclass,
    (select attnum from pg_attribute where attrelid='public.reminder_outbox'::regclass and attname='state')),'NULL') ||
  '|state_check=' || coalesce((select pg_get_constraintdef(oid) from pg_constraint
    where conrelid='public.reminder_outbox'::regclass and conname='reminder_outbox_state_check'),'NULL') ||
  '|sending_index=' || (to_regclass('public.reminder_outbox_sending_timeout_idx') is not null)::text ||
  '|enqueue_source=' || md5(pg_get_functiondef('public.enqueue_due_reminders()'::regprocedure));
SQL
)
assert_002_reject() {
  local label="$1" mutation="$2" restore="$3" expected="$4"
  "${PSQL[@]}" -c "$mutation" >/dev/null
  local state_before state_after
  state_before=$("${PSQL[@]}" -Atc "$snapshot_002_sql")
  if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170002_reminder_delivery_send_fence.sql" >"$TMP/$label.log" 2>&1; then
    echo "FAIL: migration 002 accepted adversarial case $label" >&2; exit 1
  fi
  if ! grep -Fq "$expected" "$TMP/$label.log"; then
    echo "FAIL: migration 002 rejected $label for an unexpected reason" >&2; cat "$TMP/$label.log" >&2; exit 1
  fi
  state_after=$("${PSQL[@]}" -Atc "$snapshot_002_sql")
  if [[ "$state_after" != "$state_before" ]]; then
    echo "FAIL: rejected migration 002 case $label left partial changes" >&2; exit 1
  fi
  "${PSQL[@]}" -c "$restore" >/dev/null
  echo "PASS: migration 002 rejects $label without partial changes."
}
"${PSQL[@]}" -c 'alter table public.reminder_outbox drop constraint reminder_outbox_destination_id_fkey' >/dev/null
state_before=$("${PSQL[@]}" -Atc "$snapshot_002_sql")
if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170002_reminder_delivery_send_fence.sql" >"$TMP/missing-fk.log" 2>&1; then
  echo 'FAIL: send-fence migration accepted a missing parent FK' >&2; exit 1
fi
if ! grep -Fq 'outbox deletion constraints must be the validated task/subscription CASCADE pair' "$TMP/missing-fk.log"; then
  echo 'FAIL: missing FK was rejected for an unexpected reason' >&2; cat "$TMP/missing-fk.log" >&2; exit 1
fi
state_after=$("${PSQL[@]}" -Atc "$snapshot_002_sql")
if [[ "$state_after" != "$state_before" ]]; then
  echo 'FAIL: rejected missing-FK migration changed schema/function state' >&2; exit 1
fi
"${PSQL[@]}" -c 'alter table public.reminder_outbox add constraint reminder_outbox_destination_id_fkey foreign key(destination_id) references public.reminder_push_subscriptions(id) on delete cascade' >/dev/null
"${PSQL[@]}" <<'SQL'
alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey;
alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey
  foreign key(task_id) references public.tasks(id) on delete restrict;
SQL
state_before=$("${PSQL[@]}" -Atc "$snapshot_002_sql")
if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170002_reminder_delivery_send_fence.sql" >"$TMP/non-cascade-fk.log" 2>&1; then
  echo 'FAIL: send-fence migration accepted a non-cascading parent FK' >&2; exit 1
fi
if ! grep -Fq 'outbox deletion constraints must be the validated task/subscription CASCADE pair' "$TMP/non-cascade-fk.log"; then
  echo 'FAIL: non-cascading FK was rejected for an unexpected reason' >&2; cat "$TMP/non-cascade-fk.log" >&2; exit 1
fi
state_after=$("${PSQL[@]}" -Atc "$snapshot_002_sql")
if [[ "$state_after" != "$state_before" ]]; then
  echo 'FAIL: rejected non-cascading-FK migration changed schema/function state' >&2; exit 1
fi
"${PSQL[@]}" <<'SQL'
alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey;
alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey
  foreign key(task_id) references public.tasks(id) on delete cascade;
SQL
fk_error='outbox deletion constraints must be the validated task/subscription CASCADE pair'
assert_002_reject 'fk-update-action' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on update cascade on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$fk_error"
assert_002_reject 'fk-match-type' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) match full on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$fk_error"
assert_002_reject 'fk-deferrability' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade deferrable initially deferred" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$fk_error"
assert_002_reject 'fk-unvalidated' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade not valid" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$fk_error"
assert_002_reject 'fk-wrong-parent-column' \
  "alter table public.tasks add column fk_probe uuid; update public.tasks set fk_probe=id; alter table public.tasks add constraint tasks_fk_probe_key unique(fk_probe); alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(fk_probe) on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade; alter table public.tasks drop constraint tasks_fk_probe_key; alter table public.tasks drop column fk_probe" "$fk_error"
assert_002_reject 'fk-wrong-key-count' \
  "alter table public.tasks add constraint tasks_fk_pair_key unique(id,deadline); alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id,scheduled_deadline) references public.tasks(id,deadline) on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade; alter table public.tasks drop constraint tasks_fk_pair_key" "$fk_error"
owner_002_reject='reminder tables must share the allowlisted postgres owner'
for bad_owner in owner_plain owner_bypass; do
  assert_002_reject "fk-owner-$bad_owner" \
    "alter table public.tasks owner to $bad_owner; alter table public.reminder_push_subscriptions owner to $bad_owner; alter table public.reminder_outbox owner to $bad_owner" \
    'alter table public.tasks owner to postgres; alter table public.reminder_push_subscriptions owner to postgres; alter table public.reminder_outbox owner to postgres' \
    "$owner_002_reject"
done
"${PSQL[@]}" -c 'grant postgres to owner_controlled' >/dev/null
assert_002_reject 'fk-owner-membership-bypass' \
  'select 1' 'select 1' \
  'non-superuser role owner_controlled can assume or inherit the reminder-table owner'
"${PSQL[@]}" -c 'revoke postgres from owner_controlled' >/dev/null
"${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170002_reminder_delivery_send_fence.sql" >/dev/null
if [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_constraint where conrelid='public.reminder_outbox'::regclass and contype='f' and convalidated and confdeltype='c' and ((conname='reminder_outbox_task_id_fkey' and confrelid='public.tasks'::regclass) or (conname='reminder_outbox_destination_id_fkey' and confrelid='public.reminder_push_subscriptions'::regclass))")" != 2 ]]; then
  echo 'FAIL: migration 002 did not retain both validated parent CASCADE FKs' >&2; exit 1
fi
# Exercise migration 003 against a live, valid terminal row so any rejected
# migration that reaches cleanup/compaction would leave a detectable data change.
"${PSQL[@]}" <<'SQL'
insert into auth.users(id,email_confirmed_at) values
 ('00000000-0000-0000-0000-000000009901',clock_timestamp());
insert into public.tasks(id,user_id,title,deadline) values
 ('00000000-0000-0000-0000-000000009902','00000000-0000-0000-0000-000000009901','fk validation probe',clock_timestamp()-interval '1 day');
insert into public.reminder_push_subscriptions(id,user_id,endpoint,p256dh,auth_secret) values
 ('00000000-0000-0000-0000-000000009903','00000000-0000-0000-0000-000000009901',
  'https://fcm.googleapis.com/fk-validation-probe',repeat('a',40),repeat('b',16));
insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,attempts,sent_at,created_at,updated_at)
 select t.id,t.deadline,s.id,'sent',7,clock_timestamp()-interval '5 days',clock_timestamp()-interval '6 days',clock_timestamp()-interval '5 days'
 from public.tasks t cross join public.reminder_push_subscriptions s
 where t.id='00000000-0000-0000-0000-000000009902' and s.id='00000000-0000-0000-0000-000000009903';
SQL
snapshot_003_sql=$(cat <<'SQL'
select
  coalesce((select string_agg(c.conname||':'||pg_get_constraintdef(c.oid)||':'||c.convalidated::text||':'||
      c.condeferrable::text||':'||c.condeferred::text||':'||c.confmatchtype::text||':'||c.confupdtype::text||':'||
      c.confdeltype::text||':'||c.conkey::text||':'||c.confkey::text,';' order by c.conname)
    from pg_constraint c where c.conrelid='public.reminder_outbox'::regclass and c.contype='f'),'') ||
  '|owners=' || (select string_agg(c.relname||':'||pg_get_userbyid(c.relowner),',' order by c.relname)
    from pg_class c where c.oid in ('public.tasks'::regclass,'public.reminder_push_subscriptions'::regclass,
      'public.reminder_outbox'::regclass)) ||
  '|account_fks=' || coalesce((select string_agg(c.conname||':'||pg_get_constraintdef(c.oid)||':'||
      c.convalidated::text||':'||c.condeferrable::text||':'||c.condeferred::text||':'||
      c.confmatchtype::text||':'||c.confupdtype::text||':'||c.confdeltype::text||':'||
      c.conkey::text||':'||c.confkey::text,';' order by c.conrelid,c.conname)
    from pg_constraint c where c.contype='f'
      and c.conrelid in ('public.tasks'::regclass,'public.reminder_push_subscriptions'::regclass)), '') ||
  '|probe_row=' || coalesce((select concat_ws(':',state,attempts,lease_token,lease_expires_at,last_error_class,
      created_at,updated_at,sent_at) from public.reminder_outbox where task_id='00000000-0000-0000-0000-000000009902'),'NULL') ||
  '|table_comment=' || coalesce(obj_description('public.reminder_outbox'::regclass,'pg_class'),'NULL') ||
  '|trigger=' || (select count(*)::text from pg_trigger where tgrelid='public.reminder_outbox'::regclass
    and tgname='reminder_outbox_compact_terminal_metadata' and not tgisinternal) ||
  '|function=' || (to_regprocedure('public.compact_terminal_reminder_delivery()') is not null)::text;
SQL
)
assert_003_reject() {
  local label="$1" mutation="$2" restore="$3" expected="$4"
  "${PSQL[@]}" -c "$mutation" >/dev/null
  local state_before state_after
  state_before=$("${PSQL[@]}" -Atc "$snapshot_003_sql")
  if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170003_reminder_delivery_retention_compaction.sql" >"$TMP/$label.log" 2>&1; then
    echo "FAIL: migration 003 accepted adversarial case $label" >&2; exit 1
  fi
  if ! grep -Fq "$expected" "$TMP/$label.log"; then
    echo "FAIL: migration 003 rejected $label for an unexpected reason" >&2; cat "$TMP/$label.log" >&2; exit 1
  fi
  state_after=$("${PSQL[@]}" -Atc "$snapshot_003_sql")
  if [[ "$state_after" != "$state_before" ]]; then
    echo "FAIL: rejected migration 003 case $label left partial changes" >&2; exit 1
  fi
  "${PSQL[@]}" -c "$restore" >/dev/null
  echo "PASS: migration 003 rejects $label without partial changes."
}
retention_fk_error='outbox task/subscription foreign keys are neither absent nor the expected CASCADE pair'
assert_003_reject 'retention-fk-update-action' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on update cascade on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$retention_fk_error"
assert_003_reject 'retention-fk-match-type' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) match full on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$retention_fk_error"
assert_003_reject 'retention-fk-deferrability' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade deferrable initially deferred" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$retention_fk_error"
assert_003_reject 'retention-fk-unvalidated' \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade not valid" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade" "$retention_fk_error"
assert_003_reject 'retention-fk-wrong-parent-column' \
  "alter table public.tasks add column fk_probe uuid; update public.tasks set fk_probe=id; alter table public.tasks add constraint tasks_fk_probe_key unique(fk_probe); alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(fk_probe) on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade; alter table public.tasks drop constraint tasks_fk_probe_key; alter table public.tasks drop column fk_probe" "$retention_fk_error"
assert_003_reject 'retention-fk-wrong-key-count' \
  "alter table public.tasks add constraint tasks_fk_pair_key unique(id,deadline); alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id,scheduled_deadline) references public.tasks(id,deadline) on delete cascade" \
  "alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox add constraint reminder_outbox_task_id_fkey foreign key(task_id) references public.tasks(id) on delete cascade; alter table public.tasks drop constraint tasks_fk_pair_key" "$retention_fk_error"
parent_fk_error='task/subscription account CASCADE foreign keys differ from baseline'
assert_003_reject 'retention-account-fk-update-action' \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on update cascade on delete cascade" \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade" "$parent_fk_error"
assert_003_reject 'retention-account-fk-match-type' \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) match full on delete cascade" \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade" "$parent_fk_error"
assert_003_reject 'retention-account-fk-deferrability' \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade deferrable initially deferred" \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade" "$parent_fk_error"
assert_003_reject 'retention-account-fk-unvalidated' \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade not valid" \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade" "$parent_fk_error"
assert_003_reject 'retention-account-fk-wrong-parent-column' \
  "alter table auth.users add column fk_probe uuid; update auth.users set fk_probe=id; alter table auth.users add constraint auth_users_fk_probe_key unique(fk_probe); alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(fk_probe) on delete cascade" \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade; alter table auth.users drop constraint auth_users_fk_probe_key; alter table auth.users drop column fk_probe" "$parent_fk_error"
assert_003_reject 'retention-account-fk-wrong-key-count' \
  "alter table auth.users add column fk_probe uuid; update auth.users set fk_probe=id; alter table auth.users add constraint auth_users_fk_pair_key unique(id,fk_probe); alter table public.tasks add column fk_probe uuid; update public.tasks set fk_probe=user_id; alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id,fk_probe) references auth.users(id,fk_probe) on delete cascade" \
  "alter table public.tasks drop constraint tasks_user_id_fkey; alter table public.tasks add constraint tasks_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade; alter table public.tasks drop column fk_probe; alter table auth.users drop constraint auth_users_fk_pair_key; alter table auth.users drop column fk_probe" "$parent_fk_error"
assert_003_reject 'retention-account-fk-wrong-delete-action' \
  "alter table public.reminder_push_subscriptions drop constraint reminder_push_subscriptions_user_id_fkey; alter table public.reminder_push_subscriptions add constraint reminder_push_subscriptions_user_id_fkey foreign key(user_id) references auth.users(id) on delete restrict" \
  "alter table public.reminder_push_subscriptions drop constraint reminder_push_subscriptions_user_id_fkey; alter table public.reminder_push_subscriptions add constraint reminder_push_subscriptions_user_id_fkey foreign key(user_id) references auth.users(id) on delete cascade" "$parent_fk_error"
owner_003_reject='reminder tables must share the allowlisted postgres owner'
for bad_owner in owner_plain owner_bypass; do
  assert_003_reject "retention-owner-$bad_owner" \
    "alter table public.tasks owner to $bad_owner; alter table public.reminder_push_subscriptions owner to $bad_owner; alter table public.reminder_outbox owner to $bad_owner" \
    'alter table public.tasks owner to postgres; alter table public.reminder_push_subscriptions owner to postgres; alter table public.reminder_outbox owner to postgres' \
    "$owner_003_reject"
done
"${PSQL[@]}" -c 'grant postgres to owner_controlled' >/dev/null
assert_003_reject 'retention-owner-membership-bypass' \
  'select 1' 'select 1' \
  'non-superuser role owner_controlled can assume or inherit the reminder-table owner'
"${PSQL[@]}" -c 'revoke postgres from owner_controlled' >/dev/null
"${PSQL[@]}" -c "delete from auth.users where id='00000000-0000-0000-0000-000000009901'" >/dev/null
# Apply the unrelated username ACL migration here only as adversarial-test
# setup; this placement is intentionally nonchronological and is not evidence
# for the ordered full-replay test added separately.
"${PSQL[@]}" -f "$ROOT/supabase/migrations/202612180001_account_usernames_service_role_select.sql" >/dev/null
# Simulate controlled FK schema drift so migration 003's fail-closed orphan
# and ordinary-cleanup paths can be exercised despite 002 preserving cascades.
"${PSQL[@]}" -c 'alter table public.reminder_outbox drop constraint reminder_outbox_task_id_fkey; alter table public.reminder_outbox drop constraint reminder_outbox_destination_id_fkey' >/dev/null
# Migration 003 must fail closed rather than silently discarding an orphaned
# sending/uncertain fence, and its transaction must roll back all DDL. Ordinary
# orphaned records are still removed under the approved parent-deletion policy.
"${PSQL[@]}" <<'SQL'
insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at) values
 ('70000000-0000-0000-0000-000000000001',clock_timestamp()-interval '1 day','71000000-0000-0000-0000-000000000001','sending','72000000-0000-0000-0000-000000000001',clock_timestamp()+interval '5 minutes'),
 ('70000000-0000-0000-0000-000000000002',clock_timestamp()-interval '1 day','71000000-0000-0000-0000-000000000002','uncertain','72000000-0000-0000-0000-000000000002',clock_timestamp()+interval '5 minutes'),
 ('70000000-0000-0000-0000-000000000003',clock_timestamp()-interval '1 day','71000000-0000-0000-0000-000000000003','suppressed',null,null);
SQL
if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170003_reminder_delivery_retention_compaction.sql" >"$TMP/unresolved-orphans.log" 2>&1; then
  echo 'FAIL: retention migration silently discarded unresolved orphan fences' >&2; exit 1
fi
if ! grep -Fq 'unresolved sending/uncertain orphan rows require explicit provider-outcome and privacy resolution' "$TMP/unresolved-orphans.log"; then
  echo 'FAIL: unresolved orphan rows rejected for an unexpected reason' >&2; cat "$TMP/unresolved-orphans.log" >&2; exit 1
fi
if [[ "$("${PSQL[@]}" -Atc "select count(*) from public.reminder_outbox where task_id in ('70000000-0000-0000-0000-000000000001','70000000-0000-0000-0000-000000000002','70000000-0000-0000-0000-000000000003')")" != 3 ]] \
  || [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_constraint where conrelid='public.reminder_outbox'::regclass and contype='f' and conkey && (select array_agg(attnum::smallint) from pg_attribute where attrelid='public.reminder_outbox'::regclass and attname in ('task_id','destination_id'))")" != 0 ]] \
  || [[ "$("${PSQL[@]}" -Atc "select to_regclass('public.reminder_outbox_compact_terminal_metadata') is not null")" != f ]]; then
  echo 'FAIL: rejected retention migration changed rows or partially installed schema' >&2; exit 1
fi
"${PSQL[@]}" -c "delete from public.reminder_outbox where task_id in ('70000000-0000-0000-0000-000000000001','70000000-0000-0000-0000-000000000002')" >/dev/null
# Hold a parent-table writer lock: migration 003 must wait for that transaction,
# then complete the cleanup/constraint restoration in one transaction.
PGAPPNAME=retention_migration_lock_holder "${PSQL[@]}" <<'SQL' >"$TMP/migration-lock-holder.log" 2>&1 &
BEGIN;
LOCK TABLE public.tasks IN ROW EXCLUSIVE MODE;
SELECT pg_sleep(3);
COMMIT;
SQL
migration_lock_pid=$!
lock_holder_ready=0
for _ in $(seq 1 100); do
  if [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_stat_activity where application_name='retention_migration_lock_holder' and wait_event='PgSleep'")" == 1 ]]; then lock_holder_ready=1; break; fi
  sleep 0.03
done
if [[ "$lock_holder_ready" != 1 ]]; then
  wait "$migration_lock_pid" || true
  echo 'FAIL: migration lock fixture did not acquire its parent lock' >&2
  cat "$TMP/migration-lock-holder.log" >&2
  "${PSQL[@]}" -c "select application_name,state,wait_event_type,wait_event,left(query,120) from pg_stat_activity where application_name like 'retention_migration_%'" >&2 || true
  exit 1
fi
PGAPPNAME=retention_migration_under_test "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170003_reminder_delivery_retention_compaction.sql" >"$TMP/migration-lock.log" 2>&1 &
migration_pid=$!
migration_waiting=0
for _ in $(seq 1 100); do
  if [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_stat_activity where application_name='retention_migration_under_test' and wait_event_type='Lock'")" == 1 ]]; then migration_waiting=1; break; fi
  if ! kill -0 "$migration_pid" 2>/dev/null; then break; fi
  sleep 0.03
done
if [[ "$migration_waiting" != 1 ]]; then wait "$migration_lock_pid" || true; wait "$migration_pid" || true; echo 'FAIL: retention migration did not serialize on parent locks' >&2; cat "$TMP/migration-lock.log" >&2; exit 1; fi
wait "$migration_lock_pid"
if ! wait "$migration_pid"; then cat "$TMP/migration-lock.log" >&2; echo 'FAIL: retention migration failed after writer drained' >&2; exit 1; fi
if [[ "$("${PSQL[@]}" -Atc "select count(*) from public.reminder_outbox where task_id='70000000-0000-0000-0000-000000000003'")" != 0 ]]; then
  echo 'FAIL: ordinary orphan row was not removed under approved privacy policy' >&2; exit 1
fi
echo 'PASS: unresolved orphan fences abort with full rollback; migration locks parent/outbox tables; ordinary orphans are privacy-cleaned.'
# Unknown pre-existing cleanup routine with a browser-role grant must be
# rejected before CREATE OR REPLACE can preserve that grant.
"${PSQL[@]}" <<'SQL'
create function public.cleanup_expired_reminder_deliveries(integer) returns bigint
 language sql security definer set search_path=pg_catalog,public as $$ select 0::bigint $$;
grant execute on function public.cleanup_expired_reminder_deliveries(integer) to anon;
SQL
if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170004_reminder_age_limit_and_cleanup.sql" >"$TMP/extra-grant.log" 2>&1; then
  echo 'FAIL: age migration replaced an unknown cleanup RPC with extra ACL' >&2; exit 1
fi
if ! grep -Fq 'cleanup RPC already exists' "$TMP/extra-grant.log"; then
  echo 'FAIL: unknown cleanup RPC rejected for an unexpected reason' >&2; exit 1
fi
if [[ "$("${PSQL[@]}" -Atc "select has_function_privilege('anon','public.cleanup_expired_reminder_deliveries(integer)','EXECUTE')")" != t ]]; then
  echo 'FAIL: unknown cleanup grant fixture was not preserved for assertion' >&2; exit 1
fi
"${PSQL[@]}" -c 'drop function public.cleanup_expired_reminder_deliveries(integer)' >/dev/null
# Save the exact audited predecessor definition so the positive migration case
# can restore this disposable fixture after exercising the rejection path.
"${PSQL[@]}" -Atc "select pg_get_functiondef('public.enqueue_due_reminders()'::regprocedure)" >"$TMP/enqueue-before.sql"
# Change only a predecessor RPC body with CREATE OR REPLACE. PostgreSQL must
# preserve its signature, owner, ACL, and function configuration; migration 004
# must reject the source fingerprint before any of its DDL/comments commit.
"${PSQL[@]}" <<'SQL'
begin;
create temp table drift_rpc_before on commit drop as
  select oid,proowner,proacl,proconfig from pg_proc
  where oid='public.enqueue_due_reminders()'::regprocedure;
create or replace function public.enqueue_due_reminders() returns bigint
 language plpgsql security definer set search_path=pg_catalog,public,auth as $$
begin
  return 0;
end $$;
do $$
begin
  if (select count(*) from drift_rpc_before)<>1
     or not exists(select 1 from drift_rpc_before b join pg_proc p on p.oid=b.oid
       where p.proowner=b.proowner and p.proacl is not distinct from b.proacl
         and p.proconfig is not distinct from b.proconfig
         and p.pronargs=0 and p.prorettype='bigint'::regtype) then
    raise exception 'source-drift fixture changed signature, owner, ACL, or configuration';
  end if;
end $$;
commit;
SQL
snapshot_sql=$(cat <<'SQL'
with target as (
  select p.oid,md5(pg_get_functiondef(p.oid)) || ':' || p.proowner::text || ':' ||
    coalesce(p.proacl::text,'NULL') || ':' || coalesce(p.proconfig::text,'NULL') || ':' ||
    coalesce(obj_description(p.oid,'pg_proc'),'NULL') as value
  from pg_proc p where p.oid in (
    'public.enqueue_due_reminders()'::regprocedure,
    'public.claim_reminder_jobs(integer)'::regprocedure,
    'public.prepare_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.begin_reminder_delivery(uuid,uuid)'::regprocedure,
    'public.fail_reminder_delivery(uuid,uuid,text,boolean,boolean)'::regprocedure
  )
)
select coalesce((select string_agg(value,'|' order by oid) from target),'') ||
  '|table_comment=' || coalesce(obj_description('public.reminder_outbox'::regclass,'pg_class'),'NULL') ||
  '|age_helper=' || (to_regprocedure('public.reminder_deadline_within_age(timestamp with time zone,timestamp with time zone)') is not null)::text ||
  '|cleanup_rpc=' || (to_regprocedure('public.cleanup_expired_reminder_deliveries(integer)') is not null)::text ||
  '|cleanup_index=' || (to_regclass('public.reminder_outbox_cleanup_deadline_idx') is not null)::text;
SQL
)
drift_state_before=$("${PSQL[@]}" -Atc "$snapshot_sql")
if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170004_reminder_age_limit_and_cleanup.sql" >"$TMP/source-drift.log" 2>&1; then
  echo 'FAIL: age migration accepted changed predecessor RPC source' >&2; exit 1
fi
if ! grep -Fq 'pre-004 reminder RPC source differs from audited migration 003' "$TMP/source-drift.log"; then
  echo 'FAIL: source drift was rejected for an unexpected reason' >&2; cat "$TMP/source-drift.log" >&2; exit 1
fi
drift_state_after=$("${PSQL[@]}" -Atc "$snapshot_sql")
if [[ "$drift_state_after" != "$drift_state_before" ]]; then
  echo 'FAIL: rejected source drift migration left partial schema/function changes' >&2; exit 1
fi
echo 'PASS: changed predecessor RPC source rejected; signature/owner/ACL/config preserved and migration left no partial changes.'
# Restore the exact captured enqueue definition before testing successful 004.
"${PSQL[@]}" -f "$TMP/enqueue-before.sql" >/dev/null
"${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170004_reminder_age_limit_and_cleanup.sql" >/dev/null
# Confirm the retention migration is idempotent. Do not reapply migration 002
# after 003: 003 intentionally removes its predecessor FKs.
"${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170003_reminder_delivery_retention_compaction.sql" >/dev/null
"${PSQL[@]}" -f "$ROOT/tests/reminder_delivery_send_fence_integration.sql"
# Hold a terminal-row update lock while a concurrent enqueue attempts the same
# due task keys. The writer transition/compaction is atomic; unique keys prevent
# the enqueue from creating a duplicate after it waits for the row lock.
PGAPPNAME=retention_compaction_writer "${PSQL[@]}" <<'SQL' >"$TMP/race-writer.log" 2>&1 &
BEGIN;
UPDATE public.reminder_outbox SET updated_at=now()
 WHERE task_id='10000000-0000-0000-0000-000000000011' AND state='sent';
SELECT pg_sleep(2);
COMMIT;
SQL
writer_pid=$!
race_ready=0
for _ in $(seq 1 100); do
  if [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_stat_activity where application_name='retention_compaction_writer' and wait_event='PgSleep'")" == "1" ]]; then
    race_ready=1; break
  fi
  sleep 0.05
done
if [[ "$race_ready" != 1 ]]; then
  wait "$writer_pid" || true
  echo 'FAIL: concurrent terminal writer did not acquire its row lock' >&2; exit 1
fi
race_enqueue="$("${PSQL[@]}" -Atc 'select public.enqueue_due_reminders()')"
wait "$writer_pid"
if [[ "$race_enqueue" != 0 ]]; then
  echo "FAIL: concurrent enqueue inserted $race_enqueue duplicate jobs" >&2; exit 1
fi
echo 'PASS: concurrent terminal compaction and enqueue preserved the unique dedupe key.'
# Simulate old terminal rows whose history predates the compaction trigger, then
# reapply 003 and verify they compact without becoming claimable.
"${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170003_reminder_delivery_retention_compaction.sql" >/dev/null
"${PSQL[@]}" -f "$ROOT/tests/reminder_delivery_retention_postflight.sql"
"${PSQL[@]}" -f "$ROOT/tests/reminder_age_limit_integration.sql"
# A concurrent cleanup skips a locked terminal row instead of waiting or
# deleting underneath a transaction. A later pass removes it after commit.
"${PSQL[@]}" <<'SQL'
insert into public.tasks(id,user_id,title,deadline) values
 ('20000000-0000-0000-0000-000000000030','00000000-0000-0000-0000-000000000003','cleanup race',clock_timestamp()-interval '40 days');
insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state)
 select t.id,t.deadline,s.id,'sent' from public.tasks t join public.reminder_push_subscriptions s on s.user_id=t.user_id
 where t.id='20000000-0000-0000-0000-000000000030' limit 1;
SQL
PGAPPNAME=age_cleanup_lock "${PSQL[@]}" <<'SQL' >"$TMP/age-lock.log" 2>&1 &
BEGIN;
SELECT id FROM public.reminder_outbox WHERE task_id='20000000-0000-0000-0000-000000000030' FOR UPDATE;
SELECT pg_sleep(2);
COMMIT;
SQL
lock_pid=$!
lock_ready=0
for _ in $(seq 1 100); do
  if [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_stat_activity where application_name='age_cleanup_lock' and wait_event='PgSleep'")" == "1" ]]; then lock_ready=1; break; fi
  sleep 0.05
done
if [[ "$lock_ready" != 1 ]]; then wait "$lock_pid" || true; echo 'FAIL: age cleanup fixture did not acquire row lock' >&2; exit 1; fi
race_cleanup="$("${PSQL[@]}" -Atc 'select public.cleanup_expired_reminder_deliveries(500)')"
if [[ "$race_cleanup" != 0 ]]; then echo "FAIL: concurrent cleanup deleted $race_cleanup locked rows" >&2; exit 1; fi
wait "$lock_pid"
if [[ "$("${PSQL[@]}" -Atc 'select public.cleanup_expired_reminder_deliveries(500)')" != 1 ]]; then echo 'FAIL: post-lock cleanup did not remove terminal row' >&2; exit 1; fi
echo 'PASS: cleanup safely skips concurrent row locks and deletes on a later pass.'
# begin must wait for committed edits/revocations and authorize against the
# post-wait rows, not stale MVCC values.
"${PSQL[@]}" <<'SQL'
insert into public.tasks(id,user_id,title,deadline) values
 ('20000000-0000-0000-0000-000000000031','00000000-0000-0000-0000-000000000003','begin task race',clock_timestamp()-interval '1 minute'),
 ('20000000-0000-0000-0000-000000000032','00000000-0000-0000-0000-000000000003','begin subscription race',clock_timestamp()-interval '1 minute');
insert into public.reminder_outbox(task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
 select t.id,t.deadline,s.id,'leased',case t.id when '20000000-0000-0000-0000-000000000031' then '30000000-0000-0000-0000-000000000031'::uuid else '30000000-0000-0000-0000-000000000032'::uuid end,clock_timestamp()+interval '5 minutes'
 from public.tasks t join public.reminder_push_subscriptions s on s.user_id=t.user_id
 where t.id in ('20000000-0000-0000-0000-000000000031','20000000-0000-0000-0000-000000000032')
 and s.revoked_at is null;
SQL
PGAPPNAME=begin_task_edit "${PSQL[@]}" <<'SQL' >"$TMP/begin-task.log" 2>&1 &
BEGIN;
UPDATE public.tasks SET completed_at=clock_timestamp() WHERE id='20000000-0000-0000-0000-000000000031';
SELECT pg_sleep(1);
COMMIT;
SQL
edit_pid=$!
for _ in $(seq 1 100); do [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_stat_activity where application_name='begin_task_edit' and wait_event='PgSleep'")" == 1 ]] && break; sleep 0.03; done
begin_task="$("${PSQL[@]}" -Atc "select public.begin_reminder_delivery((select id from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000031'),'30000000-0000-0000-0000-000000000031')")"
wait "$edit_pid"
if [[ "$begin_task" != f ]]; then echo 'FAIL: begin authorized using stale task state' >&2; exit 1; fi
PGAPPNAME=begin_subscription_revoke "${PSQL[@]}" <<'SQL' >"$TMP/begin-sub.log" 2>&1 &
BEGIN;
UPDATE public.reminder_push_subscriptions SET revoked_at=clock_timestamp()
 WHERE id=(select destination_id from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000032');
SELECT pg_sleep(1);
COMMIT;
SQL
revoke_pid=$!
for _ in $(seq 1 100); do [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_stat_activity where application_name='begin_subscription_revoke' and wait_event='PgSleep'")" == 1 ]] && break; sleep 0.03; done
begin_sub="$("${PSQL[@]}" -Atc "select public.begin_reminder_delivery((select id from public.reminder_outbox where task_id='20000000-0000-0000-0000-000000000032'),'30000000-0000-0000-0000-000000000032')")"
wait "$revoke_pid"
if [[ "$begin_sub" != f ]]; then echo 'FAIL: begin authorized using stale subscription state' >&2; exit 1; fi
echo 'PASS: concurrent committed task edits and subscription revocation block begin authorization.'
# Reapplying predecessor 002 after 004 must fail before changing age guards.
if "${PSQL[@]}" -f "$ROOT/supabase/migrations/202612170002_reminder_delivery_send_fence.sql" >"$TMP/downgrade.log" 2>&1; then
  echo 'FAIL: predecessor migration 002 was allowed after age-limit migration 004' >&2; exit 1
fi
if ! grep -Fq 'age-limit migration 004 is present' "$TMP/downgrade.log"; then
  echo 'FAIL: downgrade guard rejected for an unexpected reason' >&2; exit 1
fi
if ! "${PSQL[@]}" -Atc "select pg_get_functiondef('public.begin_reminder_delivery(uuid,uuid)'::regprocedure) like '%reminder_deadline_within_age%'" | grep -qx t; then
  echo 'FAIL: predecessor reapplication altered the 14-day send guard' >&2; exit 1
fi
echo 'PASS: reapplying predecessor 002 fails closed without removing age guards.'
echo 'PASS: adversarial send-fence and retention PostgreSQL scenarios completed; this script is not a chronological full replay.'
