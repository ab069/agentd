"""Unit tests for the zero-dependency 5-field cron parser."""

from __future__ import annotations

import unittest
from datetime import datetime

from agentd.cron import CronSchedule


class TestCronSchedule(unittest.TestCase):
    def test_step_and_range_matching(self) -> None:
        sched = CronSchedule.parse("*/15 9-17 * * 1-5")
        # Wednesday 2026-12-16 09:30 -> matches
        self.assertTrue(sched.matches(datetime(2026, 12, 16, 9, 30)))
        # Wednesday 2026-12-16 09:31 -> minute mismatch
        self.assertFalse(sched.matches(datetime(2026, 12, 16, 9, 31)))
        # Sunday 2026-12-20 10:00 -> weekday mismatch
        self.assertFalse(sched.matches(datetime(2026, 12, 20, 10, 0)))

    def test_aliases(self) -> None:
        hourly = CronSchedule.parse("@hourly")
        self.assertTrue(hourly.matches(datetime(2026, 12, 16, 14, 0)))
        self.assertFalse(hourly.matches(datetime(2026, 12, 16, 14, 5)))

        daily = CronSchedule.parse("@daily")
        self.assertTrue(daily.matches(datetime(2026, 12, 16, 0, 0)))
        self.assertFalse(daily.matches(datetime(2026, 12, 16, 1, 0)))

    def test_invalid_cron_raises(self) -> None:
        with self.assertRaises(ValueError):
            CronSchedule.parse("0 0 *")
        with self.assertRaises(ValueError):
            CronSchedule.parse("61 * * * *")


if __name__ == "__main__":
    unittest.main()
