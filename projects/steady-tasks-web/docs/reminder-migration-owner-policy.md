# Reminder migration owner policy

The 202612170001–003 reminder migrations fail closed unless the function owner
(001) and the common owner of `public.tasks`, `public.reminder_push_subscriptions`,
and `public.reminder_outbox` (002/003) is exactly the PostgreSQL role named
`postgres`. PostgreSQL superusers and table/function owners have designed
privilege and RLS bypass behavior; `postgres` is intentionally accepted rather
than rejected merely for being a superuser. An alias, `service_role`, ordinary
custom role, or differently named `BYPASSRLS` role is not accepted.

The checks also reject any non-superuser role that has direct or inherited
membership/`SET ROLE` capability to assume the allowlisted owner. Superusers
are excluded from that membership scan because they already possess unrestricted
cluster authority and are trusted migration operators, not application roles.

This allowlist is a compatibility assumption, not verified staging evidence.
No hosted database is queried or changed by the local tests. Before deployment,
confirm the owner names and relevant role memberships on staging. If they differ,
stop and review rather than broadening the allowlist based only on a role name;
only a role supported by explicit staging evidence should be added.
