# Steady Tasks release risk map — 17 December 2026

Release status: BLOCKED. Review-only documentation; no production deploy, migration or real push is authorized until the checks below pass.

## Chronological evidence

1. The existing staging tracker records browser callback and sign-out race failures, username and account isolation concerns, notification delivery uncertainty, missing hosted worker and rollback requirements (ST-09 through ST-15). Earlier provider failures and duplicate reports do not establish a single root cause.
2. The staging Render service has no configured environment variables; /api/config returned 503. Its deployed revision a92f1d7 predates local security fixes. Read-only dashboard inspection identified a separate, healthy staging Supabase project. No dedicated staging Redis, push worker, or verified safe signup-email sandbox was identified. Nothing was configured in this check.
3. The local fixed-elapsed-time candidate enforces the approved 14-day maximum reminder age and 30-day ordinary record cleanup. Uncertain or in-flight sends are retained for review. An integrated isolated copy passed 78 Python tests and disposable PostgreSQL checks covering forward migration, role controls, DST boundaries, source-drift rejection and worker database faults. Hosted ownership, RLS, and runtime behavior remain unverified; a superuser-owned function can bypass RLS.
4. A separate local browser investigation reproduced a query-versus-fragment callback error handling defect and implemented a candidate correction, but this change is NOT yet merged into the integrated release copy. A corrected mocked full browser run later failed waiting for a refresh request during the sign-out race. Test timing versus application behavior remains undetermined. The current integrated release candidate has not passed the complete browser suite.

## Risk and release controls

- Account access and privacy: a sign-in, sign-out, account-switch, username or database-permissions defect could block users or expose data. Resolve the failing race; review server-only credentials, database function ownership and grants; prove two-account isolation and login throttling in staging.
- Notifications: provider acceptance can be ambiguous. Blind retries can duplicate pushes; parking ambiguous sends can miss reminders and retain records. Verify controlled opt-in delivery and revocation, cleanup, monitoring and alerting; never promise exactly-once delivery.
- Signup: real verification email, spam, callbacks and redirects are unverified. Use a safe test-only mail setup and disposable accounts before inviting users.
- Upgrade/data loss: migration order, historical schema, worker overlap, backup restoration and rollback may fail. Verify exact production state read-only, take and test a restorable backup, rehearse forward migrations and rollback/forward-fix, and drain old workers before enabling a new worker.
- Availability and costs: staging and production can fail to start, run out of free resources, or sleep. Confirm dependency health, service limits, costs and monitoring; rehearse rollback without assuming that app rollback reverses a database migration.
- Tester communications: release to a small consenting group only after live health, isolation and device checks. Prepare a link and feedback request and confirm recipients/message before sending in bulk. Do not claim the new candidate is live until its exact revision and behavior are verified.

## Ordered gates

1. Merge reviewed local candidate changes and rerun the complete offline, disposable database and browser test suites; record exact revision and evidence.
2. Preflight staging database and role ownership without using production credentials; configure isolated dependencies and deploy reviewed code only after considering exposure of the older staging revision.
3. Test signup, account separation, task CRUD, session expiry/sign-out, reminders and consented physical-device push, including failure and restart scenarios. Validate alerting and operational cleanup.
4. Review production backup, migration and worker-drain plan, rollback and release checklist. Deploy only once security and staging gates pass and remaining risks are understood.
5. Verify live revision and health, then share the actual link and approved tester message; collect and triage feedback. A live test reduces uncertainty but cannot prove there will be no issues.
