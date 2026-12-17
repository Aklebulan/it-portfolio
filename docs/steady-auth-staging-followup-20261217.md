# Steady Tasks auth and staging follow-up (17 December 2026)

## Account authority
Trent confirmed that the Render account signed in as Victor is authorized. This resolves the identity-authorization question; it does not by itself verify staging isolation, migration state, or approve a production deployment.

## Local session-recovery candidate
In the isolated diagnosis workspace, transient network and HTTP 408, 429 and 5xx refresh failures retain the stored session while keeping the task view gated. Invalid refresh responses 400 and 401 sign out the current session. Guards reject late refresh and username-claim responses after sign-out or account replacement. Candidate not integrated or deployed.

Verification: node syntax check, auth race and refresh regression scripts, 13 username-auth unit tests, and git diff --check passed. Independent review found no blocking defect in the in-tab fix, but simultaneous cross-tab refresh-token rotation remains untested. Retained refresh credentials remain on the device during transient failures.

## Browser sign-in
Focused mocked Playwright reruns remain inconclusive. An independent isolated rerun received HTTP 200 from the mock app but timed out before page-state diagnostics; a second attempt timed out starting Chromium. Neither reached email sign-in. Do not infer an app defect or browser end-to-end success from those attempts. Earlier run observed mocked username sign-in; email sign-in remained stalled.

## Staging
The staging Supabase dashboard shows project steady-tasks-staging and the Render service environment page has no variables or linked groups; /api/config returned 503. The staging service last successful commit is a92f1d7, which predates the username-auth fix. Prior read-only database inspection found unknown migration history and an older prepare_reminder_delivery function. Do not connect the older build to staging or apply migrations until isolation, candidate security, exact schema, migration source drift and safe rollout have been verified. No hosted configuration, migration, deployment, worker or test messages were changed.

## Open release gates
Repeatable full browser runs and cross-tab refresh tests; integrated and reviewed candidate; isolated staging dependency and migration verification; hosted account isolation and push tests; worker operation, backup, rollback and old-worker drain. Live production remains unchanged.