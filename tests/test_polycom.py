import base64
import http.client
from pathlib import Path
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET

from bridge.activity import recent
from bridge.cache import Cache
from bridge.directory import Directory
from bridge.polycom import (device, devices, normalize_mac, save_device,
                            render_directory, settings_xml, ExportError)
from bridge.polycom_service import PolycomServer


class PolycomTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache(str(Path(tmp.name) / "synthetic.sqlite"))
        self.cache.replace([
            {"uuid": "a", "first_name": "É" * 25, "last_name": "A&B",
             "phone_numbers": [{"did": "+12025550101", "label": "work"},
                               {"did": "+12025550102", "label": "mobile"},
                               {"did": "+12025550101", "label": "home"}]},
            {"uuid": "b", "organization": "Example", "phone_numbers": [{"did": "+442079460123"}]},
            {"uuid": "c", "first_name": "No number", "phone_numbers": []},
        ])
        self.directory = Directory(self.cache, "US")
        self.mac = save_device(self.cache, "02:00:00:00:00:01", "Synthetic phone",
                               "soundpoint", 1, 500, "e164", 86400, 0)
        self.settings = device(self.cache, self.mac)

    def test_registry_validation_and_persistence(self):
        self.assertEqual(self.mac, "020000000001")
        self.assertEqual(devices(Cache(self.cache.path))[0]["name"], "Synthetic phone")
        for value in ("000000000000", "ffffffffffff", "010000000001", "../bad"):
            with self.assertRaises(ValueError):
                normalize_mac(value)
        with self.assertRaises(ValueError):
            save_device(self.cache, self.mac, "Phone", "vvx", 1, 501, "e164", 86400, 0)
        with self.assertRaises(ValueError):
            save_device(self.cache, self.mac, "Phone", "soundpoint", 1, 500, "e164", 3600, 0)
        self.assertEqual(device(self.cache, self.mac), self.settings)

    def test_xml_multi_number_dedup_and_escaping(self):
        body, count, duplicates = render_directory(self.directory, self.settings)
        self.assertEqual((count, duplicates), (3, 1))
        self.assertIn(b"A&amp;B", body)
        entries = ET.fromstring(body).findall("item_list/item")
        self.assertEqual({e.findtext("ct") for e in entries},
                         {"+12025550101", "+12025550102", "+442079460123"})
        self.assertTrue(all(len((e.findtext("fn") or "").encode()) <= 40 for e in entries))
        self.assertTrue(all(e.find("sd") is None for e in entries))
        national = render_directory(self.directory, {**self.settings, "number_format": "national"})[0]
        self.assertIn(b"2025550101", national)
        self.assertIn(b"+442079460123", national)

    def test_refuse_over_capacity_and_empty_directory(self):
        with self.assertRaises(ExportError):
            render_directory(self.directory, {**self.settings, "max_entries": 2})
        self.cache.replace([], allow_empty=True)
        with self.assertRaises(ExportError):
            render_directory(self.directory, self.settings)

    def test_settings_only(self):
        root = ET.fromstring(settings_xml(self.settings))
        attrs = root.find("directory").attrib
        self.assertEqual(attrs["up.useDirectoryNames"], "1")
        self.assertEqual(attrs["dir.local.readonly"], "1")
        self.assertEqual(attrs["prov.polling.period"], "86400")
        self.assertFalse(any(k.startswith("reg.") for k in attrs))

    def test_http_download_authorization_and_read_only(self):
        server = PolycomServer(("127.0.0.1", 0), self.directory, "polycom", b"synthetic-password")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        self.addCleanup(conn.close)
        auth = {"Authorization": "Basic " + base64.b64encode(b"polycom:synthetic-password").decode()}

        def request(method, path, headers=auth):
            conn.request(method, path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()

        path = "/" + self.mac + "-directory.xml"
        self.assertEqual(request("GET", path, {})[0], 401)
        self.assertEqual(request("GET", "/020000000002-directory.xml")[0], 404)
        self.assertEqual(request("GET", "/000000000000-directory.xml")[0], 404)
        self.assertEqual(request("GET", "/sip.ld")[0], 404)
        self.assertEqual(request("GET", "/" + self.mac + ".cfg")[0], 404)
        self.assertEqual(request("PUT", path)[0], 405)
        self.assertEqual(request("HEAD", path), (200, b""))
        status, body = request("GET", path)
        self.assertEqual(status, 200)
        self.assertEqual(len(ET.fromstring(body).findall("item_list/item")), 3)
        for _ in range(50):
            if devices(self.cache)[0]["last_count"] == 3:
                break
            time.sleep(.02)
        self.assertEqual(devices(self.cache)[0]["last_count"], 3)
        self.assertEqual(sum(r["action"] == "download" and r["outcome"] == "success"
                             for r in recent(self.cache, service="polycom")), 1)
        self.assertNotIn("+12025550101", str(recent(self.cache, service="polycom")))
        save_device(self.cache, self.mac, "Phone", "soundpoint", 1, 2, "e164", 86400, 1)
        self.assertEqual(request("GET", path)[0], 409)
        status, body = request("GET", "/" + self.mac + ".cfg")
        self.assertEqual(status, 200)
        self.assertEqual(ET.fromstring(body).get("CONFIG_FILES"), self.mac + "-directory-settings.cfg")
        self.assertEqual(request("GET", "/" + self.mac + "-directory-settings.cfg")[0], 200)
        save_device(self.cache, self.mac, "Phone", "soundpoint", 0, 500, "e164", 86400, 1)
        self.assertEqual(request("GET", path)[0], 404)

    def test_digest_http_and_authentication_events(self):
        import urllib.request
        from tests.test_digest_auth import digest_token
        server = PolycomServer(("127.0.0.1", 0), self.directory, "polycom", b"synthetic-password")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        self.addCleanup(conn.close)
        path = "/" + self.mac + "-directory.xml"
        url = "http://127.0.0.1:" + str(server.server_port) + path
        conn.request("GET", path)
        response = conn.getresponse()
        self.assertEqual(response.status, 401)
        challenges = [value for key, value in response.getheaders() if key.lower() == "www-authenticate"]
        self.assertEqual(len(challenges), 2)
        self.assertTrue(challenges[0].startswith("Digest "))
        self.assertTrue(challenges[1].startswith("Basic "))
        response.read()
        manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        manager.add_password("Polycom directory", url, "polycom", "synthetic-password")
        opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(manager))
        with opener.open(url, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(len(ET.fromstring(response.read()).findall("item_list/item")), 3)
        token = digest_token(server.digest.nonce(), uri=path)
        for expected in (200, 401):
            conn.request("GET", path, headers={"Authorization": "Digest " + token})
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            response.read()
        for _ in range(50):
            rows = recent(self.cache, service="polycom")
            if any(r["action"] == "auth" and r["outcome"] == "denied" for r in rows):
                break
            time.sleep(.02)
        self.assertTrue(any(r["action"] == "auth" and r["outcome"] == "started" for r in rows))
        self.assertTrue(any(r["action"] == "auth" and r["outcome"] == "denied" for r in rows))
        self.assertNotIn(token, str(rows))
