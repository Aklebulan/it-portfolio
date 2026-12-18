#!/usr/bin/env python3
"""Offline end-to-end fault test for worker.run_once + real PostgreSQL RPC SQL.

Starts a disposable Unix-socket-only PostgreSQL cluster, applies this checkout's
migrations, and drives their actual functions through a psql-backed adapter.
The provider fake only appends to a local log; it never opens a network socket.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
PG_BIN = pathlib.Path(os.environ.get("PG_BIN", "/usr/lib/postgresql/17/bin"))
USER_ID = "00000000-0000-0000-0000-000000000001"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


class SimulatedProviderError(Exception):
    def __init__(self):
        self.response = type("Response", (), {"status_code": 503})()


def simulated_provider(**_kwargs):
    """Record one simulated remote acceptance/failure, without network I/O."""
    path = os.environ["STEADY_FAKE_PROVIDER_LOG"]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, ("attempt\n").encode())
    finally:
        os.close(fd)
    endpoint = _kwargs.get("subscription_info", {}).get("endpoint", "")
    # Key the failure to fixture data, not mutable environment: multiprocessing
    # may use a forkserver whose environment snapshot predates later test cases.
    if "/provider-failure/" in endpoint:
        raise SimulatedProviderError()
    return type("Response", (), {"status_code": 201})()


class PsqlStore:
    """Worker-shaped adapter; every DB operation invokes a real SQL function."""
    def __init__(self, psql, fault=None):
        self.psql = psql
        self.fault = fault or {}

    def sql(self, statement):
        result = subprocess.run(
            self.psql + ["-c", statement], check=True, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        return result.stdout.strip()

    def enqueue(self):
        return int(self.sql("select public.enqueue_due_reminders();"))

    def cleanup(self, limit=500):
        return int(self.sql("select public.cleanup_expired_reminder_deliveries(" + str(int(limit)) + ");"))

    def claim(self, limit):
        raw = self.sql(
            "select coalesce(json_agg(json_build_object('id',id,'lease_token',lease_token)),"
            "'[]'::json)::text from public.claim_reminder_jobs(" + str(int(limit)) + ");"
        )
        return json.loads(raw)

    def prepare(self, job_id, token):
        raw = self.sql(
            "select public.prepare_reminder_delivery('" + job_id + "'::uuid,'" + token + "'::uuid)::text;"
        )
        return json.loads(raw)

    def begin(self, job_id, token):
        raw = self.sql(
            "select public.begin_reminder_delivery('" + job_id + "'::uuid,'" + token + "'::uuid);"
        )
        answer = raw == "t"
        if self.fault.get("begin") == "commit_then_lost_ack":
            self.fault["begin"] = None
            raise OSError("simulated lost begin RPC response after commit")
        return answer

    def finish(self, job_id, token):
        mode = self.fault.get("finish")
        if mode == "fail_before_commit":
            self.fault["finish"] = None
            raise OSError("simulated finish RPC failure before SQL execution")
        if mode == "worker_crash_after_provider":
            self.fault["finish"] = None
            # BaseException escapes run_once, leaving the committed sending row
            # as if the worker process died before issuing the finish RPC.
            raise SystemExit("simulated worker crash before finish RPC")
        raw = self.sql(
            "select public.finish_reminder_delivery('" + job_id + "'::uuid,'" + token + "'::uuid);"
        )
        answer = raw == "t"
        if mode == "commit_then_lost_ack":
            self.fault["finish"] = None
            raise OSError("simulated lost finish RPC response after commit")
        return answer

    def fail(self, job_id, token, kind, permanent, revoke):
        return self.sql(
            "select public.fail_reminder_delivery('" + job_id + "'::uuid,'" + token
            + "'::uuid,'" + kind + "'," + str(bool(permanent)).lower() + ","
            + str(bool(revoke)).lower() + ");"
        )


def psql_base(pg_bin, socket_dir, port):
    return [str(pg_bin / "psql"), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1",
            "-h", str(socket_dir), "-p", str(port), "-U", os.environ.get("USER", "daytona"), "-d", "postgres"]


def run_cluster_tests():
    for binary in ("initdb", "pg_ctl", "psql"):
        if not (PG_BIN / binary).is_file():
            raise RuntimeError(f"missing PostgreSQL binary: {PG_BIN / binary} (set PG_BIN to override)")

    temp = pathlib.Path(tempfile.mkdtemp(prefix="steady-run-once-pg-", dir="/tmp"))
    data_dir = temp / "data"
    socket_dir = temp / "socket"
    socket_dir.mkdir()
    log_file = temp / "postgres.log"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    started = False
    try:
        subprocess.run([
            str(PG_BIN / "initdb"), "-D", str(data_dir), "--no-locale", "--encoding=UTF8",
            "--auth-local=trust", "--auth-host=reject",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        subprocess.run([
            str(PG_BIN / "pg_ctl"), "-D", str(data_dir), "-l", str(log_file),
            "-o", f"-k {socket_dir} -p {port} -c listen_addresses=''", "-w", "start",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        started = True
        psql = psql_base(PG_BIN, socket_dir, port)
        subprocess.run(psql + ["-c", """
            create role anon nologin;
            create role authenticated nologin;
            create role service_role nologin;
            create schema auth;
            create table auth.users(id uuid primary key,email_confirmed_at timestamptz);
            create function auth.uid() returns uuid language sql stable as
              $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
        """], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

        # Apply real repository migration SQL, not a hand-built imitation.
        for migration in sorted((ROOT / "supabase" / "migrations").glob("*.sql")):
            subprocess.run(psql + ["-f", str(migration)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

        subprocess.run(psql + ["-c", f"insert into auth.users(id,email_confirmed_at) values ('{USER_ID}',now());"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

        # Imports only after the local DB is ready; no Supabase URL/client exists.
        sys.path.insert(0, str(ROOT))
        from reminder_dispatcher import worker

        settings = worker.Settings("https://offline.invalid", "dummy-service-role", "A" * 50, "mailto:test@example.invalid")
        provider_log = temp / "simulated-provider.log"
        os.environ["STEADY_FAKE_PROVIDER_LOG"] = str(provider_log)
        sender = (SimulatedProviderError, simulated_provider)

        def make_job(label):
            task_id = str(uuid.uuid4())
            user_id = str(uuid.uuid4())
            endpoint_path = label.replace("'", "")
            sql = f"""
              insert into auth.users(id,email_confirmed_at) values ('{user_id}',now());
              insert into public.tasks(id,user_id,title,deadline)
                values ('{task_id}','{user_id}','offline {endpoint_path}',now()-interval '2 minutes');
              insert into public.reminder_push_subscriptions(user_id,endpoint,p256dh,auth_secret)
                values ('{user_id}','https://fcm.googleapis.com/fcm/send/{endpoint_path}/{task_id}',repeat('A',50),repeat('B',20));
            """
            subprocess.run(psql + ["-c", sql], check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, text=True)
            return task_id

        def job_state(task_id):
            raw = PsqlStore(psql).sql(
                f"select state from public.reminder_outbox where task_id='{task_id}'::uuid;"
            )
            require(raw in {"pending", "leased", "sending", "uncertain", "sent", "retry", "dead", "suppressed"},
                    f"unexpected/missing outbox state for {task_id}: {raw!r}")
            return raw

        def send_count():
            return len(provider_log.read_text().splitlines()) if provider_log.exists() else 0

        def clear_provider_log():
            provider_log.write_text("")

        def tick(store):
            return worker.run_once(settings, store, sender=sender)

        checks = []

        # Normal path: actual enqueue/claim/prepare/begin/provider/finish.
        clear_provider_log()
        success_task = make_job("success")
        success_store = PsqlStore(psql)
        counts = tick(success_store)
        require(counts == {"claimed": 1, "sent": 1, "suppressed": 0, "failed": 0}, f"success counts: {counts}")
        require(job_state(success_task) == "sent", "successful send did not persist sent")
        require(send_count() == 1, "successful case did not call fake provider exactly once")
        tick(success_store)
        require(send_count() == 1, "successful job was sent again on retry tick")
        checks.append("successful send + no duplicate retry")

        # Provider accepted; finish fails before SQL execution. fail() must park
        # the sending row uncertain, and later tick must not send again.
        clear_provider_log()
        finish_task = make_job("finish-failure")
        finish_store = PsqlStore(psql, {"finish": "fail_before_commit"})
        counts = tick(finish_store)
        require(counts["failed"] == 1 and send_count() == 1, f"finish-failure result: {counts}, sends={send_count()}")
        require(job_state(finish_task) == "uncertain", "failed finish acknowledgment did not become uncertain")
        tick(finish_store)
        require(send_count() == 1 and job_state(finish_task) == "uncertain", "failed-finish retry duplicated provider send")
        checks.append("provider accepted + failed finish RPC + uncertain/no retry")

        # The SQL finish commits, but its response is lost. The real SQL state
        # is sent; worker's subsequent fail is correctly stale, not a retry.
        clear_provider_log()
        lost_ack_task = make_job("finish-lost-ack")
        lost_ack_store = PsqlStore(psql, {"finish": "commit_then_lost_ack"})
        counts = tick(lost_ack_store)
        require(counts["failed"] == 1 and job_state(lost_ack_task) == "sent", f"lost finish ack state/counts: {counts}/{job_state(lost_ack_task)}")
        tick(lost_ack_store)
        require(send_count() == 1, "lost finish acknowledgment caused duplicate send")
        checks.append("finish commit + lost acknowledgment/no duplicate")

        # Provider-side failure remains ambiguous after begin; DB's actual fail
        # function must mark uncertain even if caller reports permanent/revoke.
        clear_provider_log()
        os.environ["STEADY_FAKE_PROVIDER_FAIL"] = "1"
        failed_provider_task = make_job("provider-failure")
        provider_store = PsqlStore(psql)
        counts = tick(provider_store)
        require(counts["failed"] == 1 and send_count() == 1, f"provider failure result: {counts}/{send_count()}")
        require(job_state(failed_provider_task) == "uncertain", "post-begin provider failure was not uncertain")
        os.environ.pop("STEADY_FAKE_PROVIDER_FAIL", None)
        tick(provider_store)
        require(send_count() == 1, "failed provider was called again on retry tick")
        checks.append("provider failure + retry tick/no duplicate")

        # Simulate abrupt worker death after accepted provider result: bypass
        # finish RPC entirely, then let claim() expire sending -> uncertain.
        clear_provider_log()
        crash_task = make_job("crash-after-send")
        crash_store = PsqlStore(psql, {"finish": "worker_crash_after_provider"})
        try:
            tick(crash_store)
            raise AssertionError("simulated crash did not escape run_once")
        except SystemExit as exc:
            require("simulated worker crash" in str(exc), f"unexpected SystemExit: {exc}")
        require(job_state(crash_task) == "sending" and send_count() == 1, "crash fixture did not leave accepted send in sending")
        PsqlStore(psql).sql(
            f"update public.reminder_outbox set lease_expires_at=now()-interval '1 second' where task_id='{crash_task}'::uuid;"
        )
        retry_counts = tick(PsqlStore(psql))
        require(retry_counts["claimed"] == 0 and job_state(crash_task) == "uncertain", f"crash retry did not park sending row: {retry_counts}")
        require(send_count() == 1, "crashed accepted send was called again")
        checks.append("worker crash after acceptance + retry tick/no duplicate")

        # begin committed but response was lost: fail() parks uncertain, and
        # provider must not be touched because begin acknowledgment was unknown.
        clear_provider_log()
        begin_task = make_job("begin-lost-ack")
        begin_store = PsqlStore(psql, {"begin": "commit_then_lost_ack"})
        counts = tick(begin_store)
        require(counts["failed"] == 1 and send_count() == 0, f"begin response failure reached provider: {counts}/{send_count()}")
        require(job_state(begin_task) == "uncertain", "committed begin with lost response was not parked uncertain")
        tick(begin_store)
        require(send_count() == 0, "begin response failure caused provider call on retry")
        checks.append("begin committed + response lost/provider never called")

        # Expired sending lease: real claim SQL converts to uncertain; no job
        # reaches prepare/begin/provider on this or future tick.
        clear_provider_log()
        expired_task = make_job("expired-sending")
        expired_store = PsqlStore(psql)
        expired_store.enqueue()
        claimed = expired_store.claim(1)
        require(len(claimed) == 1, "expired-sending fixture did not claim exactly one job")
        job_id, token = claimed[0]["id"], claimed[0]["lease_token"]
        require(expired_store.prepare(job_id, token) is not None, "expired-sending fixture prepare failed")
        require(expired_store.begin(job_id, token) is True, "expired-sending fixture begin failed")
        expired_store.sql(
            f"update public.reminder_outbox set lease_expires_at=now()-interval '1 second' where id='{job_id}'::uuid;"
        )
        retry_counts = tick(expired_store)
        require(retry_counts["claimed"] == 0 and job_state(expired_task) == "uncertain", f"expired sending lease not parked: {retry_counts}")
        require(send_count() == 0, "expired sending lease reached provider")
        checks.append("expired sending lease -> uncertain/no provider retry")

        print("PASS: offline run_once + psql-backed real SQL integration")
        for check in checks:
            print("PASS:", check)
        print("Provider log entries across isolated scenarios were asserted; database cluster is disposable and removed.")
    finally:
        if started:
            subprocess.run([str(PG_BIN / "pg_ctl"), "-D", str(data_dir), "-m", "immediate", "-w", "stop"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    run_cluster_tests()
