# Staging preservation review, 19 December 2026

Status: BLOCKED. Read-only staging checks found one auth account and no rows in tasks, account_usernames, reminder_push_subscriptions or reminder_outbox. No app migration ledger was found. Counts do not prove backup completeness.

Migration 003 has two different versions: older c30d661 deletes all orphans, including unresolved sends; newer b6c833a refuses unresolved orphans but still deletes other orphans. Both compact terminal metadata on existing and future rows. The newer version takes ACCESS EXCLUSIVE table locks with a 10-second acquisition timeout. Parent cascades can delete reminder evidence.

Migration 004 defines cleanup but the candidate worker calls it each run, potentially suppressing or deleting reminders more than 720 hours after their scheduled deadline. The 14-day safeguard depends on the migration chain. The existing c30 disposable integration test passed, but expects deletions and does not prove preservation.

Proposed, not implemented or tested: refuse all orphans, preserve existing and future metadata, separate age guard from automatic cleanup, and test full-row preservation, rollback and concurrent sends. Resolve privacy and retention policies and verify complete recovery before staging changes. No production access, hosted database changes or deployment occurred during this review.