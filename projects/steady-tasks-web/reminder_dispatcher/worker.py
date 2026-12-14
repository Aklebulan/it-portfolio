"""Fail-closed, push-only Supabase outbox worker.

No email sender exists here. Provider and database I/O stay behind small seams
so unit tests can mock every operation; logs omit endpoints, keys and payloads.
"""
from __future__ import annotations
import json
import logging
import math
import multiprocessing
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

LOG = logging.getLogger("steady_push_dispatcher")
TIMEOUT_SECONDS = 12
PROVIDER_TIMEOUT_SECONDS = 20
LEASE_SECONDS = 5 * 60
PUSH_HARD_DEADLINE_SECONDS = 25
PROCESS_STOP_GRACE_SECONDS = 2
# Covers prepare + finish/fail RPCs, the bounded push child, and its worst-case
# terminate/kill cleanup. Requests' read timeout alone is only an inactivity cap.
MAX_JOB_IO_SECONDS = (3 * TIMEOUT_SECONDS + PUSH_HARD_DEADLINE_SECONDS
                      + 2 * PROCESS_STOP_GRACE_SECONDS)
if MAX_JOB_IO_SECONDS >= LEASE_SECONDS:
    raise RuntimeError("Configured delivery I/O budget must remain below the database lease")
MAX_RESPONSE_BYTES = 64_000
HOST_SUFFIXES = ("fcm.googleapis.com", "push.services.mozilla.com", "web.push.apple.com", "notify.windows.com")

class ConfigurationError(RuntimeError):
    pass
class RpcError(RuntimeError):
    pass
@dataclass
class DeliveryError(Exception):
    error_class: str
    permanent: bool = False
    revoke_destination: bool = False

@dataclass(frozen=True)
class Settings:
    supabase_url: str
    service_role_key: str
    vapid_private_key: str
    vapid_subject: str

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        url = env.get("SUPABASE_URL", "").strip().rstrip("/")
        try:
            parsed = urllib.parse.urlsplit(url); parsed.port
        except ValueError:
            raise ConfigurationError("SUPABASE_URL must be a valid HTTPS project origin") from None
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ConfigurationError("SUPABASE_URL must be a valid HTTPS project origin")
        key = env.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        private = env.get("VAPID_PRIVATE_KEY", "").strip()
        subject = env.get("VAPID_SUBJECT", "").strip()
        if not key or key.startswith("sb_publishable_") or key.startswith("sb_secret_"):
            raise ConfigurationError("SUPABASE_SERVICE_ROLE_KEY must be a server-side service role credential")
        if not private or not re.fullmatch(r"[A-Za-z0-9_-]{40,100}", private):
            raise ConfigurationError("VAPID_PRIVATE_KEY is missing or malformed")
        if not subject.startswith(("mailto:", "https://")) or len(subject) > 200:
            raise ConfigurationError("VAPID_SUBJECT must be a mailto: or HTTPS contact URI")
        return cls(url, key, private, subject)


def valid_endpoint(endpoint: Any) -> bool:
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        return False
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return False
    # Exclude URL userinfo, fragments, explicit ports, IP literals and non-service hosts.
    if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.fragment or port is not None:
        return False
    if not parsed.path.startswith("/") or any(c.isspace() for c in endpoint):
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in HOST_SUFFIXES)


def _guarded_requests_session():
    """Create the pywebpush transport with URL checks and redirects disabled."""
    try:
        import requests
    except ImportError:
        raise ConfigurationError("Install requests to enable guarded push delivery") from None

    class GuardedSession(requests.Session):
        def request(self, method, url, **kwargs):
            # Check every outbound URL at the transport boundary as well as
            # before calling pywebpush. Never follow a provider-controlled 3xx.
            if not valid_endpoint(url):
                raise ValueError("Push transport URL is outside the provider allowlist")
            kwargs["allow_redirects"] = False
            return super().request(method, url, **kwargs)

    session = GuardedSession()
    session.trust_env = False
    return session

