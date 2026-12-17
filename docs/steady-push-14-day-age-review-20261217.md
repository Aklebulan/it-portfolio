# Steady Tasks: 14-day reminder candidate

## Chronology, 17 December 2026

1. Trent chose a 14-day maximum reminder age. The cutoff is inclusive; reminders strictly older than 14 days are not eligible for a new send.
2. A separate local candidate implements the cutoff and cleanup after 30 days from the scheduled deadline. The 30-day period was initially proposed. Sending and uncertain rows remain until resolved or their parent is deleted.
3. Independent review identified safety and scheduling gaps. Local changes added stricter migration preflight and grant checks, a downgrade guard, locks at the send authorization fence, and a bounded cleanup batch per worker run.
4. Verification in a disposable local PostgreSQL database passed, including migration sequence, cleanup, concurrent task edits and subscription revocation, and downgrade tests. The full local Python suite passed 75 tests. A deliberate predecessor-source-mutation rejection test is still needed.
5. Trent confirmed the 30-day cleanup period for ordinary reminder records, measured from their scheduled time. This is policy approval, not authorization to deploy. Sending and uncertain records are retained until resolved or their parent is deleted.

## Status and release blockers

The code changes remain local and are not published by this document. No hosted migration, production deployment or real notification was made. Separate staging database and account isolation, hosted schema and privileges, real-device notifications, legacy-worker drain, rollback, and operational cleanup cadence and monitoring still require verification or approval. A successful send fence is the authorization point; later changes can race an already-authorized provider request. There is no exactly-once guarantee.