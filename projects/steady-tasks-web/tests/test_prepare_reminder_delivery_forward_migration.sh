#!/usr/bin/env bash
# Disposable local PostgreSQL integration test. Never connects to hosted services.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PG_BIN="/usr/lib/postgresql/17/bin"
BASELINE_BLOB_SHA="885b55c71f9a1e5a535771e4373970a093c352d2"
MIGRATION="$ROOT/supabase/migrations/202612170001_prepare_reminder_delivery_owner_guard.sql"
TMP="$(mktemp -d /tmp/prdm.XXXXXX)"
SOCKET="$TMP/s"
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
  [[ -x "$PG_BIN/$bin" ]] || { echo "Missing PostgreSQL 17 binary: $PG_BIN/$bin" >&2; exit 1; }
done
command -v git >/dev/null
command -v python3 >/dev/null

BASELINE_ACTUAL="$(git -C "$ROOT" hash-object -- supabase/migrations/202612140002_phone_web_push.sql)"
if [[ "$BASELINE_ACTUAL" != "$BASELINE_BLOB_SHA" ]]; then
  echo 'FAIL: phone push migration differs from the pinned baseline blob' >&2
  exit 1
fi
cp "$ROOT/supabase/migrations/202612140002_phone_web_push.sql" "$TMP/baseline.sql"
python3 - "$TMP/baseline.sql" <<'PY'
import hashlib, pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
match = re.search(r'create or replace function public\.prepare_reminder_delivery\(.*?\)\s*returns jsonb.*?as \$\$(.*?)\$\$;', text, re.I | re.S)
if not match or hashlib.md5(match.group(1).encode()).hexdigest() != 'a846daeb555dc2204accf300dd91de46':
    raise SystemExit('Pinned baseline migration is not the expected original function version')
PY

"$PG_BIN/initdb" -D "$DATA" --no-locale --encoding=UTF8 --auth-local=trust --auth-host=reject >/dev/null
mkdir -p "$SOCKET"
"$PG_BIN/pg_ctl" -D "$DATA" -l "$LOG" -o "-k $SOCKET -p $PORT -c listen_addresses=''" -w start >/dev/null

cat > "$TMP/upgrade.sql" <<SQL
\\set ON_ERROR_STOP on
create role anon nologin;
create role authenticated nologin;
create role service_role nologin;
create schema auth;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as \$\$ select nullif(current_setting('test.uid',true),'')::uuid \$\$;
create table public.tasks(
  id uuid primary key, user_id uuid not null, title text not null,
  created_at timestamptz not null default now(), deadline timestamptz not null,
  completed_at timestamptz
);
\\ir $TMP/baseline.sql
insert into auth.users values
 ('00000000-0000-0000-0000-000000000001'),
 ('00000000-0000-0000-0000-000000000002');

-- Demonstrate the old installed body permits the cross-owner payload.
insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
 values('00000000-0000-0000-0000-000000000002','https://fcm.googleapis.com/fcm/send/cross-owner',repeat('C',50),repeat('D',20));
insert into public.tasks(id,user_id,title,deadline)
 values('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000001','cross-owner',now()-interval '1 minute');
insert into public.reminder_outbox(id,task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
 select '20000000-0000-0000-0000-000000000001',t.id,t.deadline,s.id,'leased',
        '30000000-0000-0000-0000-000000000001',now()+interval '5 minutes'
 from public.tasks t cross join public.reminder_push_subscriptions s
 where t.id='10000000-0000-0000-0000-000000000001';
do \$\$
begin
  if public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000001','30000000-0000-0000-0000-000000000001') is null then
    raise exception 'baseline fixture did not reproduce the original cross-owner payload';
  end if;
end
\$\$;

\\ir $MIGRATION

-- The same leased cross-owner job is now suppressed; a matching owner still receives payload.
do \$\$
declare v_payload jsonb;
begin
  v_payload := public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000001','30000000-0000-0000-0000-000000000001');
  if v_payload is not null then raise exception 'cross-owner delivery was not suppressed'; end if;
  if not exists(select 1 from public.reminder_outbox where id='20000000-0000-0000-0000-000000000001' and state='suppressed') then
    raise exception 'cross-owner job did not transition to suppressed';
  end if;

  insert into public.tasks(id,user_id,title,deadline)
    values('10000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000002','same-owner',now()-interval '1 minute');
  insert into public.reminder_outbox(id,task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
    select '20000000-0000-0000-0000-000000000002',t.id,t.deadline,s.id,'leased',
           '30000000-0000-0000-0000-000000000002',now()+interval '5 minutes'
    from public.tasks t cross join public.reminder_push_subscriptions s
    where t.id='10000000-0000-0000-0000-000000000002';
  v_payload := public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000002','30000000-0000-0000-0000-000000000002');
  if v_payload is null or v_payload #>> '{subscription,endpoint}' <> 'https://fcm.googleapis.com/fcm/send/cross-owner' then
    raise exception 'same-owner delivery was incorrectly suppressed or returned wrong payload';
  end if;
end
\$\$;

-- A second application must recognize the corrected body and leave it intact.
\\ir $MIGRATION

-- Now deliberately install an unrecognized body; the migration must reject it without overwriting it.
create or replace function public.prepare_reminder_delivery(p_job_id uuid,p_lease_token uuid)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public,auth as \$\$
begin
  return null;
end
\$\$;
SQL

BOOTSTRAP=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U "$(id -un)" -d postgres)
"${BOOTSTRAP[@]}" -c 'DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '\''postgres'\'') THEN CREATE ROLE postgres SUPERUSER LOGIN; END IF; END $$;' >/dev/null
PSQL=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U postgres -d postgres)
"${PSQL[@]}" -f "$TMP/upgrade.sql" > "$TMP/test.log"
UNKNOWN_BEFORE="$("${PSQL[@]}" -At -c "select md5(prosrc) from pg_proc where oid='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure")"
if "${PSQL[@]}" -f "$MIGRATION" > "$TMP/rejected.log" 2>&1; then
  echo 'FAIL: migration accepted an unexpected function body' >&2
  exit 1
fi
if ! grep -Fq 'installed function body is neither the original nor the corrected version' "$TMP/rejected.log"; then
  echo 'FAIL: migration rejected for an unexpected reason' >&2
  exit 1
fi
UNKNOWN_AFTER="$("${PSQL[@]}" -At -c "select md5(prosrc) from pg_proc where oid='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure")"
if [[ -z "$UNKNOWN_BEFORE" || "$UNKNOWN_BEFORE" != "$UNKNOWN_AFTER" ]]; then
  echo 'FAIL: unexpected function body changed' >&2
  exit 1
fi

# Exercise the complete ordered migration chain in a second empty local database.
"${PSQL[@]}" -c 'create database clean_chain' >/dev/null
CLEAN=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U postgres -d clean_chain)
"${CLEAN[@]}" -c "create schema auth; create table auth.users(id uuid primary key, email_confirmed_at timestamptz); create function auth.uid() returns uuid language sql stable as \$\$ select null::uuid \$\$;" >/dev/null
for f in "$ROOT"/supabase/migrations/*.sql; do
  "${CLEAN[@]}" -f "$f" > /dev/null
done
CLEAN_HASH="$("${CLEAN[@]}" -At -c "select md5(prosrc) from pg_proc where oid='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure")"
[[ "$CLEAN_HASH" == 'b36708d437382ee1c6812fd2b5425c04' ]] || { echo 'FAIL: clean chain did not install the corrected function' >&2; exit 1; }
echo 'PASS: original upgrade, owner isolation, positive control, reapplication, unknown-body rejection, and clean ordered migration chain.'
