# Closed-app phone web push (isolated, not deployed)

This branch is a work copy. It adds only browser web-push deadline reminders; it contains no reminder email worker or email channel. Existing Supabase Auth confirmation messages remain account-verification mail, not task reminders.

## What is implemented

- User-gesture-only `Notification.requestPermission()`, service-worker registration, VAPID subscription and authenticated subscription RPCs.
- PWA manifest and root-scope service worker with generic notification text; no task title, deadline, or other task data is sent to push providers.
- Push-only outbox migration, per-device active/revoked subscription rows, RLS/forced RLS, no direct table grants, `auth.uid()` ownership checks, endpoint/key allowlists, idempotent queue, `SKIP LOCKED` claims, leases, cancellation recheck, retry/dead-letter policy, cleanup. A forward migration also suppresses any task/subscription owner mismatch at the final pre-send boundary.
- Standalone push dispatcher. It validates push-service hostname suffixes and rejects ports, userinfo, IP/local hosts, wrong schemes, fragments, malformed keys. Logs omit endpoint, keys, payload and provider exception details. Provider sends run in a separate process with a 25-second hard wall-clock deadline; the existing pywebpush connect/read timeout, guarded requests session, redirect rejection and serial job claims remain in place.

## Remaining setup before any live check

1. Apply `supabase/migrations/202612120001_tasks.sql`, `202612140002_phone_web_push.sql`, then `202612170001_prepare_reminder_delivery_owner_guard.sql` in order to the intended **test** Supabase project. Review the SQL there first; the forward migration refuses unexpected function/schema versions. This work copy has not run against a database and grants/RLS have not been live-verified.
2. Create a fresh VAPID key pair. Put only `VAPID_PUBLIC_KEY` in the web app environment; configure the separate worker environment with `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT` (prefer an HTTPS contact URL). Keep private/service keys out of browser config and source control.
3. Install `requirements-reminder-push.txt` in the worker environment. Schedule `python -m reminder_dispatcher.worker` with a platform cron about once per minute; provide the environment above. No scheduler is configured in this work copy, no worker has run against a real service, and no sends were made.
4. Configure HTTPS and the exact Supabase Auth redirect URL. Test with two throwaway accounts, opt-in/out on multiple devices, due/completed/edited/deleted tasks, rejected destinations, and provider 404/410.

## Device requirements and limitations

- The site must be served over HTTPS (localhost is allowed for development). Permission is requested only on the explicit Enable button.
- On iPhone/iPad, web push requires iOS/iPadOS 16.4+ and the site added to the Home Screen; then open that installed web app and opt in. Browser/OS notification settings can still block delivery. Android/Desktop support depends on browser.
- Provider I/O is bounded to 25 seconds; after timeout the parent terminates the child, waits at most two seconds, then uses `Process.kill()` and waits at most two more seconds. This leaves substantial room inside the 5-minute job lease for acknowledgement/retry work. It relies on the host Python multiprocessing implementation and OS being able to start and terminate child processes; process creation is synchronous, and no application can guarantee a deadline if the OS itself is stalled or leaves a process uninterruptible. The worker module's `__main__` guard supports the usual `python -m reminder_dispatcher.worker` invocation with both fork- and spawn-based multiprocessing.
- Delivery remains at-least-once, not exactly-once: if the provider accepted a push but the child timed out, crashed, or the later database acknowledgement failed, the job can be retried and a duplicate may arrive after lease expiry. The lease token prevents stale acknowledgements, but cannot atomically commit a third-party send and the database row; the deadline does not eliminate that rare duplicate case.
- Revocation stops future queueing/dispatch once its RPC reaches Supabase; an already claimed/in-flight push may still arrive. A database/network failure during opt-out is surfaced and the browser subscription is retained so the user can retry.
- The account uses browser local-storage auth tokens as before; XSS risk is not eliminated. Rate limits/abuse controls and real provider/database behavior remain unverified.
- No deployment, live credentials, scheduler execution, or real notification delivery was performed.
