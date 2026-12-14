from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = (ROOT / 'supabase/migrations/202612140002_phone_web_push.sql').read_text()
PUSH_SETTINGS = (ROOT / 'static/push-settings.js').read_text()
SERVICE_WORKER = (ROOT / 'static/service-worker.js').read_text()


class ExistingPushFixRegressionTests(unittest.TestCase):
    def test_push_notifications_do_not_share_a_replacement_tag(self):
        options = SERVICE_WORKER.split('showNotification(title, {', 1)[1].split('}));', 1)[0]
        self.assertNotIn('tag:', options)

    def test_expired_leases_are_reclaimed_but_stale_tokens_cannot_deliver(self):
        claim = MIGRATION.split('create or replace function public.claim_reminder_jobs', 1)[1].split('$$;', 1)[0]
        prepare = MIGRATION.split('create or replace function public.prepare_reminder_delivery', 1)[1].split('$$;', 1)[0]
        finish = MIGRATION.split('create or replace function public.finish_reminder_delivery', 1)[1].split('$$;', 1)[0]
        fail = MIGRATION.split('create or replace function public.fail_reminder_delivery', 1)[1].split('$$;', 1)[0]
        self.assertIn("q.state='leased' and q.lease_expires_at<=now()", claim)
        self.assertIn('lease_expires_at>now()', prepare)
        self.assertIn('lease_expires_at>now()', finish)
        self.assertIn('lease_expires_at>now()', fail)

    def test_opt_out_is_account_scoped_and_requires_true_before_unsubscribe(self):
        revoke = MIGRATION.split('create or replace function public.revoke_reminder_push_subscription', 1)[1].split('$$;', 1)[0]
        self.assertIn('endpoint=p_endpoint and user_id=v_user;', revoke)
        self.assertIn('coalesce(revoked_at,now())', revoke)
        self.assertNotIn('and revoked_at is null', revoke)
        self.assertIn('return v_count=1', revoke)
        check = PUSH_SETTINGS.index('if (revoked !== true)')
        unsubscribe = PUSH_SETTINGS.index('subscription.unsubscribe()', check)
        self.assertLess(check, unsubscribe)


if __name__ == '__main__':
    unittest.main()
