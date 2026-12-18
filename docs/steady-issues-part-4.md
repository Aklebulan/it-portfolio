# Steady Tasks issue tracker: part 4

## ST-13 — Phone push worker and provider not hosted-verified

- **Origin/evidence:** In-app reminders work while the page is open; closed-app push uses separate opt-in/service-worker/database/worker components. `render.yaml` describes a web service only, not a worker schedule or Redis. Local tests use mocked delivery; hosted provider/device delivery has not passed. Push can be at-least-once and may duplicate.
- **Solution:** Complete ST-07/08 first. Plan independently scoped staging worker, bounded scheduler and least-privilege private credentials, with cost awareness; keep worker off during no-send checks. Verify opt-in/opt-out, cross-account isolation, redacted logs and generic payloads, then obtain consent for a controlled test device/provider send. iOS/iPadOS web push requires compatible versions and a Home Screen web app.
- **Closure evidence:** Scheduled and revoked flows tested on an approved device; no task details in provider payload, no unauthorized subscriptions or unexpected sends; retries/duplicates and operational limits documented. **Status: OPEN.**

## ST-14 — World/news panel rights and integration

- **Origin/evidence:** The isolated candidate removed the news proxy because reuse rights were uncertain; currency-rate attribution remains. Browser tests use mocks and integrated panel behavior is not yet verified.
- **Solution:** Confirm rights before restoring any news source; review source and attribution, then browser-test the panel in the candidate and staging without assuming mock results prove a real provider integration.
- **Closure evidence:** Rights/attribution decision documented, no unauthorized feed, local and hosted tests recorded. **Status: OPEN.**

## ST-15 — End-to-end release and rollback not complete

- **Origin/evidence:** Local unit tests passed in a recent run, but browser regressions remain. Hosted auth, RLS, signup, workers, providers and notifications are not signed off. A running homepage or passing mocked tests is not a release gate.
- **Solution:** Maintain an explicit release candidate, reproducible test outputs, production impact assessment, safe backup and migration/rollback plan, alerting and a staged rollout. Do not touch production or real-user data until the relevant security, migration, hosted integration and release checks pass and the deployment target/effects are verified. Existing authorization is conditional on readiness, not a waiver of checks.
- **Closure evidence:** Each relevant issue above closed or residual risk explicitly accepted, hosted two-account tests and regression checks pass, exact release SHA/config and rollback are reviewed, and post-deployment health and user isolation are independently verified. **Status: BLOCKED.**

## Ordered work and evidence log

1. **Local first:** ST-09 and ST-10; independently diagnose and fix failures, rerun unit/browser suites. In parallel review ST-03/04 and source diff ST-02. Preserve logs without secrets.
2. **Staging identity and preflight:** ST-05 through ST-08. Catalog-only first; manual target verification; never blindly retry migrations. Document any proposed schema changes before execution.
3. **Staging configuration:** ST-01, using only verified staging URL/public key and recording the target and deployment effects. Keep sends and worker disabled for the first pass.
4. **Staging candidate and behavior:** ST-02, ST-11 and ST-12. Deploy only reviewed staging source; use disposable accounts, verify account isolation, redirects and bounded email tests.
5. **Notifications and panel:** ST-13 and ST-14. Separate controlled opt-in push checks from in-app reminders; verify rights for any external content.
6. **Go-live decision:** ST-15. Assess all gates, remaining risk, rollback and exact target before considering production.

### 17 December 2026 observations

- Render staging environment page showed no variables, secret files or linked groups; config endpoint returned 503. No hosted configuration or database schema changed during this check.
- Read-only partial database catalogs showed owner-scoped task/username policies and forced RLS on those and push tables; no push policies were listed; the migration ledger relation was absent. Full preflight and runtime isolation are not confirmed.
- A local full unit run reported 55 passing; local mocked username browser tests passed. A separately rerun local general browser test failed on the confirmation callback timeout. The prior sign-out click timeout also remains a lead, not a diagnosis.
- The deployed staging app does not contain the full local username mitigation. No production deployment was made.

### 18 December 2026: read-only staging database and migration audit