class SupabaseRPC:
    ALLOWED = {"enqueue_due_reminders", "claim_reminder_jobs", "prepare_reminder_delivery", "finish_reminder_delivery", "fail_reminder_delivery"}
    def __init__(self, settings: Settings, opener=None):
        self.settings = settings
        self.opener = opener or urllib.request.urlopen
    def call(self, name: str, payload: dict[str, Any]):
        if name not in self.ALLOWED:
            raise ValueError("RPC not allowlisted")
        request = urllib.request.Request(self.settings.supabase_url + "/rest/v1/rpc/" + name,
            data=json.dumps(payload, separators=(",", ":")).encode(), method="POST",
            headers={"apikey": self.settings.service_role_key, "Authorization": "Bearer " + self.settings.service_role_key,
                     "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self.opener(request, timeout=TIMEOUT_SECONDS) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES: raise RpcError("RPC response too large")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raise RpcError(f"Supabase RPC HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise RpcError("Supabase RPC transport failed") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise RpcError("Supabase RPC returned invalid JSON") from None
    def enqueue(self): return self.call("enqueue_due_reminders", {})
    def claim(self, limit):
        rows = self.call("claim_reminder_jobs", {"p_limit": limit})
        if not isinstance(rows, list): raise RpcError("Invalid claim result")
        return rows
    def prepare(self, job_id, token): return self.call("prepare_reminder_delivery", {"p_job_id": job_id, "p_lease_token": token})
    def finish(self, job_id, token): return self.call("finish_reminder_delivery", {"p_job_id": job_id, "p_lease_token": token})
    def fail(self, job_id, token, kind, permanent, revoke):
        return self.call("fail_reminder_delivery", {"p_job_id": job_id, "p_lease_token": token,
            "p_error_class": kind, "p_permanent": permanent, "p_revoke_destination": revoke})


def send_web_push(settings: Settings, subscription: dict[str, Any], sender=None):
    if not isinstance(subscription, dict):
        raise DeliveryError("invalid_push_destination", True, True)
    endpoint, keys = subscription.get("endpoint"), subscription.get("keys")
    if not valid_endpoint(endpoint) or not isinstance(keys, dict):
        raise DeliveryError("invalid_push_destination", True, True)
    p256dh, auth = keys.get("p256dh"), keys.get("auth")
    if not isinstance(p256dh, str) or not re.fullmatch(r"[A-Za-z0-9_-]{40,100}", p256dh) or not isinstance(auth, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", auth):
        raise DeliveryError("invalid_push_destination", True, True)
    try:
        if sender is None:
            from pywebpush import WebPushException, webpush
        else:
            WebPushException, webpush = sender
    except ImportError:
        raise ConfigurationError("Install pywebpush to enable push delivery") from None
    payload = json.dumps({"title": "Steady Tasks reminder", "body": "A task deadline has arrived. Open Steady Tasks to review it."}, separators=(",", ":"))
    session = _guarded_requests_session()
    try:
        response = webpush(subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}, data=payload,
            vapid_private_key=settings.vapid_private_key, vapid_claims={"sub": settings.vapid_subject}, ttl=300,
            timeout=(5, PROVIDER_TIMEOUT_SECONDS - 5), requests_session=session)
        status = getattr(response, "status_code", 201)
        if status in (404, 410): raise DeliveryError("push_endpoint_gone", True, True)
        if not 200 <= status < 300: raise DeliveryError("push_provider_http_error", status < 500 and status != 429)
    except DeliveryError: raise
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410): raise DeliveryError("push_endpoint_gone", True, True) from None
        raise DeliveryError("push_provider_http_error", status is not None and status < 500 and status != 429) from None
    except (TimeoutError, OSError):
        raise DeliveryError("push_provider_transport_error") from None
    finally:
        session.close()


def _push_child(send_conn, settings, subscription, sender):
    """Run provider I/O in an expendable process and return only safe status."""
    try:
        send_web_push(settings, subscription, sender=sender)
        result = ("ok",)
    except DeliveryError as exc:
        error_class = exc.error_class if re.fullmatch(r"[a-z0-9_]{1,64}", exc.error_class or "") else "push_worker_error"
        result = ("delivery", error_class, bool(exc.permanent), bool(exc.revoke_destination))
    except ConfigurationError:
        result = ("configuration",)
    except BaseException:
        # Do not transport exception messages, which may contain endpoint or key data.
        result = ("unexpected",)
    try:
        send_conn.send(result)
    except BaseException:
        pass
    finally:
        send_conn.close()


def _stop_push_process(process):
    """Terminate then kill a stuck child; return whether it still remains alive."""
    if process.is_alive():
        try:
            process.terminate()
        except (OSError, ValueError):
            pass
        process.join(PROCESS_STOP_GRACE_SECONDS)
    if process.is_alive():
        kill = getattr(process, "kill", None)
        if kill is not None:
            try:
                kill()
            except (OSError, ValueError):
                pass
            process.join(PROCESS_STOP_GRACE_SECONDS)
    alive = process.is_alive()
    if not alive:
        process.close()
    return alive


def send_web_push_bounded(settings: Settings, subscription: dict[str, Any], sender=None,
                          deadline_seconds=PUSH_HARD_DEADLINE_SECONDS):
    """Bound provider wall time independently of socket inactivity timeouts.

    The subprocess has no worker threads to leak. The deadline includes process
    startup; termination/kill each get a short, bounded cleanup grace period.
    """
    if (isinstance(deadline_seconds, bool) or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds) or deadline_seconds <= 0
            or deadline_seconds + 2 * PROCESS_STOP_GRACE_SECONDS >= LEASE_SECONDS):
        raise ValueError("push deadline must be positive and leave room below the lease")

    context = multiprocessing.get_context()
    recv_conn, send_conn = context.Pipe(duplex=False)
    process = context.Process(target=_push_child,
                              args=(send_conn, settings, subscription, sender),
                              name="steady-push-send")
    deadline = time.monotonic() + deadline_seconds
    try:
        process.start()
    except Exception:
        recv_conn.close()
        send_conn.close()
        raise DeliveryError("push_worker_process_error") from None
    send_conn.close()

    process.join(max(0.0, deadline - time.monotonic()))
    expired = time.monotonic() >= deadline
    if process.is_alive():
        if _stop_push_process(process):
            recv_conn.close()
            raise DeliveryError("push_worker_termination_failed")
        recv_conn.close()
        raise DeliveryError("push_deadline_exceeded")
    if expired:
        recv_conn.close()
        process.close()
        raise DeliveryError("push_deadline_exceeded")

    exitcode = process.exitcode
    try:
        result = recv_conn.recv() if recv_conn.poll() else None
    except (EOFError, OSError):
        result = None
    finally:
        recv_conn.close()
        process.close()

    if exitcode != 0 or not isinstance(result, tuple) or not result:
        raise DeliveryError("push_worker_process_error")
    if result[0] == "ok":
        return
    if result[0] == "delivery" and len(result) == 4:
        raise DeliveryError(result[1], result[2], result[3])
    if result[0] == "configuration":
        raise ConfigurationError("Push delivery configuration is unavailable")
    raise DeliveryError("push_worker_error")


