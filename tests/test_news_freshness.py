import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from scripts.news_freshness import filter_fresh_news, is_fresh_published, parse_published


class NewsFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 13, 7, 30, tzinfo=ZoneInfo("Asia/Shanghai"))

    def test_rejects_old_rfc822_news(self):
        self.assertFalse(is_fresh_published("Fri, 17 Jul 2026 07:00:00 GMT", self.now))

    def test_accepts_recent_rfc822_news(self):
        self.assertTrue(is_fresh_published("Sat, 12 Dec 2026 23:02:57 GMT", self.now))

    def test_accepts_recent_chinese_timestamp(self):
        self.assertTrue(is_fresh_published("2026-12-13 07:10:00", self.now))

    def test_rejects_missing_or_unparseable_time(self):
        self.assertIsNone(parse_published("来源时间格式未知"))
        self.assertFalse(is_fresh_published("", self.now))

    def test_rejects_far_future_timestamp(self):
        self.assertFalse(is_fresh_published("2026-12-14 09:00:00", self.now))

    def test_filter_reports_stale_and_unknown_counts(self):
        rows = [
            {"published": "Sat, 12 Dec 2026 23:02:57 GMT", "title": "recent"},
            {"published": "Fri, 17 Jul 2026 07:00:00 GMT", "title": "old"},
            {"published": "", "title": "unknown"},
        ]
        fresh, stale, unknown = filter_fresh_news(rows, "published", self.now)
        self.assertEqual([x["title"] for x in fresh], ["recent"])
        self.assertEqual(stale, 1)
        self.assertEqual(unknown, 1)


if __name__ == "__main__":
    unittest.main()
