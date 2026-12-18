# steady-tasks-issue-tracker.md

https://raw.githubusercontent.com/Aklebulan/it-portfolio/staging/steady-tasks-20261214/docs/steady-tasks-issue-tracker.md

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

## 18 December 2026: full username test and staging release gate
- Origin: Trent requested full username testing and staging deployment only after it works; production must remain unchanged. Isolated combined candidate is at steady-username-fulltest based on c972ce5. It is uncommitted and not deployed.
- Evidence: 56 Python tests passed, six deterministic frontend VM tests passed, and 10 Chromium assertions passed using the actual auth script with mocked Supabase/API responses and a simplified test DOM. A fresh disposable PostgreSQL test passed 12 permission, verification, ownership, RLS and uniqueness checks; one of two simultaneous case-insensitive claims succeeded. These do not prove hosted account flows.
- Read-only staging database inspection: the username table and claim function are present with forced RLS, own-row read policy, required constraints and restricted function permissions. Project reference matched staging; the dashboard labels its default branch main PRODUCTION. No hosted database records or settings were changed.
- Security: the integrated candidate uses random dummy credentials for unknown/unverified names and rejects apparent dummy-auth success. A newly added local check rejects a 2xx claim RPC result that does not match the requested username; an uncertain result tells the user to refresh before retrying. The shared login limiter remains vulnerable to denial-of-service against the app-wide and per-username quotas; needs mitigation/release review.
- Status BLOCKED: authenticated hosted username readiness, live verified-user setup and username/email sign-in, Render staging service credentials/configuration, release/rollback plan and post-deploy smoke test remain unverified. Local browser tests use mocks. Do not deploy production or claim the feature is live; do not deploy staging until the outstanding safety gates are cleared.

- Follow-up Render staging inspection: service steady-task-staging tracks staging/steady-tasks-20261214 and currently runs c972ce5. The visible Environment Variables list contains only SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY, with no linked environment groups. No server-only Supabase service key or Redis environment variables are configured there; the username readiness gate will not pass as configured. No settings or deployments changed.

## 18 December 2026: isolated limiter follow-up
- Evidence: staging /api/config returns the expected isolated Supabase project URL. The isolated local candidate's limiter adjustment prevents a locked username from draining the shared global rate bucket; 56 local Python tests passed after this adjustment. Tests are mocked local evidence only, not a deployed or hosted-flow verification.
- Remaining security risk: per-name lockout remains, and distributed global spray can still cause denial of service. The limiter adjustment mitigates one interaction; it does not resolve the broader risk.
- Status BLOCKED: no username update has been deployed. Staging Redis/Upstash access and a real user flow are not established. Do not treat the staging config response or mocked tests as sign-in validation. Production remains unchanged; no hosting configuration or application deployment was changed.

## 18 December 2026: staging deployment and open security gates
- Origin: Trent authorized deployment to staging only. The previously documented staging hold was superseded by that instruction; production remains unchanged.
- Evidence: GitHub staging commit 15324d6 has the same tree as reviewed candidate 912c2d1. Render service srv-dcg4cfff3r2c73alpa60 reported commit 15324d6 Live after manual deployment. The staging homepage and /api/config returned HTTP 200. A synthetic username-login request returned HTTP 503 because the staging service has no UPSTASH_REDIS_REST_URL or UPSTASH_REDIS_REST_TOKEN configured. Username functionality is therefore not verified or ready.
- Database: read-only inspection of staging project mzhlzendorkjpwmvqvxg showed service_role SELECT only on account_usernames and authenticated execute on claim_account_username(text). No app migration ledger was found; migration history is unconfirmed. No SQL was changed during these checks.
- Security: local review found a per-username 10-attempt lockout and a global 600-attempt limit per 15 minutes that unauthenticated attackers could exhaust. Proxy visitor identity and timing-based enumeration remain unverified. A password reset was submitted for the dedicated staging Upstash database; completion and replacement credential connectivity remain unverified. Do not enable username sign-in until security controls are reviewed and tested.
- Tests: 57 Python tests passed locally; these are not hosted end-to-end tests. Closure requires a safely configured and verified Redis credential, mitigations for targeted and shared lockout with proxy-trust and enumeration testing, then verified disposable-account username claim and username/email sign-ins. Never test with Trent's real account.


