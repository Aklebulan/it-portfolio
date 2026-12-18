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

## 2026-12-17 11:10 EAT — read-only service and local regression recheck

- Reopened the Render dashboard for `steady-task-staging` (`srv-dcg4cfff3r2c73alpa60`) in the Staging environment. It points to `Aklebulan/it-portfolio`, branch `staging/steady-tasks-20261214`, with root directory `projects/steady-tasks-web`; the displayed last successful deployment is still `a92f1d7`. The service settings show build command `python -m compileall -q app.py` and start command `python app.py app.py`.
- Render's Environment page has no environment variables, secret files, or linked environment groups. A live GET of `/api/config` returned HTTP 503. The Supabase dashboard separately confirms the staging project is named `steady-tasks-staging`, project ref `mzhlzendorkjpwmvqvxg`; because Render has no Supabase settings, this does not establish a connection. No key values were copied and no hosted settings were changed.
- The isolated local candidate checkout is at `ff830226ce188158b73ec291114f66959f18101c` with modified and untracked files. It is not the displayed deployed commit. Reconcile and review actual files before any candidate deployment; matching branch names or commit prefixes do not prove equivalent source.
- Re-ran the local Python suite: 56 tests passed. The disposable PostgreSQL role/security script and guarded forward-migration script also passed. Their scope is local database behavior and mocked/unit behavior only; the role test explicitly confirms that a `BYPASSRLS`/superuser function owner can bypass forced RLS. These results do not prove hosted grants, Auth behavior, or two-account isolation.
- The latest recorded read-only database preflight still found no migration ledger and an installed reminder-delivery function matching the original body. That is an unresolved migration-state/security risk, not proof that data was exposed. No SQL was run against staging in this recheck.

**Decision gate:** Do not add Supabase settings to the currently deployed older build or run migrations yet. First reconcile/review the candidate and complete a read-only staging migration/grant preflight; the tasks migration can replace existing policies and the push migration must not be blindly rerun. Then prepare a rollback-safe, staging-only change set and request approval before any hosted configuration, migration, or deployment. Production remains untouched.
## 2026-12-17 11:15 EAT — file-level candidate comparison

- Retrieved the deployed source at full commit `a92f1d7879bbfa8380dab81bf82b68837f9b7b97` and compared the exact Git blob IDs for `app.py`, `static/app-auth.js`, and `reminder_dispatcher/worker.py` with local candidate `ff830226ce188158b73ec291114f66959f18101c`. All three differ: deployed `16ee9c87` / `07192c65` / `6ad63067`; candidate `c99a2525` / `78a9bd2d` / `e07eb700`, respectively. This confirms relevant runtime files are not byte-identical; the candidate includes local authentication and callback changes not present in the deployed source.
- The candidate checkout has modified and untracked files and no Git remote configured. Its branch label is not evidence of a published or reproducible release revision. No code was pushed or deployed during this comparison.

**Decision gate:** ST-02 remains open. Review the full source diff, resolve the worktree into an exact reviewed candidate, then prepare a staging-only change and rollback plan. Do not add configuration to the older deployed build or run SQL until target, migration state and effects are reviewed and approved.
## 2026-12-17 11:18 EAT — Render auto-deploy gate and empty staging config

- Read the dedicated Render service `steady-task-staging` (`srv-dcg4cfff3r2c73alpa60`) settings without editing them. It tracks `Aklebulan/it-portfolio` on `staging/steady-tasks-20261214`, with root directory `projects/steady-tasks-web` and Auto-Deploy set to `On Commit`. Render states that changes outside the root directory do not trigger auto-deploy. This explains why the documentation-only commits did not replace deployed commit `a92f1d7`. A code commit under the service root is an automatic deployment trigger.
- The Render Environment page showed no environment variables, secret files, or linked environment groups. A fresh read-only GET to `/api/config` returned HTTP 503 with `The hosted app is not configured yet.`
- No environment settings, database, application code, or deployment were changed. The new audit note is in `docs/`, outside the Render root, so it did not trigger a service deploy.

**Decision gate:** keep release status **BLOCKED**. Before any code push, prepare the exact reviewed candidate and migration/rollback plan: a push under this root can deploy automatically. Before any hosted setting change or SQL, require explicit approval, confirm the target project in its dashboard, and establish migration state and rollback.

## 2026-12-18 06:32 EAT — username UI, E2E, and permission findings

- **Origin and test evidence:** The active local candidate's username-only UI passed mocked VM tests and a mocked Chromium DOM harness. Full server-backed E2E timed out; its cause is not established. The 56 local pytest passes were recorded before adding the separate permission-migration test, so they do not establish a pass of the current complete test set. The proposed migration's disposable PostgreSQL 17 test passed. These are local results only.
- **Staging database state:** Catalog findings show the username-related database objects present but no migration ledger. The service role has no `SELECT` grant and has an excessive `TRUNCATE` grant. A local-only proposed migration revokes all privileges on `public.account_usernames` from `service_role` and grants only `SELECT`; it has not been applied to hosted staging. Confirm its exact effects against reviewed hosted grants before any SQL.
- **Security and configuration status:** Global spray protection and per-username lockouts remain unresolved. Staging Upstash configuration and server secrets remain unverified. No hosted configuration, SQL, application code, or deployment was changed.
- **Current disposition:** Release remains **BLOCKED**. Keep ST-03/ST-04, ST-05, ST-09, and ST-11 open pending full server-backed and hosted verification. Documentation only; production and hosted services remain untouched.
