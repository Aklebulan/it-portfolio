# Steady Tasks: issue-to-resolution and release tracker

Last reviewed: 18 December 2026, Africa/Kampala. **Release status: BLOCKED.** This is an evidence log and work plan, not a claim that fixes have been deployed. Staging is separate; production and real-user data must not be changed during these checks. This public document deliberately excludes credentials, personal data and private endpoints. Never commit keys, JWTs, tokens, database connection strings, deploy hooks, or device subscription endpoints.

## How to read the tracker

Each item links its origin/evidence to the proposed remedy, current state, and a test required before closure. **Observed** means actually seen; **suspected** is a hypothesis, not a conclusion; **proposed** is not yet implemented. IDs are stable: cite them in future commits, tests and release notes. Log each attempt under the item, including date, exact safe test, result, artifact/commit, remaining risk, and who approved any hosted change. Never mark an item complete from a local mock when it requires a hosted test. Items may block one another.

## ST-01 — Staging configuration returns 503

- **Origin/evidence:** Render's staging service settings showed no service environment variables, no secret files and no linked environment groups. Its homepage returned 200, but `/api/config` returned 503 `The hosted app is not configured yet.` The deployed `app.py` `config()` requires an HTTPS `SUPABASE_URL` and a public `SUPABASE_PUBLISHABLE_KEY` or `SUPABASE_ANON_KEY`. Empty configuration is consistent with the failure; it does not establish anything about subsequent database/auth functionality.
- **Solution:** First independently verify the dedicated Render service and Supabase staging project. Populate only staging URL and public key in private Render settings; keep secret and service-role keys out of browser configuration. Configuration changes may trigger a staging deploy. For the no-send pass, do not enable a worker or trigger signup, resend, or reset email.
- **Closure evidence:** `/api/config` returns 200 and exposes only the intended staging public configuration; no service-role/secret key or production reference; disposable test login works after the later relevant security checks. Record redacted settings and selected revision. **Status: OPEN; no configuration change yet.**

## ST-02 — Staging revision differs from local candidate

- **Origin/evidence:** Render displayed GitHub commit `a92f1d7`; local candidate is `ff83022` with uncommitted `app.py` and browser/auth-test changes. Histories differ; commit ID alone is not a file diff. Source inspection found the deployed `app.py` uses older username-failure handling, while the local working copy contains random dummy credentials and a longer minimum failure time.
- **Solution:** Make a file-by-file comparison, review uncommitted changes, add regression tests, preserve a reproducible committed candidate on the staging branch, and deploy that exact reviewed revision only to staging. GitHub branch auto-deploy is enabled for changes within `projects/steady-tasks-web`; documentation outside the root was chosen to avoid an application deploy. Confirm Render events after future commits.
- **Closure evidence:** Reviewed diff and test results recorded, staging deployment SHA equals the intended reviewed source, and hosted checks pass. **Status: OPEN; local fix is not proven deployed.**

## ST-03 — Username authentication synthetic-account bypass

- **Origin/evidence:** The older unknown-username path could use a predictable synthetic email plus the submitted password, potentially accepting a matching synthetic account. This is an authentication security issue, not merely a display problem.
- **Solution implemented locally:** For unknown or unverified usernames, `app.py` generates random dummy credentials and discards any returned grant; only a verified resolved user uses their actual email. A shared username/global Redis limiter is also present. Review the actual diff and test it before promoting it to staging.
- **Closure evidence:** Auth unit tests for unknown/unverified names and a synthetic-account collision pass; hosted isolated staging tests confirm unknown identities cannot receive a session; security review approves. Local mocked username/auth-readiness tests passed; this does **not** prove the hosted version is protected. **Status: MITIGATED LOCALLY; OPEN FOR RELEASE.**
- **18 December 2026 local update:** Username-only UI changes in the active candidate passed mocked VM tests and a mocked Chromium DOM harness. These are local/mock-only checks; the full server-backed E2E timed out. No hosted auth behavior or deployment is verified. See the dated staging-validation entry.

## ST-04 — Username-existence timing leak

- **Origin/evidence:** Existing and missing usernames follow different lookup/auth paths. Local failure handling applies a one-second minimum and dummy grant work but is explicitly not constant-time; real network and provider latency may still differ.
- **Solution:** Review equivalent failure paths and rate limiting, measure response-time distributions under controlled isolated staging conditions, reduce actionable differences where practical, and document remaining leakage and security acceptance. Do not promise perfectly constant-time behavior over a network.
- **Closure evidence:** Generic error messages; rate-limit fail-closed behavior verified; a reproducible bounded comparison and security decision recorded. **Status: PARTIALLY MITIGATED LOCALLY; OPEN.**



---
[Issue tracker index](steady-tasks-issue-tracker.md)