## 18 December 2026: limiter redesign review and staging security gate
- Origin: follow-up security review of username sign-in after the staging release gate was recorded above.
- Evidence: the former shared limiter used a per-username 10-attempt counter and a global 600-attempt/15-minute counter. An attacker could exhaust a named account's counter or the shared global budget and deny username sign-in. The current isolated local candidate changes this to a limit of 10 attempts per username+source-IP pair and 600 per source IP per 15 minutes. This reduces cross-source lockout of one named account, but it does not provide an account-wide distributed-attack limit: an attacker rotating source IPs can exceed 10 guesses against an account. Source-IP limits can also affect people sharing a NAT/VPN.
- Identity trust remains a deployment gate. The candidate fails closed unless an explicit client-IP mode is configured; forwarded headers are not accepted as trusted merely because they are present, and proxy-header mode requires a trusted peer, one literal address, and verified trusted-proxy configuration. Untrusted, duplicate/ambiguous header handling and the actual Render proxy overwrite/trust chain still require verification; Render's real proxy behavior has not been established. Do not enable username sign-in based on local tests alone.
- Candidate status: the limiter/IP-trust change is only in the isolated local working tree and is uncommitted; it has not been published or deployed. Sixty Python tests passed before the latest fix, not after it. Post-fix test results are not established, and end-to-end username sign-in has not been proven. Staging still lacks Redis configuration and username sign-in returns HTTP 503. No mitigation is deployed or resolved; production remains unchanged.
- Status BLOCKED. Before reconsidering enablement, run and record the post-fix tests, verify Redis connectivity and Render's actual trusted proxy/header behavior, test spoofed/duplicate/ambiguous source headers and distributed account-targeted abuse, and complete a real disposable-account end-to-end sign-in flow. Consider an additional abuse-control layer (such as a managed challenge/WAF) for distributed attacks. Do not use Trent's real account.

## 18 December 2026: integrated username, push and reminder candidate
- Origin: Trent requested the username, notification and reminder fixes and staging deployment, with production unchanged.
- Local candidate: integrated commit c30d661. Username sign-in adds a server-verified challenge and per-source limits; push changes include ownership checks and generic notification content; reminder safeguards include a send fence and the approved 14-day maximum age and 30-day ordinary-record cleanup. The candidate has not been published or deployed.
- Evidence: 91 Python tests, 9 frontend VM tests, and disposable PostgreSQL migration, security-role, send-fence, age/cleanup, and worker fault tests passed locally. Full browser E2E timed out; a live sign-in and phone delivery have not been verified.
- Hosted status: staging remains on 15324d6; username sign-in returned 503 with Redis settings absent. An Upstash credential reset was submitted but not verified or installed. Turnstile, trusted ingress behavior, VAPID keys and a scheduled push worker are not configured or verified. Staging schema inspection found no task, subscription, or outbox rows; migrations and hosted function ownership/RLS still need release checks. No staging migrations were applied.
- Status BLOCKED: confirm staging-only credential and ingress setup, review and apply the matching migration sequence after confirming worker drain, provision a worker, and test two disposable accounts plus supported phone delivery before claiming success. Production was not changed.

## 18 December 2026: cross-tab session and RPC redirect review
- Origin: continued security and reliability review of the integrated local candidate, based on the existing sign-out and phone-push work.
- Evidence: the browser kept an in-memory session when another tab replaced or cleared shared storage. A loopback probe also showed Python's default urllib redirect handler could forward the Supabase RPC Authorization and apikey headers to a redirect target.
- Local fixes: invalidate the prior tab's session and visible account state on storage change without deleting a replacement session; reject RPC redirects and close HTTP error responses. Regression tests cover replacement, clearing storage and credential-forwarding redirects. Both changes are candidates, not deployed.
- Verification: combined local candidate passed 92 Python unittest tests and 10 deterministic JavaScript VM tests; git diff --check passed. Some pre-existing HTTP error test fixtures emitted ResourceWarnings. These tests do not establish real browser concurrency, hosted account flows or phone push delivery.
- Remaining gates: independently review cross-tab behavior and the complete candidate, reconcile staging schema and migrations, verify staging Redis and trusted proxy/abuse protection, then exercise disposable account login, real browser sign-out and real-device push. Production remains unchanged. Release remains BLOCKED.
- GitHub publication warning: work/steady-tasks-security-fixes-20261218 is an INCOMPLETE copy because the file upload failed partway. It is not the tested candidate and must not be deployed. The complete tested candidate is locally committed as ac7dd4df8204179847ce5df7989044b8167e04ec; publication still needs completing and verifying.

