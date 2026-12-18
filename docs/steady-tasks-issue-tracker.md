# Steady Tasks issue tracker

Release status: **BLOCKED**. Each issue has evidence, origin, solution, status and closure criteria. No credentials are included.

1. [Configuration, source and username security (ST-01 to ST-04)](steady-issues-part-1.md)
2. [Migrations and database protections (ST-05 to ST-08)](steady-issues-part-2.md)
3. [Browser tests, notification flakiness, username dependencies and email (ST-09 to ST-12)](steady-issues-part-3.md)
4. [Push delivery, content rights, release gates and ordered work (ST-13 to ST-15)](steady-issues-part-4.md)

[Staging configuration log](steady-tasks-staging-validation-2026-12-17.md)

Production stays unchanged until security, migration, staging and release checks are passed.

## 18 December: username and reminder check

- Origin: tester successfully created a verified staging account but did not see username setup, and requested a username welcome and reminders.
- Evidence: username setup already exists in staged source but is gated by authenticated readiness checks. The staging config endpoint returned HTTP 200; no VAPID public key was configured. The current source checks due deadlines for open-app alerts but has no separate reminder-time setting. Closed-app push has not been validated.
- Username solution in progress: a personalized username welcome, generic fallback, and account-switch guards were prepared in an isolated local worktree. Browser regression checks timed out; not deployed. A separate isolated fix rejects any successful synthetic-account grant for unknown or unverified usernames. Nineteen auth/readiness unit tests passed locally. These are not end-to-end proof.
- Reminders solution in progress: the existing local push safety candidate passed 39 focused local tests and disposable database security checks. The staging database must be reconciled and the guarded forward migration reviewed before any migration; phone delivery and worker setup remain unverified. No email task reminders.
- Closure requires reviewing and integrating both candidates, verifying staging dependencies and database isolation, passing browser and real-device push tests, and verifying username selection and username/email login. Do not deploy the upgrade or claim delivery works until these checks pass. Production is unchanged.