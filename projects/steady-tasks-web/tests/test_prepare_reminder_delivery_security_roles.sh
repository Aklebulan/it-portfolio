#!/usr/bin/env bash
# Disposable local PostgreSQL security integration test. Never connects to hosted services.
# Hard-capped at 90 seconds, including setup and cleanup.
set -euo pipefail
if [[ "${1:-}" != --inner ]]; then exec timeout --signal=TERM --kill-after=5s 90s "$0" --inner; fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PG_BIN=/usr/lib/postgresql/17/bin
ORIGINAL="$ROOT/supabase/migrations/202612140002_phone_web_push.sql"
CANDIDATE="$ROOT/supabase/migrations/202612170001_prepare_reminder_delivery_owner_guard.sql"
TMP="$(mktemp -d /tmp/prds.XXXXXX)"; SOCKET="$TMP/socket"; DATA="$TMP/data"; LOG="$TMP/postgres.log"
PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
cleanup() { if [[ -d "$DATA" ]]; then "$PG_BIN/pg_ctl" -D "$DATA" -m immediate -w stop >/dev/null 2>&1 || true; fi; rm -rf "$TMP"; }
trap cleanup EXIT
for bin in initdb pg_ctl psql; do [[ -x "$PG_BIN/$bin" ]] || { echo "FAIL: missing PostgreSQL 17 binary $bin" >&2; exit 1; }; done
command -v timeout >/dev/null; command -v python3 >/dev/null
[[ -f "$ORIGINAL" && -f "$CANDIDATE" ]] || { echo 'FAIL: required migrations missing' >&2; exit 1; }
"$PG_BIN/initdb" -D "$DATA" --no-locale --encoding=UTF8 --auth-local=trust --auth-host=reject >/dev/null
mkdir -p "$SOCKET"
"$PG_BIN/pg_ctl" -D "$DATA" -l "$LOG" -o "-k $SOCKET -p $PORT -c listen_addresses=''" -w start >/dev/null
PSQL=("$PG_BIN/psql" -X -v ON_ERROR_STOP=1 -h "$SOCKET" -p "$PORT" -U "$(id -un)" -d postgres)
cat > "$TMP/setup.sql" <<SQL
\set ON_ERROR_STOP on
create role anon nologin nosuperuser nobypassrls;
create role authenticated nologin nosuperuser nobypassrls;
create role service_role nologin nosuperuser nobypassrls;
create role function_owner nologin nosuperuser nobypassrls;
create role bypass_owner nologin nosuperuser bypassrls;
create role postgres superuser;
create role owner_controlled nologin nosuperuser nobypassrls;
create schema auth;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as \$\$ select null::uuid \$\$;
create table public.tasks(id uuid primary key,user_id uuid not null,title text not null,created_at timestamptz not null default now(),deadline timestamptz not null,completed_at timestamptz);
\ir $ORIGINAL
alter function public.prepare_reminder_delivery(uuid,uuid) owner to postgres;
\ir $CANDIDATE
alter table public.tasks enable row level security;
alter table public.tasks force row level security;
grant create,usage on schema public to function_owner,bypass_owner;
grant usage on schema public to service_role,anon,authenticated;
grant select,update on public.tasks,public.reminder_outbox,public.reminder_push_subscriptions to function_owner,bypass_owner;
insert into auth.users values ('00000000-0000-0000-0000-000000000001'),('00000000-0000-0000-0000-000000000002');
insert into public.reminder_push_subscriptions(id,user_id,endpoint,p256dh,auth_secret) values ('40000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002','https://fcm.googleapis.com/fcm/send/owner-two',repeat('C',50),repeat('D',20));
insert into public.tasks(id,user_id,title,deadline) values ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000001','cross-owner',now()-interval '1 minute'),('10000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000002','same-owner',now()-interval '1 minute');
insert into public.reminder_outbox(id,task_id,scheduled_deadline,destination_id,state,lease_token,lease_expires_at)
select x.job_id,t.id,t.deadline,'40000000-0000-0000-0000-000000000001','leased',x.token,now()+interval '5 minutes'
from (values ('20000000-0000-0000-0000-000000000001'::uuid,'10000000-0000-0000-0000-000000000001'::uuid,'30000000-0000-0000-0000-000000000001'::uuid),('20000000-0000-0000-0000-000000000002'::uuid,'10000000-0000-0000-0000-000000000002'::uuid,'30000000-0000-0000-0000-000000000002'::uuid)) x(job_id,task_id,token) join public.tasks t on t.id=x.task_id;
SQL
"${PSQL[@]}" -f "$TMP/setup.sql" > "$TMP/setup.log"
owner_snapshot() { "${PSQL[@]}" -qAt -c "select r.rolname||':'||md5(p.prosrc)||':'||coalesce(p.proacl::text,'NULL') from pg_proc p join pg_roles r on r.oid=p.proowner where p.oid='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure"; }
expect_owner_rejected() {
  local label="$1" expected="$2" before after
  before="$(owner_snapshot)"
  if "${PSQL[@]}" -f "$CANDIDATE" >"$TMP/owner-$label.log" 2>&1; then
    echo "FAIL: migration 001 accepted owner case $label" >&2; exit 1
  fi
  grep -Fq "$expected" "$TMP/owner-$label.log" || { echo "FAIL: migration 001 rejected $label for an unexpected reason" >&2; cat "$TMP/owner-$label.log" >&2; exit 1; }
  after="$(owner_snapshot)"
  [[ "$after" == "$before" ]] || { echo "FAIL: rejected owner case $label changed function body/owner/ACL" >&2; exit 1; }
  echo "PASS: migration 001 rejects $label without partial changes."
}
for bad_owner in function_owner bypass_owner; do
  "${PSQL[@]}" -c "alter function public.prepare_reminder_delivery(uuid,uuid) owner to $bad_owner" >/dev/null
  expect_owner_rejected "$bad_owner" 'function owner must be the allowlisted postgres role'
  "${PSQL[@]}" -c 'alter function public.prepare_reminder_delivery(uuid,uuid) owner to postgres' >/dev/null
