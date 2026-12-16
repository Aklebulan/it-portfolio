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

Related: [Staging configuration and validation log](steady-tasks-staging-validation-2026-12-17.md).


---
[Issue tracker index](steady-tasks-issue-tracker.md)
