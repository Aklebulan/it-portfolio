#!/usr/bin/env bash
# Isolated PostgreSQL integration test. Creates a throwaway local cluster and
# applies the repository migrations; it never connects to hosted services.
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
create schema auth;
create table auth.users(id uuid primary key,email_confirmed_at timestamptz);
create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
SQL

for migration in "$ROOT"/supabase/migrations/*.sql; do
  [[ "$migration" == *202612170004_reminder_age_limit_and_cleanup.sql ]] && continue
  "${PSQL[@]}" -f "$migration" >/dev/null
done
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
echo 'PASS: actual ordered migrations and isolated PostgreSQL scenarios completed.'
