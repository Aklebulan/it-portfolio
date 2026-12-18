#!/usr/bin/env bash
# Fresh disposable PostgreSQL replay of the complete checked-in migration set.
# This validates timestamp order and version-ledger behavior locally only; it
# neither contacts a hosted database nor establishes deployability.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MIGRATIONS="$ROOT/supabase/migrations"
PG_BIN="${PG_BIN:-/usr/lib/postgresql/17/bin}"
TMP="$(mktemp -d /tmp/steady-migration-chronology.XXXXXX)"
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
  [[ -x "$PG_BIN/$bin" ]] || { echo "FAIL: missing PostgreSQL binary $PG_BIN/$bin" >&2; exit 1; }
done

# Lock the scope: if a migration is added or removed, update the intended
# chronological rehearsal explicitly rather than silently omitting it.
expected=(
  202612120001_tasks.sql
  202612140001_account_usernames.sql
  202612140002_phone_web_push.sql
  202612170001_prepare_reminder_delivery_owner_guard.sql
  202612170002_reminder_delivery_send_fence.sql
  202612170003_reminder_delivery_retention_compaction.sql
  202612170004_reminder_age_limit_and_cleanup.sql
  202612180001_account_usernames_service_role_select.sql
)
mapfile -t actual < <(find "$MIGRATIONS" -maxdepth 1 -type f -name '*.sql' -printf '%f\n' | sort)
if [[ "${actual[*]}" != "${expected[*]}" ]]; then
  printf 'FAIL: migration set/order differs from reviewed rehearsal list.\nExpected: %s\nActual:   %s\n' \
    "${expected[*]}" "${actual[*]}" >&2
  exit 1
fi

mkdir -p "$SOCKET"
"$PG_BIN/initdb" -D "$DATA" --no-locale --encoding=UTF8 --auth-local=trust --auth-host=reject >/dev/null
"$PG_BIN/pg_ctl" -D "$DATA" -l "$LOG" -o "-k $SOCKET -p $PORT -c listen_addresses=''" -w start >/dev/null
PSQL=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U "$(id -un)" -d postgres)

"${PSQL[@]}" <<'SQL'
create role anon nologin;
create role authenticated nologin;
create role service_role nologin;
create role postgres superuser login;
create schema auth;
create table auth.users(id uuid primary key,email_confirmed_at timestamptz);
create function auth.uid() returns uuid language sql stable as
  $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
-- Disposable analogue of Supabase's version ledger. The runner records a
-- version only after its SQL file succeeds and skips already-ledgered versions.
create schema supabase_migrations;
create table supabase_migrations.schema_migrations(
  version text primary key,
  name text not null,
  statements text[]
);
SQL

# Supabase migration files execute as the allowlisted postgres role. Use that
# identity for the ordered replay so function ownership checks model deployment.
PSQL=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U postgres -d postgres)

apply_migration() {
  local file="$1" version name already
  file="$MIGRATIONS/$file"
  version="$(basename "$file")"
  name="${version#*_}"
  version="${version%%_*}"
  already="$("${PSQL[@]}" -Atc "select count(*) from supabase_migrations.schema_migrations where version='$version'")"
  if [[ "$already" == 1 ]]; then
    echo "SKIP: $version is already present in the version ledger"
    return
  elif [[ "$already" != 0 ]]; then
    echo "FAIL: ledger contains duplicate version rows for $version" >&2
    exit 1
  fi
  "${PSQL[@]}" -f "$file" >/dev/null
  "${PSQL[@]}" -v version="$version" -v name="$name" <<'SQL' >/dev/null
insert into supabase_migrations.schema_migrations(version,name,statements)
values (:'version', :'name', array[]::text[]);
SQL
  echo "PASS: applied $version ($name)"
}

for file in "${expected[@]}"; do
  apply_migration "$file"
  case "$file" in
    202612170003_*)
      # 003 deliberately preserves the validated CASCADE pair; it is not an
      # age-expiry migration. This is the clean baseline, unlike the adversarial
      # FK-drift/orphan branch in the broader send-fence integration test.
      if [[ "$("${PSQL[@]}" -Atc "select count(*) from pg_constraint c where c.conrelid='public.reminder_outbox'::regclass and c.contype='f' and c.convalidated and c.confdeltype='c' and ((c.conname='reminder_outbox_task_id_fkey' and c.confrelid='public.tasks'::regclass) or (c.conname='reminder_outbox_destination_id_fkey' and c.confrelid='public.reminder_push_subscriptions'::regclass))")" != 2 ]]; then
        echo 'FAIL: migration 003 did not retain the two validated CASCADE foreign keys' >&2
        exit 1
      fi
      ;;
    202612170004_*)
      # 004 intentionally differs from 003 by imposing a 14-day send-age
      # window and adding cleanup. Check exact inclusive boundary behavior.
      if ! "${PSQL[@]}" -Atc "with t as materialized (select clock_timestamp() as checked_at) select public.reminder_deadline_within_age(t.checked_at-interval '14 days',t.checked_at) and not public.reminder_deadline_within_age(t.checked_at-interval '14 days 1 microsecond',t.checked_at) and not public.reminder_deadline_within_age(t.checked_at+interval '1 microsecond',t.checked_at) and to_regprocedure('public.cleanup_expired_reminder_deliveries(integer)') is not null from t" | grep -qx t; then
        echo 'FAIL: migration 004 age boundary or cleanup postcondition differs' >&2
        exit 1
      fi
      ;;
  esac
done

# Ledger completeness/order proves the local runner recorded each successful
# migration exactly once and did not use a manually reordered apply sequence.
ledger="$("${PSQL[@]}" -Atc "select string_agg(version, ',' order by version) from supabase_migrations.schema_migrations")"
expected_ledger=""
for file in "${expected[@]}"; do
  version="${file%%_*}"
  expected_ledger="${expected_ledger:+$expected_ledger,}$version"
done
if [[ "$ledger" != "$expected_ledger" ]]; then
  echo "FAIL: ledger sequence mismatch: $ledger" >&2
  exit 1
fi
if ! "${PSQL[@]}" -Atc "select has_table_privilege('service_role','public.account_usernames','SELECT') and not has_table_privilege('service_role','public.account_usernames','INSERT') and not has_table_privilege('service_role','public.account_usernames','UPDATE') and not has_table_privilege('service_role','public.account_usernames','DELETE') and not has_table_privilege('service_role','public.account_usernames','TRUNCATE')" | grep -qx t; then
  echo 'FAIL: migration 180001 did not leave service_role with SELECT-only table access' >&2
  exit 1
fi

echo 'PASS: all eight repository migrations replayed in exact timestamp order with fresh-ledger semantics.'
echo 'PASS: clean baseline retains the migration 003 CASCADE pair; migration 004 adds the inclusive 14-day guard and cleanup; 180001 grants only SELECT.'
echo 'NOTE: disposable local rehearsal only; no hosted migration state or deployability was tested.'
