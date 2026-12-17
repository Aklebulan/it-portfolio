# Steady Tasks issue tracker: part 3

## ST-09 — Browser regression: confirmation callback timeout

- **Origin/evidence:** `python tests/e2e_playwright.py` was rerun separately on the local candidate and failed at `tests/e2e_playwright.py:220` waiting for the expired/failed confirmation-link message. An earlier run reached a different `#sign-out` click timeout with the header intercepting pointer events. The tests start their own local mocked app; these failures do not establish hosted behavior. Root cause may be app behavior, test timing, browser state, or environmental interference and has not been established.
- **Solution:** Capture a sanitized browser trace, console errors and UI state at failure; isolate and reproduce each failing path, fix the verified app/test root cause without weakening assertions, and rerun in a clean sequential environment. Include expiry callback, URL token removal, session isolation, sign-out and stale-request regressions.
- **Closure evidence:** Repeatable successful full browser runs with artifacts and no hidden console errors; later hosted staging confirmation tests use test accounts. **Status: OPEN.**

## ST-10 — Notification test instability

- **Origin/evidence:** A prior full local run reported an intermittent notification test failure even though an isolated run passed. A later local suite reported 55/55 passing, but one pass does not explain the earlier failure.
- **Solution:** Preserve the original failure if available; rerun a bounded series, isolate test state, timers, scheduling and mocks, then correct the demonstrated cause. Do not hide failures by retrying until green.
- **Closure evidence:** A documented root cause and fix, repeated isolated and full-suite passes, and separate hosted notification checks. **Status: OPEN.**
- **17 December local retest:** In `steady-fixed-integrated-20261214` at base `ff83022` with uncommitted candidate changes, `python -m unittest discover -s tests -p 'test_*.py'` ran 56 tests and failed (one failure, one error). `test_bounded_push_success_sends_generic_payload` raised `push_deadline_exceeded`; `test_bounded_push_classifies_abrupt_process_failure_safely` also reported `push_deadline_exceeded` instead of the expected process-error classification. The execution environment may affect child-process scheduling; the cause is not established. No hosted notification was sent. Repeat under a controlled environment, capture process startup and elapsed timing, and investigate before changing the deadline or tests.
- **17 December follow-up investigation:** Three consecutive full offline runs passed 56/56, taking 7.84, 7.79 and 7.96 seconds wall time. In Python 3.14.4 on a single-CPU Linux sandbox (default `forkserver`), the two previously failing tests and the hanging-sender termination test also passed with `forkserver`, `fork` and `spawn`. A standalone process startup probe measured 0.002–0.139 seconds for these methods in this run. This does not establish the cause of the earlier failure or prove production behavior.
- **Controlled timing probe:** Locally inserting a 2.2-second delay *after* `join()` returned, with a 2-second deadline, reproduced both classifications: the success child had already exited 0, and the crash child had exited 23, but both were reported as `push_deadline_exceeded`. This demonstrates a potential misclassification if the parent is delayed after the child finishes; it does not prove that happened in the original run. If a real provider accepted a notification before a timeout or uncertain acknowledgement, a retry could duplicate it. Review deadline/lease and acknowledgement semantics, add deterministic regressions, and assess duplicate-delivery risk without weakening the hard deadline. No change has yet been made to the worker or deadline. **ST-10 remains OPEN.**


- **17 December isolated fix and verification:** Added a local worker fix: after the bounded join/child termination, a received valid provider result is honored even if the parent observes it late. Missing results remain process errors or deadline failures; hanging children still receive bounded termination. This avoids retrying a known successful send solely because the parent woke late, while preserving failure classification. Added regressions for delayed-parent success and crash, malformed results and lingering child acknowledgements; before the fix both delayed-parent regressions failed. A real 2.2-second parent delay on a 2-second deadline now reports success for exit 0 and process error for exit 23. Three final full offline candidate runs passed 60/60 each. No live notification was sent. The original intermittent failures are not proven to have this cause. The 60-test runs used an isolated local candidate with additional uncommitted changes; this review branch contains the isolated worker-and-test patch, not the complete candidate, so it is not deployable without integration and re-testing. A genuine timeout, lost provider acknowledgement, worker crash, or failure to record a successful send can still lead to duplicate deliveries on retry or lease expiry. Exactly-once delivery is not established. Hosted checks, security review, staging isolation and a deliberate delivery-guarantee policy remain open. **ST-10 remains OPEN.**

## ST-11 — Hosted username dependencies and isolation unverified

- **Origin/evidence:** Username login needs server-only administrative access and an atomic Upstash Redis limiter; the web blueprint alone does not prove either is configured. The local readiness probe does not attest every schema constraint. Staging account/username behavior has not been end-to-end verified.
- **Solution:** Provision/verify dedicated staging-only dependencies with least-privilege credentials in private server settings. Keep admin credentials out of client config. Test limiter unavailable/fail-closed behavior, verified-email requirement, uniqueness/races and two-account visibility with disposable accounts.
- **Closure evidence:** Reviewed hosted tests and logs without tokens; username setup/login cannot cross accounts or bypass verification, and unavailability fails safely. **Status: OPEN.**

## ST-12 — Signup email delivery and callbacks unverified

- **Origin/evidence:** Earlier users reported slow/missing verification mail, including a message in spam; the cause was not established. Local mocked coverage and callback tests do not show live email delivery or correct Supabase redirect/SMTP behavior.
- **Solution:** Use a dedicated staging email sandbox or approved test mail setup, verify permitted staging redirect URLs and test signup, confirmation, resend and expiry on disposable accounts. Record delivery time and spam outcomes without saving messages containing tokens. Investigate actual provider logs before attributing blame.
- **Closure evidence:** Repeatable safe delivery and confirmation, correct redirects, generic expired-link handling, and sanitized failure logs. **Status: OPEN.**



---
[Issue tracker index](steady-tasks-issue-tracker.md)
