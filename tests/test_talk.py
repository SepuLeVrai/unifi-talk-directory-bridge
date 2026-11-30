import unittest
from unittest.mock import Mock
from urllib.error import HTTPError
from bridge.talk import TalkClient, TalkError


class TalkTests(unittest.TestCase):
    def test_https_only(self):
        with self.assertRaises(ValueError):
            TalkClient("http://talk.example.test", "service", "synthetic")

    def test_retry_on_401(self):
        c = TalkClient("https://talk.example.test", "service", "synthetic")
        c.login = Mock()
        c._request = Mock(side_effect=[
            HTTPError("https://talk.example.test", 401, "Unauthorized", {}, None),
            []
        ])
        self.assertEqual(c.contacts(), [])
        self.assertEqual(c.login.call_count, 2)
        self.assertEqual(c._request.call_count, 2)

    def test_no_retry_on_403(self):
        c = TalkClient("https://talk.example.test", "service", "synthetic")
        c.login = Mock()
        c._request = Mock(side_effect=HTTPError(
            "https://talk.example.test", 403, "Forbidden", {}, None))
        with self.assertRaises(TalkError):
            c.contacts()
        self.assertEqual(c.login.call_count, 1)
        self.assertEqual(c._request.call_count, 1)