## 18 December 2026: GitHub publication verification
- Origin: the earlier candidate upload was incomplete; subsequent uploads were verified by fetching the isolated work branch and comparing its Git tree against local candidate 23725e528a5cb1c9e61d75be584ad60fd9f3777c.
- Evidence: branch commit 85eb3d207fc90197ae0acb66ce1aa3155bb3c36c contains matching file contents for all candidate changes. The web upload stripped the executable bit from three test shell scripts: test_prepare_reminder_delivery_forward_migration.sh, test_prepare_reminder_delivery_security_roles.sh, and test_reminder_delivery_send_fence_integration.sh. Their contents match but their remote modes are 100644 rather than the local 100755. They can be run explicitly with bash, but the branch is not an exact tree match until permissions are restored. A root publication warning is retained.
- Status: candidate content published, exact publication incomplete because of permissions. Staging remains BLOCKED pending the prior Redis, proxy/abuse controls, configuration, migration review, real sign-in and phone-push gates. No deployment or production changes were made as part of this upload.


### 2026-12-18: executable permissions restored

The three scripts lost executable mode during publication (100644 instead of 100755). Commit f9c005cbff2529dd106cee2d1be7e9e0dc9126b6 restores only those modes, with no content changes. After fetching the work branch, all three entries were verified as 100755 and the remote tree matched the local candidate. The prior local results remain 92 Python and 10 simulated browser checks; they do not prove hosted behavior. Release remains blocked pending staging service and Redis verification, migration reconciliation, security review, real sign-in and phone-push delivery. No deployment was performed.


### 18 Dec 2026: privileged upstream redirect blocker

A local review reproduced the app's generic upstream HTTP helper following redirects and forwarding dummy Authorization and apikey credentials to a second server. The isolated candidate now rejects upstream redirects and returns a 503 without following them. New local integration tests exercise GET and POST with 301, 302, 303, 307 and 308 redirects and assert that the target is never contacted; ordinary successful and error responses are also checked. This fix is local pending final regression results and publication. Hosted staging, database grants/migrations, trusted-proxy behavior, Redis and actual phone-push delivery are not yet verified. DO NOT DEPLOY until these gates pass. Production was not changed.


### 18 Dec 2026: migration safety and upload alignment

Read-only preflight on the staging Supabase project found 0 outbox rows, so 0 orphan, terminal and active-lease rows at the time of checking. The migration ledger is absent. The existing prepare function matches migration 001's original body fingerprint; 004 cannot be applied directly because its predecessor functions and trigger are absent. Migration 003 deletes orphan outbox rows and clears non-key terminal metadata; cascades remove dedupe keys on parent deletion. Document and reconcile this lifecycle with migration 002 before any write. The 004 comment says 720-hour cleanup is not approved, although Trent approved 30-day ordinary-record cleanup; reconcile implementation and wording, without expanding the approval to sending/uncertain records.

Three disposable, local-only PostgreSQL migration/security suites passed. A synthetic rollback probe confirmed that a forced migration-003 error rolls back orphan deletion and schema changes; a successful run deleted two orphan examples and retained a valid compacted terminal example. These do not prove a live migration safe. No hosted migration was run. Earlier attempts to upload local commit 21a2151 failed. Publication of its tested files is being retried via the GitHub interface; verify the candidate branch tip and file contents independently. DO NOT DEPLOY until publication and remaining gates are verified.


### 18 Dec 2026: staging configuration, proxy and retention review

Read-only hosted checks: Render staging is still on 15324d6, separate staging Supabase URL confirmed publicly, but the service-role key's project scope is not independently verified. Staging Redis exists (free Upstash) but its REST token and actual Render connectivity were not verified, and required environment variables are absent. Cloudflare dashboard requires sign-in; Turnstile keys and trusted client-IP ingress remain unverified. VAPID public key is absent from the staging response, and no scheduled worker was seen. No hosted settings or databases were changed.