- **Origin/evidence:** Signed-in Supabase dashboard opened project `steady-tasks-staging` (ref `mzhlzendorkjpwmvqvxg`); its branch badge reads `main PRODUCTION`, so re-verify the staging-only target mapping before any database operation. The public-schema visualizer showed `tasks`, `account_usernames`, `reminder_push_subscriptions`, and `reminder_outbox`; no table rows or secret values were opened. The Migration page displayed the “Run your first migration” prompt and no history entries. This is evidence of no history shown in that UI, not proof that migrations were never applied.
- **Policy evidence:** The Policies page listed four owner-scoped task policies and one `SELECT` username policy. It listed no policies for either reminder table; those table cards say Data API access is disabled/unavailable and show RLS enabled. This does not establish effective SQL grants, function ownership/`SECURITY DEFINER` settings, or worker access safety.
- **Candidate comparison:** Against staging branch `staging/steady-tasks-20261214`, isolated candidate commit `11425c9603ff60a13ca57de865971f86dd4eaf7e` adds four migrations: owner guard, send fence, retention compaction, and age limit/cleanup. They replace RPC functions and change outbox constraints, foreign keys, indexes, and a trigger. `202612180001_account_usernames_service_role_select.sql` is already present in the staging source branch, but source presence is not evidence it ran. Earlier catalog evidence recorded missing migration-ledger relation and `service_role` lacking `SELECT` while holding `TRUNCATE` on `account_usernames`; those grants were not rechecked in this pass.
- **Status: BLOCKED.** No SQL was executed, no migrations/configuration were changed, and no production database was queried. Do not run `db push` or retry migrations: the dashboard history is empty while the tables already exist, and the baseline task migration can replace task policies. First independently verify the project ref against the known staging deployment, then take a reviewed catalog-only snapshot of the migration ledger, table/RLS flags, policies, grants, and RPC owners/definer/execute privileges. Reconcile live schema and grant state with the full ordered migration set; rehearse on a disposable clone and approve an explicit backup, worker-off window, migration/rollback plan, and two-account/worker tests before any staging write. Production remains untouched.

Related: [Staging configuration and validation log](steady-tasks-staging-validation-2026-12-17.md).


---
[Issue tracker index](steady-tasks-issue-tracker.md)

### 18 Dec 2026, 10:45 Africa/Kampala: phone-push offline verification

- **Origin/evidence:** Rechecked the published candidate at base commit `569836d2c16463494f50cb5b7a2a9c561950a70d`. The full Python unit suite passed **98/98**. Four disposable local PostgreSQL rehearsals passed: ordered eight-migration replay, function-owner/security-role checks, send-fence/retention/age scenarios, and forward-migration/reapplication/owner-isolation checks. The forward-migration harness initially could not fetch pinned commit `912c2d1b37fecc63eb39052fdf3600b02cd7624d` (not available in the repository). GitHub's current staging source branch returned the same baseline file blob `885b55c71f9a1e5a535771e4373970a093c352d2` as the candidate. The harness was repaired to pin that content and to create/use the allowlisted `postgres` role in its isolated database; the complete forward test then passed. Shell syntax and `git diff --check` passed.
- **Scope/status:** These are offline, mocked or disposable-database results only. They do not verify the hosted staging schema, secrets, worker schedule, provider response or real-device delivery. No push was sent and no hosted setting, database, deployment or production service was changed. **ST-13 remains OPEN; release remains BLOCKED.**
- **Closure still needs:** Confirm staging project/database isolation and migration state before any write; verify private VAPID/provider configuration and a separately scoped, disabled-by-default staging worker; validate opt-in/out, account isolation, revocation and redacted logs; then obtain explicit approval for one controlled send to an approved test device. Do not infer delivery from these local tests.


### 18 Dec 2026, 10:52 Africa/Kampala: worker source and hosting preflight

- **Source review:** The isolated worker enforces an HTTPS Supabase origin, allowlisted RPCs with redirects rejected, push-provider hostname validation, generic payloads and redacted logs. It requires confirmed `begin` before provider I/O and confirmed `finish` before counting success. This is source-level evidence, not hosted/device verification. Its URL check does not pin the worker to an expected Supabase project reference, so a mis-set production URL could pass validation. See the [published push-worker preflight](steady-tasks-push-worker-preflight-2026-12-18.md).
- **Local correction:** The lease-budget guard counted three 12-second RPCs although a delivery includes claim, prepare, begin and finish/fail. It now counts all four bounded RPCs and has a regression assertion. The 30 focused worker tests and 98-test Python suite passed; the disposable ordered-migration rehearsal also passed. All are local-only evidence.
- **Hosting evidence:** `render.yaml` defines only the web service; no worker, schedule or worker command is configured. The web build does not install the separate push requirement file, and worker-only `VAPID_PRIVATE_KEY`/`VAPID_SUBJECT` are not declared there. The setup guide confirms no worker was run and no push sent. The web service's server-side service-role setting does not verify a separate staging worker's URL/key target.
- **Cost/throughput:** Render's [Cron Jobs docs](https://render.com/docs/cronjobs) require a one-shot command, prevent overlapping runs, and state a $1/month minimum per cron service with active-time billing. The worker defaults to one queued job per run, so a once-per-minute schedule has nominal capacity of one push per run; slow runs defer subsequent runs. No service, paid plan, schedule or push was created/enabled.
- **Status: BLOCKED.** Before any staging worker run, independently bind it to the verified staging project/key, reconcile schema/migration state and backup/rollback, confirm cost approval, and ensure only disposable subscriptions are reachable. A real test-device send still requires explicit consent. No staging or production setting/database/deployment changed.
