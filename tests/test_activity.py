import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from bridge.activity import record, recent, clients, set_alias, record_connection
from bridge.cache import Cache
from bridge.sync import SyncRunner
from bridge.talk import TalkError


class ActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache(str(Path(tmp.name) / "test.sqlite"))

    def test_retention_filter_and_persistence(self):
        with patch("bridge.activity.MAX_EVENTS", 3):
            for i in range(5):
                self.assertTrue(record(self.cache, "ldap", "search", "success",
                                       source="192.0.2.1", code=0, count=i))
            self.assertTrue(record(self.cache, "gigaset", "search", "denied", code=401))
            rows = recent(Cache(self.cache.path), limit=3)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["service"], "gigaset")
            self.assertEqual([r["result_count"] for r in recent(self.cache, service="ldap", limit=3)], [4, 3])

    def test_reject_arbitrary_data(self):
        self.assertFalse(record(self.cache, "ldap", "private query", "success"))
        self.assertFalse(record(self.cache, "sync", "manual", "failure", reason="secret"))
        self.assertTrue(record(self.cache, "ldap", "bind", "denied", source="not-an-ip", code=49))
        self.assertIsNone(recent(self.cache)[0]["source"])

    def test_sync_failure_and_recovery(self):
        client = Mock()
        client.contacts.side_effect = [TalkError("synthetic-secret"), []]
        runner = SyncRunner(client, self.cache)
        self.assertFalse(runner.run_once("manual"))
        self.assertTrue(runner.run_once("scheduled"))
        rows = recent(self.cache, service="sync")
        self.assertEqual([r["outcome"] for r in rows], ["success", "started", "failure", "started"])
        self.assertEqual(rows[2]["reason"], "upstream")
        self.assertNotIn("synthetic-secret", str(rows))

    def test_clients_aliases_filters_and_classification(self):
        self.assertTrue(record(self.cache, "ldap", "search", "success", source="192.0.2.1",
                               count=1, query_kind="number"))
        self.assertFalse(record(self.cache, "ldap", "search", "success", query_kind="private"))
        self.assertTrue(record(self.cache, "gigaset", "search", "success", source="192.0.2.2",
                               count=2, query_kind="name"))
        set_alias(self.cache, "ldap", "192.0.2.1", "Example phone")
        rows = clients(Cache(self.cache.path))
        row = next(r for r in rows if r["service"] == "ldap")
        self.assertEqual(row["name"], "Example phone")
        self.assertEqual(row["searches_day"], 1)
        self.assertEqual(row["searches_week"], 1)
        self.assertIsNotNone(row["last_number"])
        self.assertEqual(len(recent(self.cache, source="192.0.2.1")), 1)
        set_alias(self.cache, "ldap", "192.0.2.1", "")
        self.assertIsNone(next(r for r in clients(self.cache) if r["service"] == "ldap")["name"])
        with self.assertRaises(ValueError):
            set_alias(self.cache, "sync", "192.0.2.1", "invalid")
        with self.assertRaises(ValueError):
            set_alias(self.cache, "ldap", "not-an-ip", "invalid")

    def test_connection_excludes_health_sources(self):
        with patch.dict("os.environ", {"DIRECTORY_PROBE_HOST": "probe"}), patch(
                "bridge.activity.probe_addresses", return_value={"192.0.2.2"}):
            self.assertFalse(record_connection(self.cache, "ldap", "127.0.0.1"))
            self.assertFalse(record_connection(self.cache, "gigaset", "192.0.2.2"))
            self.assertTrue(record_connection(self.cache, "ldap", "192.0.2.1"))
        self.assertEqual(recent(self.cache)[0]["action"], "connection")
