# Steady Tasks sign-in diagnosis: 17 December 2026

## Current status
The existing live app was not changed. No app fix was established or deployed. One focused browser test passed with mock accounts, but its repeat timed out on initial page navigation before the confirmation test could start. Neither a full browser pass nor a reliable fix has been established.

## Investigation in order
1. Earlier full browser tests stalled at the email-confirmation callback. They saved the mock session but did not observe the expected user-verification request. The cause was not established.
2. A focused Node simulation of the same isolated auth candidate passed. It checked that the callback stores the session, removes the token fragment from the URL, verifies the user and reaches username setup. It does not test an actual browser.
3. The original full mocked browser test ran on its own with a 260-second overall bound. It reached the successful confirmation callback but timed out before completing. This is not a pass.
4. An initial reduced-interception experiment had an incorrectly escaped matching pattern and still intercepted local assets. Disregard that result as evidence about selective interception. The pattern was corrected and checked against local page and asset URLs, local API URLs, mock provider URLs and unrelated external URLs.
5. With that corrected test harness, a focused Chromium test passed once. Using mock service responses, the app verified the callback user, removed the fragment, kept the task content hidden and reached username setup. This demonstrates the candidate can work in one controlled browser run, not that it works reliably or with the real service.
6. A repeat of the same focused test timed out on the initial page load, before exercising the callback. Browser navigation remains unreliable in this environment. The repeat is a failed run, not a second pass. The reason for the timeout and the earlier callback stalls remains unproven.

## Next steps
Identify why the local browser and app assets load unpredictably. Repeat the focused callback test until reliable, then run the unshortened browser suite, real-browser multi-tab races and security regressions. Test the integrated candidate in isolated staging with test-only credentials. Only deploy after all migration, reminder, phone-notification, recovery and security checks pass. Do not weaken assertions or replace failures with timeouts described as success.

## Repeating the checks
In the isolated workspace, run node tests/auth_confirmation_callback_regression.mjs for the focused simulation. The experimental Chromium harness is tests/e2e_confirmation_selective_experiment.py and can be run with python tests/e2e_confirmation_selective_experiment.py --scenario full. Despite that scenario name, this experimental copy only runs the focused callback check, not the full suite. The original full test is python tests/e2e_playwright.py --scenario full. These local experiment files are not yet integrated into the review branch. Do not use production credentials; never publish secrets or real user data.

Previous record: docs/steady-browser-testing-update-20261217.md.