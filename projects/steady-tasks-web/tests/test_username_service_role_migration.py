import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "supabase/migrations/202612180001_account_usernames_service_role_select.sql"


class UsernameServiceRoleMigrationTests(unittest.TestCase):
    def test_service_role_gets_only_select_on_username_mapping(self):
        sql = MIGRATION.read_text()
        # Ignore comments so the contract checks executable statements only.
        executable = re.sub(r"--[^\n]*", "", sql).strip().lower()
        statements = [re.sub(r"\s+", " ", stmt).strip() for stmt in executable.split(";") if stmt.strip()]

        self.assertEqual(statements, [
            "revoke all privileges on table public.account_usernames from service_role",
            "grant select on table public.account_usernames to service_role",
        ])
        self.assertNotIn("tasks", executable)
        self.assertNotIn("authenticated", executable)
        self.assertNotIn("anon", executable)


if __name__ == "__main__":
    unittest.main()
