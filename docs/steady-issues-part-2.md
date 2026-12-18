# Steady Tasks issue tracker: part 2

## ST-05 — Incomplete database migration evidence

- **Origin/evidence:** Staging catalog queries showed relevant tables, but the Supabase migration ledger relation was absent. A table's existence or an absent ledger does not prove complete or correct migrations. Full preflight execution was not confirmed.
- **Solution:** Manually confirm the staging project, capture catalog schema, policies, grants, function signatures/security and migration history, and compare to the reviewed migration files. Review and run the read-only preflight only on the verified staging target; inspect notices/results and fill coverage gaps. It reports via notices rather than failing the SQL command, its text-based predicate/search-path checks are not semantic proof, and it does not establish the project identity itself.
- **Closure evidence:** Reviewed catalog evidence, discrepancies resolved by a reviewed staging-only plan, migration state documented, and behavioral access tests pass. **Status: OPEN.**
- **18 December 2026 update:** Staging catalog findings show the username-related objects present but no migration ledger; the service role lacks `SELECT` and has an excessive `TRUNCATE` grant. A local-only migration proposal revokes all table privileges and grants only `SELECT`; its disposable PostgreSQL 17 test passed. It has not been applied to hosted staging. Verify exact hosted grants and migration history before any change; ST-05 remains OPEN.

## ST-06 — Task migration can replace existing policies

- **Origin/evidence:** `supabase/migrations/202612120001_tasks.sql` creates the task table if absent but drops all existing policies on `public.tasks` before installing its own; an existing incompatible schema is not automatically reconciled. Blind execution can disrupt another application or existing data access.
- **Solution:** Do not run this migration against production or shared/existing tables. Confirm target and preserve a policy/schema inventory; review an explicit safe migration and rollback plan with any existing data/ownership requirements. Use an isolated staging target and human-reviewed execution only after impact assessment.
- **Closure evidence:** Pre/post inventory and tested preservation or intentional replacement, signed-off rollback and two-account isolation tests. **Status: OPEN HAZARD; migration not run in this review.**

## ST-07 — Push migration retry and rollback

- **Origin/evidence:** `supabase/migrations/202612140002_phone_web_push.sql` is not safely assumed rerunnable: it creates objects without universal `IF NOT EXISTS`, and no down migration was established. A partial application may make a retry fail or leave an unexpected state.
- **Solution:** Inspect the exact current staging object and function state first; review a migration/repair approach and rollback using an isolated disposable staging project. Never blindly rerun or drop production objects.
- **Closure evidence:** Rehearsed first-run, partial-failure handling, schema/grants checks and a reviewed recovery procedure. **Status: OPEN.**
- **17 December 11:10 EAT local migration rehearsal:** `bash tests/test_prepare_reminder_delivery_forward_migration.sh` passed on disposable local PostgreSQL: expected baseline, owner-isolation fix, same-owner positive control, reapplication, unknown-body rejection and clean ordered chain. This is not staging evidence; the hosted migration ledger/state remain unverified, and no hosted SQL ran. **ST-07 remains OPEN.**

## ST-08 — Push tables have no listed policies

- **Origin/evidence:** Partial staging catalog query showed RLS enabled and forced on `reminder_push_subscriptions` and `reminder_outbox`, with no listed policies. That alone is neither proof of exposure nor proof of broken functionality: the intended design revokes direct grants and uses scoped RPCs.
- **Solution:** Independently check actual grants, function owners, execute privileges, security-definer search paths and exact RPC semantics, then test both permitted and forbidden operations for two disposable accounts and the worker role. Do not add broad policies as a quick fix.
- **Closure evidence:** Anonymous/authenticated users cannot access other accounts' data or worker-only operations; intended opt-in, unsubscribe and worker flows work only for authorized principals. **Status: OPEN; no policy changes made.**



---
[Issue tracker index](steady-tasks-issue-tracker.md)
