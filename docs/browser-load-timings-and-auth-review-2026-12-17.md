# Steady Tasks: local page-load timings and focused auth review

Status: **investigating; not release-ready**. This entry follows the earlier sign-in investigation on 17 December 2026. Production and staging were not changed.

## Page loading: what was measured

A local-only Python diagnostic (`tests/page_load_latency_diagnostic.py` in the isolated worktree) ran the candidate server with timing instrumentation, real headless Chromium, service workers blocked, local assets served normally and external requests blocked. The diagnostic uses placeholder public settings and no real account or service. It does not exercise sign-in and is not a release test.

- Three isolated navigations reached DOM content loaded with HTTP 200 in 19.38, 13.96 and 10.56 seconds as observed by the automation client. Browser navigation timing showed DOM content loaded at 16.55, 10.76 and 10.04 seconds respectively.
- Over 223 server-handler requests, median processing time was 6.64 ms and maximum 72.47 ms. This measures time inside the handler, not the complete browser-to-server journey.
- A concurrent independent HTTP probe requested an asset 184 times: median 32.73 ms, maximum 307.6 ms, with no reported request errors.
- Browser resource timings recorded long intervals before requests started, around 3.1–6.2 seconds for several first-wave assets, followed by substantially faster response starts. These observations localize a large part of the delay before the HTTP response but do not establish why, or prove that the browser harness rather than app logic is at fault.
- The measured runs do not reproduce the prior timeout and do not prove reliable sign-in, production performance, an application fix, or a resolved root cause. The diagnostic uses a 45-second navigation limit only for observation; it is not a change to the release suite or its assertions.

Reproduce in the isolated worktree: `python -u tests/page_load_latency_diagnostic.py`. Output is in `docs/browser-e2e-runs/page-load-timing-2026-12-17.log`. Do not introduce real credentials or point this diagnostic at live services. Its script and log are local-only at this point, not part of the deployed app.

## Focused independent source review

A separate read-only review of candidate username authentication found no verified authentication bypass, cross-user task access or direct username-enumeration response in the code it inspected. This is not a security certification and did not run the database or browser.

- Candidate migration `supabase/migrations/202612140001_account_usernames.sql` restricts username reads and claims through identity-aware rules; actual staging grants, RLS and migration state are unverified.
- Access and refresh tokens are stored in browser localStorage (`static/app-auth.js`); successful same-origin script injection could read them. The limited review found no obvious HTML injection sinks in the scanned JavaScript, but did not prove XSS absence.
- Username login removes email from a returned JSON user object but the access token can still contain the authenticated account's email. JWT payloads are readable. If hiding email from the signed-in browser is a requirement, this is not satisfied.
- The implementation does not guarantee constant-time login. Generic errors and a floor reduce obvious differences but do not prove timing-based enumeration is impossible.
- Actual Supabase RLS, migrations, provider behavior, full cross-tab behavior, push, staging and broader security remain open.

## Next gates

Use a stable or independently characterized browser test environment, compare against a minimal non-app control and repeat the original tests without weakening assertions. Establish the cause of the confirmation/navigation and cross-tab failures, then independently verify the integrated candidate, database migrations and isolation, real-device push, worker drain, monitoring, backup and rollback before any live change. One local navigation diagnostic and a focused source review do not clear any release gate.
