import tempfile
import unittest
from pathlib import Path
from bridge.cache import Cache, InvalidSnapshot


def sample():
    return [{
        "uuid": "synthetic-contact-1",
        "first_name": "Example",
        "last_name": "Person",
        "organization": "Example Organization",
        "title": "",
        "phone_numbers": [
            {"did": "+12025550101", "label": "work"},
            {"did": "+12025550102", "label": "mobile"},
        ]
    }]


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Cache(str(Path(self.temp.name) / "test.sqlite"))

    def test_multiple_numbers(self):
        self.assertEqual(self.cache.replace(sample()), 1)
        with self.cache.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM phone_numbers").fetchone()[0], 2)
        self.assertIsNotNone(self.cache.status()["last_success"])

    def test_invalid_snapshot_preserves_cache(self):
        self.cache.replace(sample())
        before = self.cache.status()
        with self.assertRaises(InvalidSnapshot):
            self.cache.replace({"error": "synthetic"})
        self.assertEqual(self.cache.status(), before)

    def test_empty_snapshot_preserves_cache(self):
        self.cache.replace(sample())
        with self.assertRaises(InvalidSnapshot):
            self.cache.replace([])
        self.assertEqual(self.cache.status()["contacts"], 1)

    def test_duplicate_rejected(self):
        with self.assertRaises(InvalidSnapshot):
            self.cache.replace(sample() + sample())

    def test_replace_removes_obsolete_numbers(self):
        self.cache.replace(sample())
        data = sample()
        data[0]["phone_numbers"] = data[0]["phone_numbers"][:1]
        self.cache.replace(data)
        with self.cache.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM phone_numbers").fetchone()[0], 1)
