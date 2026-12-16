# ST-09: local browser-test investigation, 17 December 2026

## Scope and outcome
The isolated candidate's mocked Playwright browser suite passed on two successive corrected iterations (240 s and 268 s). The second run included an explicit wait for delivery of the old-account response; it is the sole full run of the final test version. The local unit suite also passed: 55 tests in 7.657 s, with Python ResourceWarnings about cleanup of mocked HTTP errors. No production code, hosted configuration, real-user data, or production deployment was changed in this work. Results are local and mocked, not proof of hosted authentication, RLS or push delivery.

## Evidence and diagnosis
- A callback-error run timed out, then diagnostic state showed that the expected error appeared after the test's shorter wait. Page resources in that diagnostic took approximately 4–7 seconds each, and local browser runs were slow. This confirms at least one timeout was premature; it does not prove all earlier callback failures had the same cause.
- An earlier sign-out click was intercepted by the header. Smooth scrolling is a plausible contributing factor, not a proven sole cause. Reduced-motion browser settings are now used, without force-clicking or disabling actionability checks.
- The refresh-versus-sign-out case waited only three seconds for a refresh after navigation; a full run reached that checkpoint and timed out. The previous fixed 0.7 s mock response delay did not guarantee the intended race actually happened under slow execution.
- The mock server's stderr was an unread pipe, a potential blocking hazard; failure could also leave a child server behind. These were corrected, but neither is claimed as a confirmed cause of the observed callback timeout.

## Changes in isolated test harness
Server stderr goes to a temporary file, and the test terminates and waits for its server in a finally block. Timeouts accommodate the slow environment; progress checkpoints identify the failing phase. Reduced motion preserves real click checks. Explicit events hold stale-account and refresh mock responses until after account switch or sign-out, and the test waits for each response before checking the relevant security assertions. The mocked network remains fail-closed for other remote hosts. No assertion was intentionally removed or replaced with a force click.

## Verification
- Corrected browser test: successful iterations in `/tmp/steady-browser-controlled.log` and `/tmp/steady-browser-confirmation.log`; the latter tests the final event synchronization. Logs may be ephemeral. Both checked confirmation errors and URL cleanup, account switch, stale 401, refresh/sign-out, tasks, settings, and mocked world panel.
- `python -m unittest discover -s tests -p 'test_*.py'`: 55 passed; ResourceWarnings observed. See local `/tmp/steady-unit-browser-check.log` while available.
- A single final-version full run is not statistical proof against flakiness; repeat in a suitably provisioned environment and separately exercise hosted staging with disposable accounts.

## Remaining release blockers
Staging `/api/config` returned 503 and Render showed no staging environment variables; exact cause and staging-only configuration need secure verification. Reconcile the deployed staging revision with the local auth fix and test changes. Complete read-only database grants, policies and migration preflight, review rerun/destructive risks before migrations, then validate two-account isolation, signup and usernames. Investigate the earlier notification-test instability, Python resource warnings, and test real staging worker, Redis/provider and push behavior. Review news/rates rights and live integration. No production release until the release/security gates pass.

## Follow-up: notification stability and resource cleanup
Five separate runs of the local 13-test mocked push-worker suite all passed (65 test executions). The original intermittent failure traceback was not recovered, so its cause remains unknown; these passes do not establish a fix for it. Two tests use short process deadlines and are potential timing-sensitive leads, not proven causes.

The HTTPError ResourceWarnings in the username test helper were traced to response objects not being closed on expected error responses. The helper now closes each error in a finally block, including when JSON parsing fails. The full 55-test suite passed again with ResourceWarning promoted to error and no ResourceWarning text in the captured log. Python may report destructor warnings as ignored exceptions, so the log was also checked explicitly. No production implementation was changed for this cleanup. Upstream HTTPError cleanup in app.py and the push worker was identified as a separate code-review lead, not as the source of the test warnings, and remains unverified.

The repeated tests did not exercise a real push provider, Redis, a scheduled worker or a physical device. The notification-flakiness issue remains open until the original failure is explained or stronger stability evidence is gathered. Local evidence is in `/tmp/steady-notification-repeat.log` and `/tmp/steady-unit-clean.log` while available.
