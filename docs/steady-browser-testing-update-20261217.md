# Steady Tasks browser testing update: 17 December 2026

## Status: open, not deployed
The live app remains on the existing production version. The upgrade is not release-ready. These notes record investigation and tests, not a completed deployment or finished product.

## Timeline and evidence
1. An isolated candidate addressed a late username response reopening the app after sign-out and transient session refresh failures. Earlier focused unit and simulated race tests passed. These changes remain local and unintegrated.
2. One earlier mocked browser run passed email and username sign-in and a refresh/sign-out race. This was a rehearsal using fake service responses, not a live Supabase test.
3. Two newer full mocked browser suite runs passed initial navigation but each failed waiting for username setup after the email-confirmation callback. A diagnostic captured a saved mock session and the message Email confirmed. Signing you in, with no mock /auth/v1/user request observed. The cause is not yet established; do not claim a fix.
4. A separate cross-tab candidate passed four simulated tests: concurrent renewal, Web Locks serialization, late refresh after sign-out, and account switch. The simulated tests passed again during this investigation. This does not prove real browser behavior.
5. Real Chromium two-tab tests did not complete. Multiple attempts, including a separate rerun after the other investigation finished, timed out during page loading before the test scenarios. Low available memory and competing processes were observed during an earlier run and could contribute, but the root cause is unproven. Do not weaken assertions to make the test green.

## Plain-language definitions
Production is the real app. Staging is a separate test copy with a separate database. A session keeps a person signed in. A mock simulates another service and cannot prove real service behavior. A migration changes database structure and must be verified before use.

## How to repeat, safely
Use isolated source and mock accounts, not real customers or a production database. Review the candidate source and its exact base version before applying any patch. Run python tests/e2e_playwright.py --scenario full for the entire mocked browser suite. Run node tests/auth_cross_tab_refresh_regression.mjs for simulated cross-tab behavior. In the separate local cross-tab candidate run python tests/auth_cross_tab_chromium_regression.py for real Chromium tab behavior. Record the exact source version, command, date, exit status and failure. An incomplete or timed-out run is not a pass. Never commit passwords, service keys, access tokens or private user data.

## Remaining release gates
Investigate and fix the callback and browser-runner failures with reproducible evidence. Independently review cross-tab changes, including browsers without Web Locks. Integrate and retest all security, reminder and auth changes together. Verify staging is isolated and correctly configured, migrations match the correct database, and actual browser sign-in and phone notifications work. Verify worker operation, monitoring, backups and rollback. Only after all checks pass may the approved upgrade be deployed. The final product and complete reapplication instructions must be documented after verification, not invented in advance.

## Artifact locations
The local browser investigation is in the isolated steady-e2e-mock-diagnosis-20261217-isolated workspace; the cross-tab candidate and new browser test are in steady-cross-tab-auth-investigation-20261217. These local workspaces are scratch, not durable release artifacts. The earlier review notes are docs/steady-browser-auth-followup-20261217.md in this review branch.