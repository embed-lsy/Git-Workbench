import os
import unittest
from unittest.mock import patch

from git_workbench.i18n import tr
from git_workbench.updates import (
    RELEASE_FEEDS, UPDATE_FEED_ENV, UpdateCheckError, UpdateInfo,
    check_for_updates, check_interval, is_check_due, is_newer,
)


class UpdateCheckTests(unittest.TestCase):
    def test_version_comparison_handles_prefix_and_padding(self):
        self.assertTrue(is_newer("v0.6.0", "0.5.0"))
        self.assertTrue(is_newer("0.5.1", "0.5"))
        self.assertFalse(is_newer("0.5.0", "0.5.0"))
        self.assertFalse(is_newer("0.4.9", "0.5.0"))
        self.assertTrue(is_newer("1.0", "0.9.9"))

    def test_check_due_follows_frequency_interval(self):
        now = 10_000_000_000.0
        self.assertEqual(check_interval("daily"), 86_400)
        self.assertEqual(check_interval("weekly"), 7 * 86_400)
        self.assertEqual(check_interval("monthly"), 30 * 86_400)
        self.assertEqual(check_interval("never"), 0)
        self.assertTrue(is_check_due(0, "daily", now))
        self.assertFalse(is_check_due(now, "daily", now))
        self.assertTrue(is_check_due(now - 86_400, "daily", now))
        self.assertFalse(is_check_due(now - 86_400, "weekly", now))
        self.assertTrue(is_check_due(now - 7 * 86_400, "weekly", now))
        self.assertFalse(is_check_due(now - 29 * 86_400, "monthly", now))
        self.assertTrue(is_check_due(now - 30 * 86_400, "monthly", now))
        self.assertFalse(is_check_due(0, "never", now))
        self.assertTrue(is_check_due(now + 10, "daily", now))

    def test_release_feed_returns_update_info(self):
        def reader(url, timeout):
            self.assertEqual(url, "https://feed.test/latest")
            self.assertEqual(timeout, 2.5)
            return {
                "tag_name": "v0.6.0",
                "html_url": "https://example.test/releases/v0.6.0",
                "body": "Release notes",
            }

        info = check_for_updates("0.5.0", feed="https://feed.test/latest", timeout=2.5, reader=reader)
        self.assertEqual(info, UpdateInfo("0.5.0", "0.6.0", True,
                                          "https://example.test/releases/v0.6.0", "Release notes"))

    def test_same_or_older_release_is_not_an_update(self):
        def reader(url, timeout):
            return {"tag_name": "v0.5.0", "html_url": "https://example.test/releases/v0.5.0"}

        info = check_for_updates("0.5.0", feed="https://feed.test/latest", reader=reader)
        self.assertFalse(info.available)
        self.assertEqual(info.latest, "0.5.0")

    def test_missing_release_falls_back_to_the_next_feed(self):
        calls = []

        def reader(url, timeout):
            calls.append(url)
            if len(calls) == 1:
                raise LookupError("release not found")
            return {"tag_name": "v0.6.0", "html_url": "https://example.test/releases/v0.6.0"}

        with patch.dict(os.environ, {UPDATE_FEED_ENV: ""}):
            info = check_for_updates("0.5.0", reader=reader)
        self.assertTrue(info.available)
        self.assertEqual(calls, list(RELEASE_FEEDS))

    def test_all_missing_feeds_report_no_published_release(self):
        def reader(url, timeout):
            raise LookupError("release not found")

        with patch.dict(os.environ, {UPDATE_FEED_ENV: ""}):
            with self.assertRaises(UpdateCheckError) as caught:
                check_for_updates("0.5.0", reader=reader)
        self.assertEqual(str(caught.exception), tr("尚未发布可用版本。"))

    def test_network_error_is_reported(self):
        def reader(url, timeout):
            raise UpdateCheckError(tr("无法连接更新服务器。"))

        with self.assertRaises(UpdateCheckError) as caught:
            check_for_updates("0.5.0", feed="https://feed.test/latest", reader=reader)
        self.assertEqual(str(caught.exception), tr("无法连接更新服务器。"))

    def test_invalid_release_payload_is_rejected(self):
        for payload in ({}, {"tag_name": "nightly"}, {"tag_name": 123}):
            with self.subTest(payload=payload):
                with self.assertRaises(UpdateCheckError):
                    check_for_updates("0.5.0", feed="https://feed.test/latest",
                                      reader=lambda url, timeout, data=payload: data)

    def test_environment_feed_overrides_built_in_feeds(self):
        seen = []

        def reader(url, timeout):
            seen.append(url)
            return {"tag_name": "v0.6.0"}

        with patch.dict(os.environ, {UPDATE_FEED_ENV: "https://mirror.test/latest"}):
            info = check_for_updates("0.5.0", reader=reader)
        self.assertEqual(seen, ["https://mirror.test/latest"])
        self.assertTrue(info.available)
        self.assertEqual(info.url, "")


if __name__ == "__main__":
    unittest.main()
