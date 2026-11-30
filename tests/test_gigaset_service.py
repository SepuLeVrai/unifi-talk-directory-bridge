import base64
import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

from bridge.activity import recent
from bridge.cache import Cache
from bridge.directory import Directory
from bridge.gigaset_service import GigasetServer, search_xml


class GigasetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache = Cache(str(Path(temp.name) / "synthetic.sqlite"))
        cache.replace([
            {"uuid": "fake-a", "first_name": "Élodie", "last_name": "A&B",
             "organization": "Example", "phone_numbers": [
                 {"did": "+12025550101", "label": "work"},
                 {"did": "+12025550102", "label": "mobile"},
                 {"did": "+12025550103", "label": "home"},
             ]},
            {"uuid": "fake-b", "first_name": "Alex", "last_name": "Sample",
             "phone_numbers": [{"did": "+12025550104", "label": "mobile"}]},
            {"uuid": "fake-c", "first_name": "No", "last_name": "Number",
             "phone_numbers": []},
        ])
        self.directory = Directory(cache, "US")

    def search(self, **kwargs):
        return ET.fromstring(search_xml(self.directory, {"command": "get_list", **kwargs}))

    def test_name_and_xml_escaping(self):
        root = self.search(ln="a&*", fn="elodie")
        self.assertEqual(root.get("total"), "2")
        self.assertEqual(root.findtext("entry/ln"), "A&B")
        self.assertEqual(root.findtext("entry/fn"), "Élodie")
        self.assertEqual(root.findtext("entry/hm"), "+12025550101")
        self.assertEqual(root.findtext("entry/mb"), "+12025550102")
        self.assertEqual(root.findall("entry")[1].findtext("hm"), "+12025550103")

    def test_reverse_exact_number(self):
        for q in ("+12025550103", "0012025550103", "2025550103"):
            with self.subTest(q=q):
                root = self.search(hm=q)
                self.assertEqual(root.get("total"), "1")
                self.assertEqual(root.findtext("entry/hm"), "+12025550103")
        self.assertEqual(self.search(hm="202555").get("total"), "0")

    def test_pagination(self):
        root = self.search(first="2", count="1")
        self.assertEqual((root.get("total"), root.get("first"), root.get("last")), ("3", "2", "2"))
        self.assertEqual(len(root.findall("entry")), 1)
        self.assertEqual(self.search(last="-1", count="1").get("first"), "3")
        self.assertEqual(self.search(last="2", count="1").get("first"), "2")

    def test_no_result_and_bad_query(self):
        self.assertEqual(self.search(ln="NotFound").get("total"), "0")
        self.assertEqual(self.search(ct="Unknown").get("total"), "0")
        self.assertEqual(self.search(command="delete").tag, "error")
        self.assertEqual(self.search(type="yp").tag, "error")
        self.assertEqual(self.search(first="-1").tag, "error")
        self.assertEqual(self.search(first="2", last="3").tag, "error")

    def test_http_integration(self):
        server = GigasetServer(("127.0.0.1", 0), self.directory, "reader", b"synthetic-password")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        self.addCleanup(conn.close)
        path = "/gigaset/search?" + urlencode({"command": "get_list", "ln": "A&B"})
        conn.request("GET", path)
        response = conn.getresponse()
        self.assertEqual(response.status, 401)
        self.assertIn("Basic", response.getheader("WWW-Authenticate"))
        response.read()
        header = {"Authorization": "Basic " + base64.b64encode(b"reader:synthetic-password").decode()}
        conn.request("GET", path, headers=header)
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(ET.fromstring(response.read()).get("total"), "2")
        conn.request("POST", path, headers=header)
        response = conn.getresponse()
        self.assertEqual(response.status, 405)
        response.read()

    def test_http_activity_kind(self):
        server = GigasetServer(("127.0.0.1", 0), self.directory, require_auth=False)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        self.addCleanup(conn.close)
        for params in ({"ln": "Sample"}, {"hm": "+12025550104"}, {}):
            conn.request("GET", "/gigaset/search?" + urlencode({"command": "get_list", **params}))
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            response.read()
        rows = recent(self.directory.cache, service="gigaset")
        self.assertEqual([r["query_kind"] for r in rows], ["browse", "number", "name"])
        self.assertNotIn("+12025550104", str(rows))