done
"${PSQL[@]}" -c 'grant postgres to owner_controlled' >/dev/null
expect_owner_rejected 'membership-bypass' 'non-superuser role owner_controlled can assume or inherit the function owner'
"${PSQL[@]}" -c 'revoke postgres from owner_controlled' >/dev/null
"${PSQL[@]}" -f "$CANDIDATE" >/dev/null
echo 'PASS: migration 001 accepts the expected postgres owner and safe reapplication.'
cat > "$TMP/check_acl.sql" <<'SQL'
DO $$ declare f oid := 'public.prepare_reminder_delivery(uuid,uuid)'::regprocedure; pub boolean; begin
select exists(select 1 from pg_proc p,lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a where p.oid=f and a.grantee=0 and a.privilege_type='EXECUTE') into pub;
if pub or has_function_privilege('anon',f,'EXECUTE') or has_function_privilege('authenticated',f,'EXECUTE') or not has_function_privilege('service_role',f,'EXECUTE') then
raise exception 'EXECUTE ACL failure: PUBLIC %, anon %, authenticated %, service_role %',pub,has_function_privilege('anon',f,'EXECUTE'),has_function_privilege('authenticated',f,'EXECUTE'),has_function_privilege('service_role',f,'EXECUTE'); end if; end $$;
SQL
"${PSQL[@]}" -f "$TMP/check_acl.sql" >/dev/null
expect_denied() { local role="$1" out="$TMP/denied-$1.log"; if "${PSQL[@]}" -c "SET ROLE $role; SELECT public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000001','30000000-0000-0000-0000-000000000001');" >"$out" 2>&1; then echo "FAIL: $role unexpectedly executed function" >&2; exit 1; fi; grep -Fq 'permission denied for function prepare_reminder_delivery' "$out" || { echo "FAIL: $role blocked unexpectedly" >&2; cat "$out" >&2; exit 1; }; }
expect_denied anon; expect_denied authenticated
"${PSQL[@]}" -c 'ALTER FUNCTION public.prepare_reminder_delivery(uuid,uuid) OWNER TO function_owner' >/dev/null
owner_state() { "${PSQL[@]}" -qAt -c "select r.rolsuper::text||':'||r.rolbypassrls::text from pg_proc p join pg_roles r on r.oid=p.proowner where p.oid='public.prepare_reminder_delivery(uuid,uuid)'::regprocedure"; }
[[ "$(owner_state)" == false:false ]] || { echo "FAIL: non-superuser NOBYPASSRLS owner check failed: $(owner_state)" >&2; exit 1; }
"${PSQL[@]}" -f "$TMP/check_acl.sql" >/dev/null
NBR="$("${PSQL[@]}" -qAt -c "SET ROLE service_role; SELECT public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000001','30000000-0000-0000-0000-000000000001'); RESET ROLE;")"
NBS="$("${PSQL[@]}" -qAt -c "select state from public.reminder_outbox where id='20000000-0000-0000-0000-000000000001'")"
[[ -z "$NBR" && "$NBS" == leased ]] || { echo "FAIL: forced RLS did not block ordinary owner: result='$NBR', state='$NBS'" >&2; exit 1; }
"${PSQL[@]}" -c 'ALTER FUNCTION public.prepare_reminder_delivery(uuid,uuid) OWNER TO bypass_owner' >/dev/null
[[ "$(owner_state)" == false:true ]] || { echo "FAIL: non-superuser BYPASSRLS owner check failed: $(owner_state)" >&2; exit 1; }
"${PSQL[@]}" -f "$TMP/check_acl.sql" >/dev/null
CROSS="$("${PSQL[@]}" -qAt -c "SET ROLE service_role; SELECT public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000001','30000000-0000-0000-0000-000000000001'); RESET ROLE;")"
STATE="$("${PSQL[@]}" -qAt -c "select state from public.reminder_outbox where id='20000000-0000-0000-0000-000000000001'")"
[[ -z "$CROSS" && "$STATE" == suppressed ]] || { echo "FAIL: cross-owner suppression failed: result='$CROSS', state='$STATE'" >&2; exit 1; }
SAME="$("${PSQL[@]}" -qAt -c "SET ROLE service_role; SELECT public.prepare_reminder_delivery('20000000-0000-0000-0000-000000000002','30000000-0000-0000-0000-000000000002'); RESET ROLE;")"
[[ "$SAME" == *'https://fcm.googleapis.com/fcm/send/owner-two'* ]] || { echo "FAIL: same-owner positive control missing endpoint: $SAME" >&2; exit 1; }
[[ "$("${PSQL[@]}" -qAt -c "select state from public.reminder_outbox where id='20000000-0000-0000-0000-000000000002'")" == leased ]] || { echo 'FAIL: positive control state changed unexpectedly' >&2; exit 1; }
echo 'PASS: actual roles have expected EXECUTE ACL; FORCE RLS blocks ordinary non-superuser owner; BYPASSRLS owner permits function; cross-owner job suppressed; same-owner payload returned.'
echo 'CAVEAT: superuser function owners bypass RLS regardless of FORCE; ownership grants implicit function execution to owner. This proves disposable local PostgreSQL behavior only, not hosted staging ownership/configuration.'
