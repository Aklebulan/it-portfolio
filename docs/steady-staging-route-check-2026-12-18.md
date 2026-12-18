# Staging route check: 18 December 2026

- Origin: Trent requested the quickest safe route to staging rather than continuing database tooling without a clear link to release.
- Docker was reported working with root access. The staging dump was reported readable and checksummed, but restoration has not succeeded.
- The Supabase dashboard showed both free slots in use and explicitly blocked creation of another Free project. Neither existing project was paused or reset.
- Render staging was on branch staging/steady-tasks-20261214 and deployed commit 15324d6. A staging branch push can auto-deploy.
- Isolated testing of GitHub work/steady-owner-chronology-20261218 commit 1f49f55124b23cf4b8cb3996a6eb846688489cf5: 78 selected Python tests and 10 deterministic frontend VM tests passed. These are local/mock results, not hosted sign-in, full browser or real-device push verification.
- Status: BLOCKED pending safe staging recovery/data decision, migration reconciliation and hosted configuration/tests. No hosted changes or deployment were made during this check. Production backup and migration remain separate release gates.

## Data preservation decision and follow-up
- Trent explicitly chose to keep existing staging test data. Do not reset, delete, pause or run potentially destructive migrations as a shortcut. The staging dump is not yet restore-verified.
- A forward migration test was run successfully on an isolated temporary local PostgreSQL cluster with a historical fixture, negative and positive controls, repeat execution and unknown-function rejection. This does not prove the full migration chain or hosted behavior.
- The local Docker route may permit a closer restore rehearsal using Supabase Postgres; the specific image and archive restore have not yet been tested together. Vault secrets and hosted Supabase recovery require separate verification.
