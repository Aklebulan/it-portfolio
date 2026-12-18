# Age-limit source-drift preflight evidence (2026-12-17)

**Scope:** isolated worktree only: `steady-push-age14-source-drift-test-20261217`. No hosted database, live worker, credentials, or push provider was contacted. This is test evidence, not release approval.

## Dynamic source-drift rejection test

Extended `tests/test_reminder_delivery_send_fence_integration.sh` (around lines 60–122) with a disposable PostgreSQL scenario:

1. Save the exact predecessor `enqueue_due_reminders()` definition.
2. `CREATE OR REPLACE` it with a changed body while asserting its signature, owner, ACL, and function configuration stay unchanged.
3. Apply migration 004 and require the exact source-fingerprint rejection (`pre-004 reminder RPC source differs from audited migration 003`).
4. Compare before/after snapshots of all five replaced RPC definitions/owners/ACL/config/comments, the outbox comment, and existence of the helper, cleanup RPC, and cleanup index; no changes were left by the rejected transaction.
5. Restore the saved definition, then continue the successful migration and existing database suite.

**Result:** PASS. The test reached the intended source-drift guard; failure was rolled back with no partial migration changes. The existing successful migration, age/cleanup behavior, grants, row-lock races, and predecessor-reapply guard also passed.

## Test runs

- `bash -n tests/test_reminder_delivery_send_fence_integration.sh` — PASS.
- `bash tests/test_reminder_delivery_send_fence_integration.sh` — PASS; actual ordered migrations and disposable local PostgreSQL cases completed.
- `python -m pytest -q` — **78 passed** across the full Python suite.
- The worker/database fault test uses a local fake provider; no provider network call was made.

## Independent review notes

- **No critical security or concurrency defect confirmed in this review.** Migration 004 checks function source/owner/RLS/security-definer/search-path/ACL before replacement (`supabase/migrations/202612170004_reminder_age_limit_and_cleanup.sql:50–108`); enqueue/claim/prepare/begin/fail each enforce or re-check age as appropriate (`:160–180`, `:182–199`, `:201–230`, `:232–280`, `:282–310`). Cleanup is service-role-only and bounded to 500 (`:312–343`), and its `FOR UPDATE SKIP LOCKED` selection avoids waiting on concurrent row locks (`:326–338`).
- Worker wiring runs cleanup before enqueue/claim/provider work and propagates a cleanup RPC error to abort the tick (`reminder_dispatcher/worker.py:292–298`). The provider cannot be called unless begin returns literal `True` (`:339–357`); provider URL validation and redirect blocking are enforced at the transport boundary (`:75–111`).
- **DST/time-basis finding fixed in this isolated candidate:** PostgreSQL calendar-day intervals can vary by an hour across DST. Migration 004 now centralizes age eligibility at an inclusive fixed `336 hours`, uses that same helper in enqueue/claim/prepare/begin/fail (with the task-deadline check also fixed-hour), and calculates cleanup at fixed `720 hours` using the existing strict `< cutoff` rule. Disposable PostgreSQL tests use `America/New_York` spring/fall anchors to check the exact 336-hour boundary and the 720-hour cleanup boundary; they demonstrate the former calendar-day divergence, exercise enqueue/claim/prepare/begin around the live cutoffs, and check cleanup immediately on both sides. The function-source contract tests ensure age-sensitive RPCs still use the shared predicate. No production timezone or hosted database was checked.
- Existing rollout/security gates remain open; do not infer staging or production readiness from these local tests.
