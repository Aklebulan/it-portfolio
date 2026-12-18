# Local reminder age limit and cleanup candidate — 2026-12-17

Trent confirmed the 30-day cleanup period for ordinary records, measured from the scheduled reminder time. This is policy approval, not deployment authorization. Sending and uncertain records remain until resolved or their parent is deleted.

**Status: local-only, tested candidate; not approved for hosted/staging or production release.** Migration `202612170004_reminder_age_limit_and_cleanup.sql` was added only to this copied worktree. No hosted database, push provider, secret, or live worker was touched. Do not deploy or apply this migration based on this document. Keep the existing old-worker-drain release gate; there is no release-readiness evidence here.

## Policy represented in the candidate

- A due reminder is age-eligible when `scheduled_deadline >= database wall-clock check time - 336 hours` (14×24 elapsed hours), regardless of session timezone or DST. The boundary is inclusive; a deadline strictly older than 336 hours is stale. Enqueue, worker claim, payload preparation, and the atomic `begin_reminder_delivery` send fence each check independently. The worker must continue to send only after an explicit `true` from the send-fence RPC.
- `clock_timestamp()` is used for the age/lease checks instead of transaction-start `now()`. The prepare/send checks read wall time after obtaining the outbox row lock so a wait on a concurrent row writer cannot authorize a stale send. No long-lived transaction should be used for these RPCs.
- Approved cleanup period: after strictly more than 720 elapsed hours (30×24 hours) from `scheduled_deadline`, delete terminal `sent` / `suppressed` / `dead` rows. An old `pending`, `retry`, or `leased` row is first moved to compact terminal `suppressed` then deleted in the same cleanup call. These states cannot be claimed after the 336-hour cutoff, and prepare/send independently suppress stale leases. Cleanup uses bounded batches and `SKIP LOCKED`; a concurrent locked row is left for the next pass.
- Cleanup does not reset any row to `pending`/`retry` and enqueue independently rejects deadlines older than 336 elapsed hours. Deleting the dedupe tuple therefore cannot make an expired deadline eligible again. Changing a task deadline creates a distinct key under the existing policy.
- `sending` and `uncertain` are intentionally retained without a finite age limit. `sending` may represent a long-running external provider request; `uncertain` may have been accepted remotely and may still receive a late acknowledgement. A matching late acknowledgement remains able to settle `uncertain` as `sent`; only after that transition is the old terminal record eligible for cleanup. No automated retry or requeue was introduced. An operator resolution policy is still needed if indefinite retention of unresolved rows is unacceptable.
- Parent/account deletion remains governed by the existing task/subscription cascades. That policy can erase even a sending/uncertain row and its late-ACK fence; it is an acknowledged pre-existing erase-on-parent-delete behavior, not overridden here.

## Migration and verification

Forward migration: `supabase/migrations/202612170004_reminder_age_limit_and_cleanup.sql`. Cleanup is exposed as a service-role-only RPC `cleanup_expired_reminder_deliveries(integer)`. The local candidate worker invokes one bounded cleanup batch before each run; a cleanup failure aborts that run before enqueueing or sending. This requires the candidate migration and worker to be released together after older workers are drained. The 720-hour period is approved; production cadence and monitoring remain unverified.

Disposable local integration coverage is in `tests/reminder_age_limit_integration.sql`, run via `tests/test_reminder_delivery_send_fence_integration.sh`. It covers exact 336-hour inclusive boundaries across spring/fall DST in America/New_York; live enqueue, claim, prepare and begin checks; unsent state resolution; fixed 720-hour cleanup cutoff (strictly older row removed, newer row retained) and a 29-day row; indefinite sending/uncertain retention; sending timeout to uncertain; late acknowledgement; no re-enqueue after cleanup; account cascades; service-only grants; and a concurrent row-lock/cleanup race. Cleanup selection uses the same elapsed-hour basis across timezones. The fixture cluster is local and throwaway only.

## Open gates / limitations

1. Keep the old-worker-drain gate before any hosted rollout: older workers must not send using the old, weaker preparation flow. Verify deploy topology and drain behavior separately.
2. Candidate preflight and local tests are not hosted schema/RLS/grant/owner verification. Validate exact hosted function definitions, owners, ACLs, RLS, and migration ledger before considering deployment.
3. Assess long-running provider calls and indefinitely retained `sending`/`uncertain` rows; finite cleanup is unsafe without an explicit resolution/fencing policy for late acknowledgements.
4. The candidate worker calls cleanup once per run, with a maximum batch of 500; cadence, backlog monitoring, and alerting are not production-approved.
5. Migration 003 received an independent read-only review, but hosted cascade/compaction behavior and release safety remain unverified.
6. The migration checks predecessor function source fingerprints; the rejection path for deliberately altered predecessor source now has dynamic disposable-PostgreSQL coverage in `tests/test_reminder_delivery_send_fence_integration.sh`. Reapplying migration 002 after 004 also fails closed in the local harness.
7. A successful begin-send fence is the authorization point; a task change or revocation after it may race an already-authorized provider request. No exactly-once guarantee is made.
