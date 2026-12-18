-- Username sign-in needs only to resolve a normalized username to user_id.
-- Keep the service credential server-side and remove any broader table ACL
-- (including legacy TRUNCATE/REFERENCES/TRIGGER/MAINTAIN grants) before granting
-- the single required privilege. This migration is safe to rerun.
revoke all privileges on table public.account_usernames from service_role;
grant select on table public.account_usernames to service_role;
