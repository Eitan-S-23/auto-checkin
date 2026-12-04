"""Railgun recovery shares the mailbox protocol without replaying unknown POSTs."""
import json
import os
import unittest
from unittest import mock

import test_checkin
from glados_auth import EmailRecovery, MailSettings

checkin = test_checkin.checkin


class RailgunRecoveryTestCase(unittest.TestCase):
    response = test_checkin.RequestRetryTestCase.response

    def setUp(self):
        test_checkin.RequestRetryTestCase.setUp(self)
        self.panel = checkin.PANELS[1]
        self.account = {"email": "alice@example.net", "cookie": self.cookie}
        self.store = mock.Mock()
        self.store.get.return_value = {}
        self.settings = MailSettings("relay@qq.com", "private-mail-auth", "unused-key", provider="qq")
        self.recovery = EmailRecovery(self.settings, self.store)
        self.inbox = mock.MagicMock()
        self.inbox.__enter__.return_value.wait_for_code.return_value = "001234567"
        patcher = mock.patch("glados_auth.ImapInbox", return_value=self.inbox)
        self.mail = patcher.start()
        self.addCleanup(patcher.stop)
        self.valid = self.response(data={"code": 0, "data": {"email": "alice@example.net", "leftDays": 10, "traffic": 0}})
        self.points = self.response(data={"code": 0, "points": 8})
        self.signed_in = self.response(data={"code": 0}, headers={"Set-Cookie":
            "gld:sess=railgun-fresh; Path=/, gld:sess.sig=railgun-fresh-signature; Path=/"})
        self.reward = self.response(data={"code": 0, "message": "Checkin! Got 1 Points (Free account - upgrade for more!)"})

    def run_account(self):
        return checkin.process_account(self.panel, self.account, recovery=self.recovery, store=self.store)

    def test_valid_cookie_reused_without_opening_mailbox_or_login_requests(self):
        self.session.get.side_effect = [self.valid, self.valid, self.points]
        self.session.post.return_value = self.reward
        result = self.run_account()
        self.assertTrue(result.success)
        self.assertEqual(result.checkin_outcome.category, "free_reward")
        self.mail.assert_not_called()
        self.session.post.assert_called_once()
        self.assertEqual(self.session.post.call_args.args[0], "https://railgun.info/api/user/checkin")
        self.assertEqual(self.session.post.call_args.kwargs["json"], {"token": "railgun.info"})

    def test_expired_cookie_uses_shared_qq_recovery_and_site_specific_payload(self):
        self.session.get.side_effect = [self.response(data={"code": -2}), self.valid, self.valid, self.points]
        self.session.post.side_effect = [self.response(data={"code": 0}), self.signed_in, self.reward]
        result = self.run_account()
        self.assertTrue(result.success)
        self.mail.assert_called_once_with(self.settings)
        calls = self.session.post.call_args_list
        self.assertEqual([call.args[0] for call in calls], ["https://railgun.info" + path for path in
            ("/api/authorization", "/api/login", "/api/user/checkin")])
        self.assertEqual(calls[0].kwargs["json"], {"address": "alice@example.net", "site": "railgun.info"})
        self.assertEqual(calls[1].kwargs["json"], {"method": "email", "site": "railgun.info",
            "email": "alice@example.net", "mailcode": "001234567"})
        self.assertIn("railgun-fresh", calls[2].kwargs["headers"]["Cookie"])
        self.store.remove.assert_called_once_with("alice@example.net", "https://railgun.info")
        self.assertEqual(self.store.put.call_args.args[1], "https://railgun.info")
        for secret in ("001234567", "railgun-fresh", "private-mail-auth"):
            self.assertNotIn(secret, str(self.print.call_args_list))

    def test_empty_cookie_can_establish_a_session_once(self):
        self.account["cookie"] = ""
        self.session.get.side_effect = [self.valid, self.valid, self.points]
        self.session.post.side_effect = [self.response(data={"code": 0}), self.signed_in, self.reward]
        self.assertTrue(self.run_account().success)
        self.mail.assert_called_once()

    def test_device_rejection_recovers_once_then_stops_on_second_rejection(self):
        denied = self.response(data={"code": 4, "reason": "device-mismatch"})
        self.session.get.side_effect = [self.valid, self.valid]
        self.session.post.side_effect = [denied, self.response(data={"code": 0}), self.signed_in, denied]
        result = self.run_account()
        self.assertFalse(result.success)
        self.assertIn("不再次发送", result.message)
        self.mail.assert_called_once()
        self.assertEqual(self.session.post.call_count, 4)

    def test_initial_login_is_not_repeated_if_checkin_rejects_it(self):
        self.session.get.side_effect = [self.response(data={"code": -2}), self.valid]
        self.session.post.side_effect = [self.response(data={"code": 0}), self.signed_in,
                                       self.response(data={"code": 4})]
        self.assertFalse(self.run_account().success)
        self.mail.assert_called_once()
        self.assertEqual(self.session.post.call_count, 3)

    def test_unknown_submission_and_turnstile_do_not_replay_or_send_email(self):
        for response in (self.response(503), self.response(403), self.response(data={"code": 5, "reason": "turnstile"})):
            with self.subTest(status=response.status_code):
                self.session.reset_mock()
                self.session.get.side_effect = [self.valid]
                self.session.post.side_effect = None
                self.session.post.return_value = response
                self.assertFalse(self.run_account().success)
                self.session.post.assert_called_once()
                self.mail.assert_not_called()
                self.sleep.assert_not_called()

    def test_identity_mismatch_stops_before_checkin_or_email(self):
        self.session.get.return_value = self.response(data={"code": 0, "data": {"email": "other@example.net"}})
        self.assertFalse(self.run_account().success)
        self.session.post.assert_not_called()
        self.mail.assert_not_called()

    def test_normal_railgun_job_uses_existing_shared_mail_configuration(self):
        with mock.patch.dict(os.environ, {"RAILGUN_ACCOUNTS_JSON": json.dumps([self.account])}), \
                mock.patch("checkin.MailSettings.from_environment", return_value=self.settings) as settings, \
                mock.patch("checkin.CookieStore", return_value=self.store), \
                mock.patch("checkin.collect_accounts", return_value="collected") as collect, \
                mock.patch("checkin.NativeBrowser") as browser:
            self.assertEqual(checkin.checkin_panel(self.panel), "collected")
        self.assertIsInstance(collect.call_args.kwargs["recovery"], EmailRecovery)
        self.assertIn("railgun.info", settings.call_args.kwargs["senders"])
        browser.assert_not_called()

    def test_readonly_diagnosis_never_reads_mail_settings(self):
        self.session.get.return_value = self.valid
        with mock.patch.dict(os.environ, {"RAILGUN_ACCOUNTS_JSON": json.dumps([self.account])}), \
                mock.patch("checkin.MailSettings.from_environment") as settings:
            result = checkin.checkin_panel(self.panel, diagnostic=True)
        self.assertTrue(result.success)
        settings.assert_not_called()
        self.mail.assert_not_called()
        self.session.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