The candidate's CF-Connecting-IP trust previously lacked an explicit verified TCP peer check. Local changes require trusted proxy CIDRs, reject collectively wildcard address families, and canonicalize IPv4-mapped addresses. The local suite passed 98 tests including new proxy tests. The deployed ingress path is unverified; do not guess trusted CIDRs or enable username sign-in until verified.

An experimental local migration alternative preserves dedupe tombstones even after parent deletion; independent review found this conflicts with the previously described erase-on-parent-delete policy and could retain sensitive identifiers indefinitely for uncertain sends. Do not integrate or deploy that alternative without reconciling the privacy/product policy. Staging migration history/ledger, safe deletion behavior, cleanup and rollback remain release blockers. No hosted migration was performed. DO NOT DEPLOY.


## 18 December 2026: reminder migration safety follow-up
- Origin: the prior migration approach risked keeping task and subscription identifiers after parent deletion; an independent review also found that separate migrations could leave cascade foreign keys absent if the second migration failed.
- Local changes: commits 077c4cfe84e43c0b8a45ee4ac9b71fc5b28a67ef and a4c3068d86a037ed0ae256fb56b2188f158ec1f2 keep the two parent-delete cascades during migration 002 and require their validated baseline definitions. Migration 003 uses an explicit transaction and parent/outbox locks, and refuses unresolved sending/uncertain orphan records rather than deleting them silently. Ordinary orphans are removed only under the stated parent-delete policy. The test fixture that creates orphans deliberately simulates a divergent schema.
- Evidence: the revised candidate passed 98 Python tests, disposable PostgreSQL send-fence and migration integration tests including failed preflight rollback, missing and non-cascade FK rejection, lock serialization, orphan handling, age/cleanup and concurrent edit/revocation cases; git diff --check passed. An independent review considers it an isolated local candidate only. These checks do not establish hosted schema or device delivery.
- Remaining migration risks: independently tighten and test FK definition validation, including update action, match type, referenced columns and deferrability; reconcile the hosted migration ledger and schema, owners, grants and RLS; establish an authorized impact and rollback plan. Drain workers and provider calls before migration; a parent can be deleted after a worker has been authorized to send, and deletion cannot retract that external call. Sending/uncertain rows may persist while their parents exist; the 30-day ordinary-record cleanup does not authorize expiring those rows. A policy for unresolved outcomes remains to be agreed. Restoring deleted data after a committed cleanup requires an appropriate backup and plan.
- Status: DO NOT DEPLOY. The safety changes were locally committed and tested; no hosted database, service setting or deployment was changed. Staging and production readiness remain unverified.


### 18 Dec 2026: published migration candidate and staging read-only follow-up

- Origin: continued migration-safety review against the published candidate. GitHub branch baseline is 7057bf9; its tree matches local working-tree content, but local HEAD 0d72be1 has a different parent/history. The published baseline is not the latest local hardening.
- Staging inspection (09:53 Africa/Kampala, read-only): project ref mzhlzendorkjpwmvqvxg; outbox count was 0 at that instant. RLS and cascading foreign keys were observed. No application migration ledger was established; absence of evidence is not proof that no ledger exists. No candidate-to-hosted-schema compatibility was proved. No staging writes were made.
- Local candidate: unmerged commit e0a69ef hardens foreign-key tests; 98 Python tests passed locally. These results are not published evidence and do not establish hosted compatibility. A separate review notes an owner-allowlist gap. Playwright E2E timed out. The intended test order/chronology has not been proven. Do not imply later work or tests passed.
- Unresolved migration hazards: parent-delete cascades can delete in-flight send records; migration 003 cleanup is irreversible once committed absent suitable recovery; rollback versus point-in-time recovery (PITR) and restore procedures are unresolved; lock acquisition behavior versus lock duration/impact has not been established; and the test-order chronology gap remains open. The retention SLA for sending/uncertain outcomes is unresolved, and there is no automatic retry. A 30-day ordinary-record cleanup approval does not authorize expiring unresolved sending/uncertain records.
- Required before any release: establish the actual hosted migration history/schema and prove candidate compatibility; close the owner-allowlist and test-order questions; agree retention and recovery policy; validate lock impact; drain old workers and in-flight provider calls; and pass the real hosted release gates. These are open, not completed.
- Status: DO NOT DEPLOY. No staging writes or deployment were performed. Production remains unchanged.

