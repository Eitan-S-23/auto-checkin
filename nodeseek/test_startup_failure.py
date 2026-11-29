"""Prerequisite failures must notify once, while verification stays silent."""

import os
import unittest
from unittest import mock

import startup_failure


class StartupFailureTests(unittest.TestCase):
    def invoke(self, **overrides):
        env = {
            "NS_RUN_OUTCOME": "skipped", "NS_WARP_OUTCOME": "failure",
            "NS_REGRESSION_OUTCOME": "success", "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_RUN_ID": "123", **overrides,
        }
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(startup_failure.notify, "send", return_value={"test": "sent"}) as send:
            code = startup_failure.main()
        return code, send

    def test_warp_failure_notifies_existing_site_channels_with_run_link(self):
        code, send = self.invoke()
        self.assertEqual(code, 0)
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs, {"scope": "NODESEEK"})
        title, body = send.call_args.args
        self.assertIn("未执行", title)
        self.assertIn("WARP", body)
        self.assertIn("https://github.com/owner/repo/actions/runs/123", body)

    def test_regression_failure_is_not_mislabeled_as_proxy_failure(self):
        _, send = self.invoke(NS_WARP_OUTCOME="skipped", NS_REGRESSION_OUTCOME="failure")
        self.assertIn("回归检查失败", send.call_args.args[1])
        self.assertNotIn("WARP", send.call_args.args[1])

    def test_verification_and_linuxsb_only_never_notify(self):
        for key in ("NS_VERIFY_ONLY", "LINUXSB_ONLY"):
            for value in ("true", "TRUE", "1"):
                with self.subTest(key=key, value=value):
                    code, send = self.invoke(**{key: value})
                    self.assertEqual(code, 0)
                    send.assert_not_called()

    def test_started_script_does_not_get_a_duplicate_startup_notification(self):
        for outcome in ("success", "failure", "cancelled", ""):
            with self.subTest(outcome=outcome):
                _, send = self.invoke(NS_RUN_OUTCOME=outcome)
                send.assert_not_called()

    def test_notification_failure_is_not_reported_as_success(self):
        with mock.patch.dict(os.environ, {"NS_RUN_OUTCOME": "skipped"}, clear=True), \
                mock.patch.object(startup_failure.notify, "send", return_value={"test": "失败: Timeout"}):
            self.assertEqual(startup_failure.main(), 1)


if __name__ == "__main__":
    unittest.main()
