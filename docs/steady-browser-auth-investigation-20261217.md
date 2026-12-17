# Steady Tasks browser auth investigation, 17 December 2026

Release status: BLOCKED. Work remains local and production is unchanged.

1. Browser sign-in test: a mocked username login reached the signed-in UI and then sign-out. Focused browser runs were inconsistent: some timed out before the welcome heading, others reached mocked email login but did not complete. The email sign-in root cause is not established.
2. Username claim after sign-out: deterministic local reproduction showed a delayed successful claim reopening the app UI with no stored session. A candidate guard in the isolated worktree checks the session revision and token before processing the claim response. Deterministic regression verifies that this response no longer reopens the UI. Browser verification, error response, account switch and broader review remain necessary. The candidate is not deployed.
3. Transient refresh network failure: deterministic local reproduction showed that a network error during refresh clears the saved session. Unfixed. The boot catch also clears the session; any fix must cover both paths and distinguish temporary errors from invalid sessions.
4. Staging: Render has no application environment variables and /api/config previously returned 503. A separate Supabase staging project exists; verify ownership and staging-only credentials and migration history before changes. Render documents that saving variables alone does not apply them until the next deployment. Supabase recommends separate projects for production and staging. No hosted settings or credentials were changed.
5. Remaining gates: integrate and independently review fixes; repeat browser, security and migration tests; validate staging account isolation and real-device push, worker operations, backups and rollback. Do not deploy the upgrade until these pass.

Sources: https://render.com/docs/configure-environment-variables and https://supabase.com/docs/guides/deployment/managing-environments