### Follow-up: chronological disposable replay
- Local, unpublished commit `90f9b313e233e3a7e7ec81b8ac421f233f5ee937` adds an isolated fresh-database rehearsal of all eight checked-in migrations in timestamp order; it passed on 18 December. Its local synthetic ledger is not proof of Supabase runner/ledger behavior or hosted compatibility. The earlier send-fence integration scenario is nonchronological and does not establish ordered replay.
- Both local commits `e0a69ef` and `90f9b31` remain unpublished and require review. In particular, the FK owner's denylist does not exclude an unrelated BYPASSRLS owner; do not treat its trust boundary as verified. Browser username E2E timed out; hosted flows remain unverified. **DO NOT DEPLOY.**

### Follow-up: owner trust boundary
- Local unpublished commit `eaf73bf11b6bcb0d386ec03ae7416030720b233b`, on top of local `e0a69ef`, replaces the denylist with a postgres-only owner allowlist and rejects non-superuser roles with direct or indirect membership in that owner. It covers migration 001 function owner and the common table owner in 002/003. Local disposable owner and migration integration tests and 98 Python tests passed; independent review found no low-privilege bypass but confirmed role checks are point-in-time and can reject restricted memberships.
- The separate Supabase project labeled `steady-tasks-staging` (ref `mzhlzendorkjpwmvqvxg`) was queried using catalog-only SELECTs at 10:10 Kampala. Its branch selector said `main — PRODUCTION`: Supabase uses that label for the project base branch and it does not alone establish the user-facing production project. The inspected object owners were `postgres`, with BYPASSRLS and without superuser. The query listed roles granted TO postgres, not roles that can assume postgres; that reverse/transitive membership is unverified. No writes or user rows. Explicit target isolation and compatibility must be established before any hosted action.
- The PostgreSQL 001 forward-migration test remains blocked because its pinned historical baseline is unavailable. Chronological rehearsal predates `eaf73bf`; rerun it on the combined candidate. Local fix is NOT published; real migration runner, staging compatibility and other release gates remain unverified. **DO NOT DEPLOY.**
## 18 December: migration and recovery follow-up
- Staging catalog: relevant owners are postgres; no other non-superuser role has direct or indirect membership in postgres. This is point-in-time evidence, not release approval.
- - Staging has existing application objects but no migration ledger. Do not blindly replay or repair migration history. The Free plan shows no project backups; no consistent backup and successful restore has been verified.
  - - Local candidate 4c4855e includes the owner fix and reproducible forward and chronological tests. Forward, chronological, security-role and send-fence SQL tests passed in disposable PostgreSQL. The historical blob was recovered locally, but its remote provenance is unverified. The chronological ledger is synthetic. The candidate has not been published.
    - - Privacy remains blocked: parent deletion can race an already-started provider call. Uncertain-send retention has no approved bounded policy; ordinary record retention does not cover it. Do not silently retry or retain identifiers indefinitely.
      - - Staging still runs 15324d6. Service-role key scope, Redis connectivity, VAPID, scheduled worker, real-device and account-isolation checks remain open. No hosted database changes, migration or deployment were made. DO NOT DEPLOY.


## 18 December 2026: isolated upload and permission correction
- Origin: the seven-file candidate upload to `work/steady-owner-chronology-20261218` initially left the chronological migration rehearsal script at mode 100644 in commit `e274804`.
- Resolution and evidence: after GitHub CLI authorization, mode-only commit `d183cc4` restored 100755. A fresh fetch showed its complete Git tree exactly matched local candidate `909fc67` (tree `7b8226be39bed2689f5d8a87ae489af727aa7e0c`).
- Status: upload permissions resolved; release remains BLOCKED / DO NOT DEPLOY. Staging runs old commit `15324d6`; Redis and VAPID configuration, verified backup and restore, migration ledger reconciliation, hosted security checks, real sign-in and push delivery remain open. Uncertain-send retention and deletion race policy also remain open. No hosted migration or deployment was performed.
- Closure tests: verify required staging dependencies and isolated credentials; restore a verified backup, reconcile migrations without blind replay, check worker draining and hosted roles, and test real account isolation, sign-in and phone push before release.
