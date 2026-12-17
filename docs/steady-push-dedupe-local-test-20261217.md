# Steady Tasks ST-13: local mitigation

17 December: A separate local copy uses a database send fence to park uncertain sends without retrying. This may miss reminders. A forward migration retains dedupe rows instead of requeueing after 30/90 days; it keeps task/subscription UUIDs even after deletion and needs privacy and retention review.

Offline: 70 Python tests passed; disposable PostgreSQL retention, fence, grants and schema-drift tests passed; actual worker with real local SQL and a simulated provider passed lost acknowledgement, crash, failure, lost begin and expired lease scenarios. No real push was sent.

Open: legacy workers bypass the fence, so stop and drain all before migration. Verify staging isolation, security and grants, operational handling of uncertain jobs, and retention policy before any staging. Delivery is not proven exactly once. Production untouched. Patch not uploaded due to tool error; attached in chat. Prior timeout patch is a prerequisite. See steady-issues-part-3.md for investigation.