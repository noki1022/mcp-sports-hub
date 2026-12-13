"""No real GitHub calls or notifications, including on failure paths."""
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch
import ssl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import football_jc_slot_push as push
import sports_runner_prewarm as warm
from test_sports_chain_health import source, NOW, BRANCH, H


class DeliveryTests(unittest.TestCase):
    def deliver(self, check=lambda: None):
        return push.send({"title":"test", "html":"预览"}, "dummy",
                         transport=push.football_transport(check))

    def setUp(self):
        patcher = patch("http.client.HTTPSConnection")
        self.addCleanup(patcher.stop)
        self.factory = patcher.start()
        self.conn = self.factory.return_value
        self.res = self.conn.getresponse.return_value.__enter__.return_value
        self.res.status = 200
        self.res.read.return_value = b'{"code":200,"data":"123"}'

    def test_pre_post_failure_reconnects_without_replaying_request(self):
        self.conn.connect.side_effect = [TimeoutError(), None]
        result = self.deliver()
        self.assertEqual(result["state"], "API_ACCEPTED_NOT_DEVICE_CONFIRMED")
        self.assertEqual(self.factory.call_count, 2)
        self.conn.request.assert_called_once()
        self.assertEqual(self.conn.request.call_args.args, ("POST", "/send"))

    def test_connect_exhaustion_never_sends(self):
        self.conn.connect.side_effect = TimeoutError()
        with self.assertRaises(push.PushPlusSendError) as error:
            self.deliver()
        self.assertEqual(error.exception.details["state"], "NOT_SENT")
        self.assertEqual(self.factory.call_count, 2)
        self.conn.request.assert_not_called()

    def test_certificate_failure_is_final(self):
        self.conn.connect.side_effect = ssl.SSLCertVerificationError()
        with self.assertRaises(push.PushPlusSendError):
            self.deliver()
        self.assertEqual(self.factory.call_count, 1)

    def test_unknown_outcome_never_reposts(self):
        for method in (self.conn.request, self.conn.getresponse, self.res.read):
            with self.subTest(method=method):
                self.conn.reset_mock()
                method.side_effect = TimeoutError()
                with self.assertRaises(push.PushPlusSendError) as error:
                    self.deliver()
                self.assertEqual(error.exception.details["state"], "SEND_OUTCOME_UNKNOWN")
                self.conn.request.assert_called_once()
                method.side_effect = None

    def test_bad_response_never_accepted_or_replayed(self):
        for data in [b'{}', b'{"code":500}', b'broken']:
            self.conn.reset_mock()
            self.res.read.return_value = data
            with self.assertRaises(push.PushPlusSendError):
                self.deliver()
            self.conn.request.assert_called_once()

    def test_window_rechecked_after_connect(self):
        now = datetime(2026,12,13,6,10,1,tzinfo=timezone.utc)
        with self.assertRaises(push.PushPlusSendError):
            self.deliver(lambda: push.check_daytime("1400", "20261213", now))
        self.conn.request.assert_not_called()
        with self.assertRaises(ValueError):
            push.check_daytime("1400", "20261212", now.replace(second=0))
        push.check_daytime("1400", "20261213", now.replace(second=0))

    def test_delayed_cron_never_collects_future_or_expired_slot(self):
        now = datetime(2026,12,13,6,1,30,tzinfo=timezone.utc)
        env = dict(GITHUB_EVENT_NAME="schedule", GITHUB_REF="refs/heads/main", GITHUB_RUN_ID="123")
        for hour in [4,5,13,14,15]:
            env["PREWARM_CRON"] = f"0 {hour} * * *"
            self.assertTrue(warm.gate("football", env, get=lambda *_: self.fail(), clock=lambda:now)["skip"])
        env["PREWARM_CRON"] = "0 6 * * *"
        self.assertFalse(warm.gate("football",env,get=lambda *_:{"workflow_runs":[]},clock=lambda:now)["skip"])

    def test_receipts_must_exist_and_be_parseable(self):
        runs, releases = source()
        local = H.when(next(r for r in runs if r["name"] == H.FOOTBALL)["created_at"]).astimezone(H.BJ)
        day, slot = local.strftime("%Y%m%d"), local.strftime("%H00")
        assets = next(r["assets"] for r in releases if r["tag_name"].endswith(day))
        def codes(receipt):
            audit = H.audit(runs, releases, BRANCH, NOW, football_receipts={(day,slot):receipt})
            return {i["code"] for i in audit["issues"]}
        assets.append({"name":f"football-push-{day}-{slot}.claim.json"})
        self.assertIn("FOOTBALL_CLAIM_WITHOUT_ACCEPTANCE", codes(None))
        assets.append({"name":f"football-push-{day}-{slot}.accepted.json"})
        for bad in (None, {}, {"status":"API_ACCEPTED_NOT_DEVICE_CONFIRMED",
                               "api_response":{"api_code":200, "accepted_at_utc":"invalid"}}):
            self.assertIn("FOOTBALL_ACCEPTANCE_RECEIPT_INVALID", codes(bad))
