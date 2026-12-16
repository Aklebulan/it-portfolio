# Steady Tasks: staging validation and release log

**Status: BLOCKED. Not approved for production.** This document records the state observed on 17 December 2026 (Africa/Kampala) and prior staging checks. The isolated upgrade has not been deployed to production. Do not use real users or production data for staging.

## Staging configuration checked

- Render has a separate Python Free staging web service, using this repository's `staging/steady-tasks-20261214` branch and `projects/steady-tasks-web` as its root directory. Its live deployed source at the time of inspection was commit `a92f1d7`; the separate local upgrade candidate was at `ff83022` plus uncommitted edits. Different repository histories mean that commit IDs alone do not establish an exact code difference. Reconcile and review the actual files before a release.
- The homepage returned HTTP 200, but `/api/config` returned HTTP 503 with `The hosted app is not configured yet.` The environment settings page listed no service environment variables, no secret files, and no linked environment groups. This is consistent with the missing configuration: the inspected deployed app requires `SUPABASE_URL` and either `SUPABASE_PUBLISHABLE_KEY` or `SUPABASE_ANON_KEY`. The configured URL must be HTTPS and the key must be public, not a service-role/secret key. This explains why the app cannot initialize, but setting them will not prove the rest of the service works.
- The settings show build command `python -m compileall -q app.py` and start command `python app.py app.py`. The deployed Python entry point ignores command-line arguments, so the extra argument is untidy but is not established as the cause of the observed 503; the server is responding. Review the command when staging changes are authorized.
- Render auto-deploy is On Commit. Its root-directory settings indicate changes outside `projects/steady-tasks-web` do not trigger auto-deploy. This log is deliberately outside that root. Verify the deployment events after committing it; do not assume a documentation commit is an application release.
- No hosted configuration was changed during this inspection. The staging service's connection to its separate staging Supabase project is unverified.

## Database checks and limits

- Read-only catalog checks in the dedicated staging project reported RLS enabled and forced on `tasks`, `account_usernames`, `reminder_push_subscriptions`, and `reminder_outbox`.
- The inspected policies for tasks and account usernames scoped authenticated access using `auth.uid() = user_id`. The inspected push tables had no listed policies. This is not automatically a defect: the intended design uses revoked direct grants and narrowly scoped functions, which still require independent verification.
- The query did not find `supabase_migrations.schema_migrations`. A missing migration ledger does not prove whether or how migrations were applied.
- These were partial catalog checks, not the full staging preflight. Table and function grants, security-definer settings, migration correctness and two-account runtime isolation remain unverified. No application data was read or changed by those catalog queries.
- Migration safety matters: the task migration can replace existing `public.tasks` policies, and the push migration is not safely assumed rerunnable. Review the target and all effects before any SQL changes; do not apply migrations just because tables exist or a ledger is missing.

## Test evidence and outstanding work

- A recent local unit suite passed and a username browser test passed with mocks. A prior notification test failed intermittently, and earlier browser runs timed out. Investigate and rerun; local or mocked outcomes do not demonstrate hosted behavior.
- The web blueprint only describes a web service. An independently scoped Redis, staging SMTP or mail sandbox, push worker and scheduling/provider integration have not been verified. Do not enable a worker or send real notifications during the no-send pass.
- Hosted login, signup verification, account/task isolation, username claim and rate limiting, notification ownership/revocation, push delivery, and migration completeness are not signed off.

## Safe next steps

1. Confirm staging service and database identities and agree on the exact effects before changing hosted configuration. Set only staging project URL and its public publishable/anon key for the web app; verify no secret or service-role key is exposed through `/api/config`. Private credentials, if later required by server-only functionality, belong only in secured staging settings, not source control or browser config.
2. Check `/api/config` is healthy and refers to the staging project without publishing key values; verify Auth redirects and use only disposable test accounts. Do not use production credentials or test against actual users.
3. Reconcile the deployed staging source with the local candidate and review changes; never infer equivalence from commit IDs across separate histories. Do not deploy candidate changes without the security and release gates.
4. Review and run a read-only catalog preflight against the verified staging project; inspect grants, policies, functions, schema and migration history. A clean preflight is not an account-isolation test.
5. Perform bounded two-account hosted tests, investigate the local test flake, then separately plan Redis, SMTP and push-worker tests, ensuring they are isolated, cost-aware and explicitly scoped.
6. Document evidence, failures, rollback plans and release decisions; keep production unchanged until security, migration, hosted integration and release checks have passed.

This file intentionally contains no credentials, tokens, deploy hooks, personal data, or private service endpoints.
