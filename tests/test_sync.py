import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from bridge.cache import Cache
from bridge.sync import Schedule, SyncRunner, snapshot_status
from bridge.talk import TalkError


def sample(uid="synthetic-a"):
    return [{
        "uuid": uid, "first_name": "Example", "last_name": "Person",
        "phone_numbers": [{"did": "+12025550101", "label": "work"}],
    }]


class SynchronizationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache(str(Path(tmp.name) / "test.sqlite"))
        self.client = Mock()
        self.runner = SyncRunner(self.client, self.cache, Schedule(10, 40, 30))

    def test_initial_status(self):
        state = snapshot_status(self.cache, 30)
        self.assertFalse(state["ready"])
        self.assertTrue(state["stale"])
        self.assertEqual(state["last_result"], "never")

    def test_success_and_persistent_status(self):
        self.client.contacts.return_value = sample()
        self.assertTrue(self.runner.run_once())
        state = snapshot_status(Cache(self.cache.path), 30)
        self.assertEqual(state["contacts"], 1)
        self.assertEqual(state["last_result"], "success")
        self.assertIsNotNone(state["last_attempt"])
        self.assertTrue(state["ready"])
        self.assertFalse(state["stale"])

    def test_failed_upstream_preserves_snapshot_and_sanitizes_status(self):
        self.client.contacts.return_value = sample()
        self.runner.run_once()
        before = self.cache.sync_status()["last_success"]
        self.client.contacts.side_effect = TalkError("synthetic-sensitive-value")
        with self.assertLogs("bridge.sync", level="WARNING") as log:
            self.assertFalse(self.runner.run_once())
        state = self.cache.sync_status()
        self.assertEqual(state["contacts"], 1)
        self.assertEqual(state["last_success"], before)
        self.assertEqual(state["last_error"], "upstream")
        self.assertNotIn("synthetic-sensitive-value", str(state) + str(log.output))

    def test_backoff_cap_and_recovery(self):
        self.client.contacts.side_effect = [TalkError("x")] * 5 + [sample()]
        delays = []
        for _ in range(6):
            self.runner.run_once()
            delays.append(self.runner.next_delay())
        self.assertEqual(delays, [10, 20, 40, 40, 40, 10])
        self.assertIsNone(self.cache.sync_status()["last_error"])

    def test_invalid_and_empty_responses(self):
        self.client.contacts.side_effect = [sample(), {"error": "synthetic"}, []]
        self.assertTrue(self.runner.run_once())
        self.assertFalse(self.runner.run_once())
        self.assertFalse(self.runner.run_once())
        self.assertEqual(self.cache.sync_status()["contacts"], 1)
        self.assertEqual(self.cache.sync_status()["last_error"], "invalid_snapshot")

    def test_explicit_empty_snapshot(self):
        self.cache.replace(sample())
        self.client.contacts.return_value = []
        runner = SyncRunner(self.client, self.cache, allow_empty=True)
        self.assertTrue(runner.run_once())
        self.assertEqual(self.cache.sync_status()["contacts"], 0)
        self.assertTrue(snapshot_status(self.cache, 30)["ready"])

    def test_stale_cache_remains_ready(self):
        self.client.contacts.return_value = sample()
        self.runner.run_once()
        last = datetime.fromisoformat(self.cache.sync_status()["last_success"])
        state = snapshot_status(self.cache, 30, now=last + timedelta(seconds=31))
        self.assertTrue(state["ready"])
        self.assertTrue(state["stale"])
        self.assertEqual(state["contacts"], 1)

    def test_stop_without_sleep(self):
        stop = threading.Event()
        def contacts():
            stop.set()
            return sample()
        self.client.contacts.side_effect = contacts
        self.runner.run_forever(stop)
        self.assertEqual(self.client.contacts.call_count, 1)

    def test_invalid_schedule(self):
        for args in ((0, 40, 30), (30, 10, 60), (30, 60, 10)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Schedule(*args)
