import tempfile
import unittest
from pathlib import Path

from bridge.cache import Cache
from bridge.directory import Directory


def contact(uid, first, last, numbers, organization=""):
    return {
        "uuid": uid, "first_name": first, "last_name": last,
        "organization": organization, "title": "",
        "phone_numbers": [{"did": n, "label": "work"} for n in numbers],
    }


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Cache(str(Path(temp.name) / "synthetic.sqlite"))
        self.cache.replace([
            contact("example-a", "Élodie", "Example", ["(202) 555-0101", "+1 202 555 0102", "1234"]),
            contact("example-b", "Alex", "Sample", ["+44 20 7946 0958"], "Example Company"),
            contact("example-c", "No", "Number", []),
        ])
        self.directory = Directory(self.cache, region="US")

    def test_international_and_national_numbers(self):
        phones = self.directory.search("elodie")[0].phones
        self.assertEqual(phones[0].e164, "+12025550101")
        self.assertEqual(phones[1].e164, "+12025550102")
        self.assertEqual(phones[2].dial, "1234")
        self.assertIsNone(phones[2].e164)

    def test_no_assumed_region(self):
        phone = Directory(self.cache).search("elodie")[0].phones[0]
        self.assertIsNone(phone.e164)
        self.assertEqual(phone.dial, "(202) 555-0101")

    def test_accent_case_and_token_order(self):
        self.assertEqual(self.directory.search("EXAMPLE elodie")[0].uid, "example-a")
        self.assertEqual(self.directory.search("company")[0].uid, "example-b")
        self.assertEqual(self.directory.search("unmatched"), [])

    def test_number_lookup(self):
        for query in ("2025550101", "+12025550101", "0012025550101", "202555", "1234"):
            with self.subTest(query=query):
                self.assertEqual([c.uid for c in self.directory.search(query)], ["example-a"])
        self.assertEqual([c.uid for c in self.directory.search("+442079460958")], ["example-b"])

    def test_no_contact_number_and_pagination(self):
        all_contacts = self.directory.search()
        self.assertEqual(len(all_contacts), 3)
        self.assertEqual(all_contacts[1].phones, ())
        self.assertEqual(self.directory.search(limit=1, offset=1), all_contacts[1:2])

    def test_extensions_and_unknown_dial_strings_preserved(self):
        self.cache.replace([contact("example-d", "Test", "Extension", ["+12025550101 ext 123", "*123#"])])
        phones = self.directory.search()[0].phones
        self.assertEqual([p.dial for p in phones], ["+12025550101 ext 123", "*123#"])
        self.assertTrue(all(p.e164 is None for p in phones))

    def test_snapshot_updates_visible(self):
        self.cache.replace([contact("example-d", "New", "Contact", ["+12025550103"])])
        self.assertEqual([c.uid for c in self.directory.search()], ["example-d"])

    def test_invalid_inputs(self):
        for kwargs in ({"limit": 0}, {"limit": 1001}, {"offset": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.directory.search(**kwargs)
        with self.assertRaises(ValueError):
            Directory(self.cache, "XX")
        with self.assertRaises(ValueError):
            self.directory.search("a" * 257)