def run_once(settings: Settings, store: SupabaseRPC, batch_size=1, sender=None):
    if not isinstance(batch_size, int) or not 1 <= batch_size <= 100: raise ValueError("batch_size must be 1..100")
    store.enqueue()
    counts = {"claimed": 0, "sent": 0, "suppressed": 0, "failed": 0}
    # Claim only one job at a time. A multi-row claim starts every lease at
    # once, allowing earlier slow deliveries to consume later jobs' lease time.
    for _ in range(batch_size):
        jobs = store.claim(1)
        if not isinstance(jobs, list): raise RpcError("Invalid claim result")
        if not jobs: break
        if len(jobs) != 1: raise RpcError("Claim RPC exceeded requested lease batch")
        counts["claimed"] += 1
        job = jobs[0]
        jid, token = job.get("id"), job.get("lease_token")
        if not isinstance(jid, str) or not isinstance(token, str) or not token:
            counts["failed"] += 1; LOG.error("push event=invalid_claim"); continue
        try:
            item = store.prepare(jid, token)
            if item is None: counts["suppressed"] += 1; continue
            if not isinstance(item, dict) or set(item) != {"subscription"}:
                raise DeliveryError("invalid_push_destination", True, True)
            send_web_push_bounded(settings, item["subscription"], sender=sender)
            if store.finish(jid, token) is False: raise RpcError("Lease acknowledgement rejected")
            counts["sent"] += 1
        except DeliveryError as exc:
            try: store.fail(jid, token, exc.error_class, exc.permanent, exc.revoke_destination)
            except Exception: LOG.error("push event=ack_failure")
            counts["failed"] += 1
            LOG.warning("push event=delivery_failure class=%s", exc.error_class)
        except ConfigurationError:
            try: store.fail(jid, token, "configuration_error", False, False)
            except Exception: LOG.error("push event=ack_failure")
            counts["failed"] += 1; LOG.error("push event=configuration_error")
        except Exception:
            try: store.fail(jid, token, "dispatcher_error", False, False)
            except Exception: LOG.error("push event=ack_failure")
            counts["failed"] += 1; LOG.error("push event=unexpected_failure")
    LOG.info("push tick claimed=%d sent=%d suppressed=%d failed=%d", counts["claimed"], counts["sent"], counts["suppressed"], counts["failed"])
    return counts


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(message)s")
    try: settings = Settings.from_env()
    except ConfigurationError as exc: LOG.error("push worker startup blocked: %s", exc); return 2
    try: counts = run_once(settings, SupabaseRPC(settings))
    except RpcError: LOG.error("push worker tick failed: supabase_rpc_error"); return 1
    return 0 if not counts["failed"] else 1

if __name__ == "__main__": sys.exit(main())
