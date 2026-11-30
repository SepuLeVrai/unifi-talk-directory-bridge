import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock

from bridge.cache import Cache
from bridge.scheduling import Plan, PlanStore, due_at, schedule_status
from bridge.sync import PlannedWorker, Schedule, SyncRunner
from bridge.talk import TalkError

UTC = timezone.utc


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache(str(Path(tmp.name) / "test.sqlite"))
        self.store = PlanStore(self.cache)

    def test_default_daily_midnight(self):
        now = utc("2026-01-05T12:00:00")
        plan, _ = self.store.get()
        self.assertEqual(plan.previous_slot(now), utc("2026-01-05T00:00:00"))
        self.assertEqual(plan.next_slot(now), utc("2026-01-06T00:00:00"))

    def test_selected_days_times_and_zone(self):
        plan = Plan(timezone="America/New_York", days=(0, 4), times=("18:30", "06:00"))
        self.assertEqual(plan.next_slot(utc("2026-01-05T12:00:00")), utc("2026-01-05T23:30:00"))
        self.assertEqual(plan.next_slot(utc("2026-01-05T23:30:00")), utc("2026-01-09T11:00:00"))

    def test_dst_skip_and_duplicate(self):
        plan = Plan(timezone="America/New_York", days=(6,), times=("02:30",))
        self.assertEqual(plan.next_slot(utc("2026-03-08T00:00:00")), utc("2026-03-15T06:30:00"))
        plan = Plan(timezone="America/New_York", days=(6,), times=("01:30",))
        self.assertEqual(plan.next_slot(utc("2026-11-01T00:00:00")), utc("2026-11-01T05:30:00"))
        self.assertEqual(plan.next_slot(utc("2026-11-01T05:30:00")), utc("2026-11-08T06:30:00"))

    def test_persistence_and_manual_coalescing(self):
        plan = Plan(days=(4, 0, 4), times=("18:00", "06:00"))
        now = utc("2026-01-05T12:00:00")
        self.store.save(plan, now)
        reopened = PlanStore(Cache(self.cache.path))
        self.assertEqual(reopened.get(), (plan, now))
        self.store.request_manual()
        reopened.request_manual()
        self.assertTrue(reopened.manual_pending())
        self.assertTrue(reopened.take_manual())
        self.assertFalse(self.store.take_manual())

    def test_manual_mode_and_schedule_change(self):
        now = utc("2026-01-05T12:00:00")
        state = {"last_success": utc("2026-01-04T23:00:00").isoformat()}
        self.assertIsNone(due_at(Plan(mode="manual"), None, state, now))
        self.assertEqual(due_at(Plan(), None, state, now), utc("2026-01-05T00:00:00"))
        self.assertEqual(due_at(Plan(), now, state, now), utc("2026-01-06T00:00:00"))

    def test_manual_refresh_does_not_shift_calendar(self):
        now = utc("2026-01-05T12:00:00")
        state = {"last_success": now.isoformat()}
        self.assertEqual(due_at(Plan(), None, state, now), utc("2026-01-06T00:00:00"))
        self.assertEqual(due_at(Plan(mode="interval", interval_seconds=600), None, state, now),
                         now + timedelta(seconds=600))

    def test_calendar_staleness(self):
        now = utc("2026-01-05T12:00:00")
        state = {"last_success": utc("2026-01-04T23:00:00").isoformat()}
        self.assertTrue(schedule_status(self.store, state, now)["stale"])
        state["last_success"] = now.isoformat()
        self.assertFalse(schedule_status(self.store, state, now)["stale"])

    def test_validation(self):
        for kwargs in ({"mode": "unknown"}, {"days": []}, {"days": [7]},
                       {"times": ["24:00"]}, {"times": []}, {"timezone": "Unknown/Zone"},
                       {"interval_seconds": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Plan(**kwargs)

    def test_worker_manual_mode_only_on_request(self):
        self.store.save(Plan(mode="manual"))
        client = Mock()
        client.contacts.return_value = []
        worker = PlannedWorker(SyncRunner(client, self.cache, Schedule(10, 40, 30)), self.store)
        self.assertFalse(worker.tick())
        self.store.request_manual()
        self.assertTrue(worker.tick())
        self.assertFalse(worker.tick())
        self.assertEqual(client.contacts.call_count, 1)

    def test_worker_bootstrap_backoff_and_manual_override(self):
        client = Mock()
        client.contacts.side_effect = [TalkError("x"), TalkError("x"), []]
        worker = PlannedWorker(SyncRunner(client, self.cache, Schedule(10, 40, 30)), self.store)
        self.assertTrue(worker.tick(monotonic=0))
        self.assertFalse(worker.tick(monotonic=5))
        self.assertTrue(worker.tick(monotonic=10))
        self.assertFalse(worker.tick(monotonic=15))
        self.store.request_manual()
        self.assertTrue(worker.tick(monotonic=15))
        self.assertFalse(worker.tick(monotonic=16))
        self.assertEqual(client.contacts.call_count, 3)
