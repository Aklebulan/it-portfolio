from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
AGE = (ROOT / "supabase/migrations/202612170004_reminder_age_limit_and_cleanup.sql").read_text()
PREDECESSOR = (ROOT / "supabase/migrations/202612170002_reminder_delivery_send_fence.sql").read_text()


class ReminderAge14MigrationContracts(unittest.TestCase):
    def test_age_migration_fingerprints_audited_predecessor_sources(self):
        self.assertIn("md5(prosrc)", AGE)
        self.assertIn("pre-004 reminder RPC source differs", AGE)
        self.assertIn("reminder RPC owners differ from expected migration owner", AGE)

    def test_cleanup_fails_closed_on_existing_routine_and_is_bounded(self):
        self.assertIn("cleanup RPC already exists", AGE)
        self.assertIn("create function public.cleanup_expired_reminder_deliveries", AGE)
        self.assertNotIn("create or replace function public.cleanup_expired_reminder_deliveries", AGE.lower())
        self.assertIn("p_limit>500", AGE)
        self.assertIn("a.grantee not in (p.proowner,'service_role'::regrole::oid)", AGE)

    def test_predecessor_reapplication_is_blocked_after_age_migration(self):
        self.assertIn("age-limit migration 004 is present", PREDECESSOR)

    def test_enqueue_and_send_fence_share_exact_age_predicate(self):
        self.assertIn("public.reminder_deadline_within_age(t.deadline,v_checked_at)", AGE)
        self.assertIn("public.reminder_deadline_within_age(v_deadline,v_checked_at)", AGE)
        self.assertIn("v_checked_at:=clock_timestamp()", AGE)

    def test_age_and_cleanup_thresholds_are_fixed_elapsed_hours(self):
        self.assertIn("p_deadline>=p_checked_at-interval '336 hours'", AGE)
        self.assertIn("t.deadline>=v_checked_at-interval '336 hours'", AGE)
        self.assertIn("v_cutoff timestamptz:=clock_timestamp()-interval '720 hours'", AGE)
        self.assertEqual(AGE.count("scheduled_deadline<v_cutoff"), 2)
        self.assertNotIn("interval '14 days'", AGE)
        self.assertNotIn("interval '30 days'", AGE)

    def test_all_age_sensitive_rpcs_and_cleanup_keep_the_contract(self):
        for name in ("enqueue_due_reminders", "claim_reminder_jobs", "prepare_reminder_delivery",
                     "begin_reminder_delivery", "fail_reminder_delivery"):
            start = AGE.index(f"create or replace function public.{name}")
            end = AGE.index("end $$;", start)
            body = AGE[start:end]
            self.assertIn("reminder_deadline_within_age", body, name)
        self.assertIn("scheduled_deadline<v_cutoff", AGE)
        self.assertIn("t.deadline>=v_checked_at-interval '336 hours'", AGE)

    def test_disposable_database_suite_covers_dst_exact_boundaries(self):
        sql = (ROOT / "tests/reminder_age_limit_integration.sql").read_text()
        self.assertIn("America/New_York", sql)
        self.assertIn("v_fall_boundary:=v_fall_anchor-interval '336 hours'", sql)
        self.assertIn("v_spring_boundary:=v_spring_anchor-interval '336 hours'", sql)
        self.assertIn("v_cleanup_boundary:=v_cleanup_anchor-interval '720 hours'", sql)
        self.assertIn("older than 720h", sql)
        self.assertIn("younger than 720h", sql)


if __name__ == "__main__":
    unittest.main()
