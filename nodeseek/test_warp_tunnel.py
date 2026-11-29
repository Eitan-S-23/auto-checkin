"""Exercise tunnel recovery without registering accounts or opening connections."""

import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import warp_tunnel as warp


PROFILE = (
    "[Interface]\nPrivateKey = private-test-value\nAddress = 172.16.0.2/32\n"
    "DNS = 1.1.1.1\n\n[Peer]\nPublicKey = public-test-value\n"
    "Endpoint = engage.cloudflareclient.com:2408\nPersistentKeepalive = 25\n"
)


class TunnelRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runtime = Path(directory.name)
        (self.runtime / "wgcf-profile.conf").write_text(PROFILE)
        self.processes = []
        self.events = []

    def launch(self, *args, **kwargs):
        process = mock.Mock(pid=1000 + len(self.processes))
        process.poll.return_value = None
        process.wait.side_effect = lambda **kw: self.events.append(("stopped", process.pid))
        self.processes.append(process)
        active = (self.runtime / "wgcf-active.conf").read_text()
        self.events.append(("start", int(warp.ENDPOINT.search(active)[3])))
        return process

    def run_tunnel(self, **kwargs):
        with mock.patch.object(warp.subprocess, "Popen", side_effect=self.launch), \
                mock.patch.object(warp.time, "sleep"), contextlib.redirect_stdout(io.StringIO()) as output:
            result = warp.start_tunnel(self.runtime, **kwargs)
        self.assertNotIn("private-test-value", output.getvalue())
        return result, output.getvalue()

    def test_failed_default_route_reconnects_before_checkin_is_allowed(self):
        responses = [(False, "curl exit 28")] * 6 + [(True, "warp=on/plus")]
        with mock.patch.object(warp, "probe", side_effect=responses):
            result, output = self.run_tunnel()
        self.assertTrue(result)
        self.assertEqual(self.events, [("start", 2408), ("stopped", 1000), ("start", 500)])
        self.processes[0].terminate.assert_called_once()
        self.processes[1].terminate.assert_not_called()
        self.assertEqual((self.runtime / "wireproxy.pid").read_text(), "1001\n")
        active = self.runtime / "wgcf-active.conf"
        self.assertEqual(active.read_text(), PROFILE.replace(":2408", ":500"))
        self.assertEqual(active.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.runtime / "wgcf-profile.conf").read_text(), PROFILE)
        self.assertIn("proxy verified", output)

    def test_total_outage_is_bounded_and_leaves_no_owned_process_or_pid(self):
        with mock.patch.object(warp, "probe", return_value=(False, "curl exit 28")) as probe:
            result, output = self.run_tunnel()
        self.assertFalse(result)
        self.assertEqual(probe.call_count, 24)
        self.assertEqual([value for kind, value in self.events if kind == "start"],
                         [2408, 500, 1701, 4500])
        self.assertFalse((self.runtime / "wireproxy.pid").exists())
        for process in self.processes:
            process.terminate.assert_called_once()
            process.wait.assert_called_once()
        self.assertNotIn("proxy verified", output)
        self.assertIn("All WARP connection attempts failed", output)

    def test_domain_probe_failure_can_recover_through_ip_trace(self):
        with mock.patch.object(warp, "probe", side_effect=[
            (False, "curl exit 97"), (True, "warp=on/plus"),
        ]) as probe:
            result, _ = self.run_tunnel()
        self.assertTrue(result)
        self.assertEqual(probe.call_args_list, [mock.call(url) for url in warp.TRACE_URLS])
        self.assertEqual(len(self.processes), 1)

    def test_dead_proxy_is_replaced(self):
        launch = self.launch

        def first_process_exits(*args, **kwargs):
            process = launch(*args, **kwargs)
            if len(self.processes) == 1:
                process.poll.return_value = 1
            return process

        self.launch = first_process_exits
        with mock.patch.object(warp, "probe", return_value=(True, "warp=on/plus")) as probe:
            result, _ = self.run_tunnel()
        self.assertTrue(result)
        self.assertEqual(probe.call_count, 1)
        self.assertEqual(len(self.processes), 2)
        self.processes[0].terminate.assert_not_called()
        self.processes[0].wait.assert_called_once()

    def test_probe_exception_still_stops_our_process(self):
        with mock.patch.object(warp, "probe", side_effect=OSError("private-test-value")):
            with self.assertRaises(OSError):
                self.run_tunnel()
        self.processes[0].terminate.assert_called_once()
        self.assertFalse((self.runtime / "wireproxy.pid").exists())

    def test_invalid_endpoint_does_not_launch_a_proxy(self):
        for profile in (PROFILE.replace(":2408", ":65536"),
                        PROFILE.replace("Endpoint", "MissingEndpoint"),
                        PROFILE + "\nEndpoint = another.example:2408\n"):
            (self.runtime / "wgcf-profile.conf").write_text(profile)
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                self.run_tunnel()
        self.assertEqual(self.processes, [])

    def test_ipv6_endpoint_keeps_its_host_and_private_key_on_retry(self):
        profile = PROFILE.replace("engage.cloudflareclient.com", "[2606:4700:d0::1]")
        (self.runtime / "wgcf-profile.conf").write_text(profile)
        with mock.patch.object(warp, "probe", return_value=(True, "warp=on/plus")):
            self.run_tunnel(ports=(4500,))
        self.assertEqual((self.runtime / "wgcf-active.conf").read_text(),
                         profile.replace(":2408", ":4500"))


class ProbeAndCleanupTests(unittest.TestCase):
    def test_only_successful_authenticated_warp_trace_is_accepted(self):
        for code, body, expected in (
            (0, "warp=on\n", True), (0, "ip=192.0.2.1\r\nwarp=plus\r\n", True),
            (0, "warp=off\n", False), (0, "<html>error</html>", False),
            (0, "not-warp=on\n", False), (28, "warp=on\n", False),
        ):
            result = subprocess.CompletedProcess([], code, body)
            with self.subTest(code=code, body=body), \
                    mock.patch.object(warp.subprocess, "run", return_value=result) as run:
                ready, reason = warp.probe(warp.TRACE_URLS[0])
            self.assertEqual(ready, expected)
            args = run.call_args.args[0]
            self.assertEqual(args[args.index("--proxy") + 1], "socks5h://127.0.0.1:40000")
            self.assertEqual(args[args.index("--noproxy") + 1], "")
            self.assertNotIn("192.0.2.1", reason)

    def test_hung_probe_is_a_retryable_failure(self):
        with mock.patch.object(warp.subprocess, "run", side_effect=subprocess.TimeoutExpired("curl", 12)):
            self.assertEqual(warp.probe(warp.TRACE_URLS[0]), (False, "probe timed out"))

    def test_unresponsive_owned_process_is_killed_before_reconnect(self):
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("wireproxy", 3), 0]
        warp.stop(process)
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)

    def test_unexpected_errors_do_not_publish_private_data(self):
        with mock.patch.object(warp, "start_tunnel", side_effect=ValueError("private-test-value")), \
                mock.patch.object(warp.os, "umask"), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(warp.main(), 1)
        self.assertIn("ValueError", output.getvalue())
        self.assertNotIn("private-test-value", output.getvalue())


if __name__ == "__main__":
    unittest.main()
