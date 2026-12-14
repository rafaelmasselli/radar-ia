"""Tests for whatsapp_watchdog.py's digest resend rules. Run from the repo root: python3 -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_spec = importlib.util.spec_from_file_location(
    "whatsapp_watchdog", Path(__file__).resolve().parent.parent / "whatsapp_watchdog.py")
watchdog = importlib.util.module_from_spec(_spec)
sys.modules["whatsapp_watchdog"] = watchdog
_spec.loader.exec_module(watchdog)

SP = ZoneInfo("America/Sao_Paulo")


def at(hour: int, minute: int = 0, day: int = 13) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=SP)


def ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def job(last_run: datetime | None, delivered: bool | None, **state) -> dict:
    fields = {"lastRunAtMs": ms(last_run) if last_run else None, **state}
    if delivered is not None:
        fields["lastDelivered"] = delivered
    return {"enabled": True, "schedule": {"kind": "cron", "expr": "0 8 * * *", "tz": "America/Sao_Paulo"},
            "state": fields, "lastDeliveryError": "cron delivery was suppressed: no_visible_result"}


def whatsapp(connected_since: datetime, **extra) -> dict:
    return {"running": True, "connected": True, "lifecycle": "ready",
            "lastConnectedAt": ms(connected_since), **extra}


class DigestSlotTest(unittest.TestCase):
    def test_daily_cron_in_the_job_timezone(self):
        now = datetime(2026, 12, 13, 15, 0, tzinfo=timezone.utc)      # 12:00 in São Paulo
        self.assertEqual(watchdog.digest_slot(job(None, None), now), at(8))

    def test_other_schedules_are_ignored(self):
        weekly = job(None, None)
        weekly["schedule"]["expr"] = "0 8 * * 1"
        self.assertIsNone(watchdog.digest_slot(weekly, at(12)))
        self.assertIsNone(watchdog.digest_slot({"schedule": {"kind": "every"}}, at(12)))


class ResendReasonTest(unittest.TestCase):
    def test_undelivered_catch_up_run_is_resent(self):
        reason = watchdog.resend_reason(job(at(12, 2), delivered=False), whatsapp(at(12, 2)), at(12, 10), {})
        self.assertIn("12:02", reason)
        self.assertIn("no_visible_result", reason)

    def test_delivered_run_is_left_alone(self):
        self.assertIsNone(watchdog.resend_reason(job(at(8), delivered=True), whatsapp(at(7)), at(9), {}))

    def test_unknown_delivery_state_is_left_alone(self):
        self.assertIsNone(watchdog.resend_reason(job(at(8), delivered=None), whatsapp(at(7)), at(9), {}))

    def test_no_run_today_waits_for_openclaw(self):
        yesterday = job(at(8, day=12), delivered=False)
        self.assertIsNone(watchdog.resend_reason(yesterday, whatsapp(at(7)), at(9), {}))

    def test_before_the_slot_nothing_happens(self):
        self.assertIsNone(watchdog.resend_reason(job(at(8, day=12), False), whatsapp(at(6)), at(7), {}))

    def test_waits_until_the_channel_has_settled(self):
        undelivered = job(at(12, 2), delivered=False)
        self.assertIsNone(watchdog.resend_reason(undelivered, whatsapp(at(12, 9)), at(12, 9) + timedelta(seconds=30), {}))
        self.assertIsNone(watchdog.resend_reason(undelivered, whatsapp(at(12, 2), connected=False), at(12, 10), {}))
        self.assertIsNone(watchdog.resend_reason(undelivered, whatsapp(at(12, 2), lifecycle="starting"), at(12, 10), {}))

    def test_a_run_in_progress_is_left_alone(self):
        running = job(at(12, 2), delivered=False, runningAtMs=ms(at(12, 9)))
        self.assertIsNone(watchdog.resend_reason(running, whatsapp(at(12, 2)), at(12, 10), {}))

    def test_disabled_job_is_left_alone(self):
        disabled = job(at(12, 2), delivered=False)
        disabled["enabled"] = False
        self.assertIsNone(watchdog.resend_reason(disabled, whatsapp(at(12, 2)), at(12, 10), {}))

    def test_resends_are_spaced_and_capped_per_day(self):
        undelivered = job(at(12, 2), delivered=False)
        channel = whatsapp(at(12, 2))
        first = watchdog.next_stamp({}, at(8), at(12, 10))
        self.assertEqual(first["count"], 1)
        self.assertIsNone(watchdog.resend_reason(undelivered, channel, at(12, 20), first))
        self.assertIsNotNone(watchdog.resend_reason(undelivered, channel, at(12, 31), first))
        second = watchdog.next_stamp(first, at(8), at(12, 31))
        self.assertEqual(second["count"], 2)
        self.assertIsNone(watchdog.resend_reason(undelivered, channel, at(18), second))

    def test_yesterdays_stamp_does_not_block_today(self):
        old = {"day": "2026-12-12", "count": 2, "last": at(12, 5, day=12).timestamp()}
        undelivered = job(at(12, 2), delivered=False)
        self.assertIsNotNone(watchdog.resend_reason(undelivered, whatsapp(at(12, 2)), at(12, 10), old))
        self.assertEqual(watchdog.next_stamp(old, at(8), at(12, 10))["count"], 1)


if __name__ == "__main__":
    unittest.main()
