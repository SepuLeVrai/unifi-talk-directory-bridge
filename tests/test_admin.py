import base64
import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode

from bridge.admin import AdminServer
from bridge.activity import record
from bridge.cache import Cache
from bridge.directory import Directory
from bridge.scheduling import PlanStore
from bridge.sync import Schedule
from bridge.vcard import export_vcf


class AdminTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache = Cache(str(Path(temp.name) / "synthetic.sqlite"))
        cache.replace([{"uuid": "synthetic-a", "first_name": "Élodie", "last_name": "<Example>",
                        "organization": "Example; Company", "title": "Example\nTitle",
                        "phone_numbers": [{"did": "+12025550101", "label": "work"},
                                          {"did": "+12025550102", "label": "mobile"}]}])
        self.directory = Directory(cache, "US")
        self.store = PlanStore(cache)
        self.password_file = Path(temp.name) / "admin-password"
        self.password_file.write_bytes(b"synthetic-password")
        self.secrets_root = Path(temp.name) / "managed"
        for service in ("talk", "polycom", "gigaset", "ldap"):
            (self.secrets_root / service).mkdir(parents=True)
        self.server = AdminServer(("127.0.0.1", 0), self.directory, self.store, Schedule(),
                                  "admin", b"synthetic-password", password_file=self.password_file, secrets_root=self.secrets_root, reveal_enabled=True)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)
        self.conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        self.addCleanup(self.conn.close)
        self.auth = {"Authorization": "Basic " + base64.b64encode(b"admin:synthetic-password").decode()}

    def get(self, path, auth=True):
        self.conn.request("GET", path, headers=self.auth if auth else {})
        response = self.conn.getresponse()
        return response.status, response.read().decode("utf-8"), response.getheaders()

    def post(self, path, fields, auth=True):
        headers = dict(self.auth if auth else {})
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        self.conn.request("POST", path, urlencode(fields, doseq=True), headers)
        response = self.conn.getresponse()
        return response.status, response.read().decode("utf-8")

    def test_all_pages_and_export_require_authentication(self):
        for path in ("/", "/contacts", "/synchronization", "/about", "/export.vcf", "/clients", "/clients/edit", "/assets/activity.js", "/polycom", "/polycom/edit", "/polycom/export"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path, auth=False)[0], 401)
        self.assertEqual(self.post("/sync/request", {"csrf": self.server.csrf}, auth=False)[0], 401)
        self.assertFalse(self.store.manual_pending())

    def test_dashboard_and_security_headers(self):
        status, body, headers = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("Last success", body)
        self.assertIn("Cached directory", body)
        self.assertEqual(dict(headers)["Cache-Control"], "no-store")
        self.assertEqual(dict(headers)["X-Frame-Options"], "DENY")
        self.assertNotIn("synthetic-password", body)

    def test_contacts_search_and_escape(self):
        status, body, _ = self.get("/contacts?" + urlencode({"q": "elodie"}))
        self.assertEqual(status, 200)
        self.assertIn("&lt;Example&gt;", body)
        self.assertNotIn("<Example>", body)
        self.assertIn("+12025550101", body)
        self.assertIn("+12025550102", body)
        self.assertIn("No matching contacts", self.get("/contacts?q=missing")[1])

    def test_manual_request_and_csrf(self):
        self.assertEqual(self.post("/sync/request", {"csrf": "wrong"})[0], 403)
        self.assertFalse(self.store.manual_pending())
        self.assertEqual(self.post("/sync/request", {"csrf": self.server.csrf})[0], 303)
        self.assertTrue(self.store.manual_pending())
        self.assertTrue(self.store.take_manual())

    def test_save_plan_and_reject_invalid(self):
        form = {"csrf": self.server.csrf, "mode": "calendar", "timezone": "America/New_York",
                "days": [0, 4], "times": "06:00\n18:30", "interval_seconds": "600"}
        self.assertEqual(self.post("/sync/plan", form)[0], 303)
        plan, _ = self.store.get()
        self.assertEqual(plan.days, (0, 4))
        self.assertEqual(plan.times, ("06:00", "18:30"))
        self.assertEqual(plan.timezone, "America/New_York")
        form["times"] = "25:00"
        self.assertEqual(self.post("/sync/plan", form)[0], 400)
        self.assertEqual(self.store.get()[0], plan)

    def test_activity_requires_auth_and_filters(self):
        record(self.directory.cache, "ldap", "search", "success", source="192.0.2.1", count=1)
        record(self.directory.cache, "sync", "manual", "failure", reason="upstream")
        self.assertEqual(self.get("/activity", auth=False)[0], 401)
        status, body, _ = self.get("/activity?service=ldap")
        self.assertEqual(status, 200)
        self.assertIn("192.0.2.1", body)
        self.assertNotIn("(upstream)", body)
        self.assertNotIn("+12025550101", body)
        self.assertIn("failure (upstream)", self.get("/activity?service=sync")[1])

    def test_clients_and_live_activity(self):
        record(self.directory.cache, "ldap", "connection", "success", source="192.0.2.1")
        record(self.directory.cache, "ldap", "search", "success", source="192.0.2.1",
               count=1, query_kind="number")
        form = {"csrf": self.server.csrf, "service": "ldap", "source": "192.0.2.1", "name": "<Example phone>"}
        self.assertEqual(self.post("/clients/alias", {**form, "csrf": "wrong"})[0], 403)
        self.assertEqual(self.post("/clients/alias", form, auth=False)[0], 401)
        self.assertEqual(self.post("/clients/alias", form)[0], 303)
        status, body, headers = self.get("/clients")
        self.assertEqual(status, 200)
        self.assertIn("&lt;Example phone&gt;", body)
        self.assertIn("Last number search", body)
        self.assertIn("/assets/activity.js", body)
        self.assertIn("script-src 'self'", dict(headers)["Content-Security-Policy"])
        self.assertIn("5000", self.get("/assets/activity.js")[1])
        self.assertIn("number", self.get("/activity?source=192.0.2.1")[1])
        self.assertNotIn("192.0.2.1", self.get("/activity?source=192.0.2.2")[1])
        self.assertEqual(self.get("/activity?source=invalid")[0], 400)
        self.assertEqual(self.post("/clients/alias", {**form, "source": "invalid"})[0], 400)
        self.assertEqual(self.post("/clients/alias", {**form, "name": ""})[0], 303)
        self.assertNotIn("&lt;Example phone&gt;", self.get("/clients")[1])

    def test_polycom_registry_export_and_csrf(self):
        form = {"csrf": self.server.csrf, "mac": "02:00:00:00:00:01",
                "name": "<Test phone>", "profile": "soundpoint", "max_entries": 500,
                "number_format": "e164", "poll_seconds": 86400, "enabled": "1"}
        self.assertEqual(self.post("/polycom/save", {**form, "csrf": "wrong"})[0], 403)
        self.assertEqual(self.post("/polycom/save", form, auth=False)[0], 401)
        self.assertEqual(self.post("/polycom/save", form)[0], 303)
        status, body, _ = self.get("/polycom")
        self.assertEqual(status, 200)
        self.assertIn("&lt;Test phone&gt;", body)
        self.assertIn("2 / 500", body)
        status, data, headers = self.get("/polycom/export?mac=020000000001")
        self.assertEqual(status, 200)
        self.assertIn("+12025550101", data)
        self.assertIn("+12025550102", data)
        self.assertIn("020000000001-directory.xml", dict(headers)["Content-Disposition"])
        self.assertIn("up.useDirectoryNames", self.get("/polycom/export?mac=020000000001&kind=settings")[1])
        self.assertEqual(self.post("/polycom/save", {**form, "profile": "vvx", "max_entries": 501})[0], 400)
        record(self.directory.cache, "polycom", "download", "success", device_mac="020000000001", count=2, code=200)
        self.assertIn("020000000001", self.get("/activity?service=polycom")[1])
        self.assertIn("2 entries", self.get("/polycom")[1])

    def test_vcard_download(self):
        status, body, headers = self.get("/export.vcf")
        self.assertEqual(status, 200)
        self.assertIn("BEGIN:VCARD\r\nVERSION:3.0", body)
        self.assertIn("TEL;TYPE=WORK:+12025550101", body)
        self.assertIn("TEL;TYPE=CELL:+12025550102", body)
        self.assertIn("ORG:Example\\; Company", body)
        self.assertIn("TITLE:Example\\nTitle", body)
        self.assertIn("attachment", dict(headers)["Content-Disposition"])

    def test_vcard_folding(self):
        from dataclasses import replace
        contact = replace(self.directory.snapshot()[0], first_name="É" * 100)
        data = export_vcf([contact])
        for line in data.split(b"\r\n"):
            self.assertLessEqual(len(line), 75)
            line.decode("utf-8")
        unfolded = data.replace(b"\r\n ", b"").decode("utf-8")
        self.assertIn("É" * 100, unfolded)

    def test_password_change_persists_and_revokes_old_credentials(self):
        new = "synthetic-new-password"
        form = {"csrf": self.server.csrf, "current": "synthetic-password", "new": new, "confirm": new}
        self.assertIn("Change password", self.get("/about")[1])
        self.assertEqual(self.post("/admin/password", form, auth=False)[0], 401)
        self.assertEqual(self.post("/admin/password", {**form, "csrf": "wrong"})[0], 403)
        self.assertEqual(self.post("/admin/password", {**form, "current": "wrong"})[0], 400)
        self.assertEqual(self.post("/admin/password", {**form, "confirm": "wrong"})[0], 400)
        self.assertEqual(self.post("/admin/password", {**form, "new": "short", "confirm": "short"})[0], 400)
        self.assertEqual(self.password_file.read_bytes(), b"synthetic-password")
        self.assertEqual(self.post("/admin/password", form)[0], 303)
        self.assertEqual(self.password_file.read_bytes(), new.encode())
        self.assertEqual(self.password_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.get("/")[0], 401)
        self.auth = {"Authorization": "Basic " + base64.b64encode(("admin:" + new).encode()).decode()}
        self.assertEqual(self.get("/")[0], 200)
        self.assertNotEqual(self.server.csrf, form["csrf"])
        self.assertNotIn(new, self.get("/about")[1])

    def test_password_change_write_failure_preserves_previous_credentials(self):
        from unittest.mock import patch
        form = {"csrf": self.server.csrf, "current": "synthetic-password",
                "new": "synthetic-new-password", "confirm": "synthetic-new-password"}
        with patch("bridge.admin.os.replace", side_effect=OSError("test")):
            self.assertEqual(self.post("/admin/password", form)[0], 503)
        self.assertEqual(self.password_file.read_bytes(), b"synthetic-password")
        self.assertEqual(self.get("/")[0], 200)
        self.server.password_file = None
        self.assertEqual(self.post("/admin/password", form)[0], 400)

    def test_secrets_ui_auth_csrf_policy_and_private_storage(self):
        from bridge.managed_secrets import read_settings
        self.assertEqual(self.get("/secrets", auth=False)[0], 401)
        self.assertEqual(self.get("/assets/secrets.js", auth=False)[0], 401)
        self.assertIn("crypto.getRandomValues", self.get("/assets/secrets.js")[1])
        secret = "0123456789abcdef0123456789abcd"
        form = {"csrf": self.server.csrf, "service": "polycom", "intent": "save",
                "username": "synthetic-phone", "password": secret}
        path = self.secrets_root / "polycom" / "settings.json"
        self.assertEqual(self.post("/secrets/save", form, auth=False)[0], 401)
        self.assertEqual(self.post("/secrets/save", {**form, "csrf": "wrong"})[0], 403)
        self.assertEqual(self.post("/secrets/save", {**form, "password": secret + "ab"})[0], 400)
        self.assertFalse(path.exists())
        code, body = self.post("/secrets/save", form)
        self.assertEqual(code, 200)
        self.assertNotIn(secret, body)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(read_settings(path, "polycom")["password"], secret)
        self.assertNotIn(secret, self.get("/secrets")[1])
        self.assertEqual(self.post("/secrets/save", {**form, "password": ""})[0], 200)
        self.assertEqual(self.post("/secrets/save", {**form, "password": "", "username": "new"})[0], 400)
        anon = {**form, "service": "gigaset", "required": "0", "password": ""}
        self.assertEqual(self.post("/secrets/save", anon)[0], 400)
        self.assertEqual(self.post("/secrets/save", {**anon, "allow_anonymous": "1"})[0], 200)
        self.assertFalse(read_settings(self.secrets_root / "gigaset" / "settings.json", "gigaset")["required"])
        self.assertEqual(self.post("/secrets/save", {**form, "service": "../bad"})[0], 400)
        self.server.secrets_root = None
        self.assertEqual(self.post("/secrets/save", form)[0], 400)

    def test_secret_reveal_requires_fresh_password_and_never_appears_in_get(self):
        import json
        from bridge.managed_secrets import write_settings
        secret = "0123456789abcdef0123456789abcd"
        write_settings(self.secrets_root / "polycom" / "settings.json", "polycom",
                       {"username": "polycom", "password": secret})
        form = {"csrf": self.server.csrf, "service": "polycom", "current": "synthetic-password"}
        def reveal(fields, auth=True, marker=True):
            headers = dict(self.auth if auth else {})
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            if marker:
                headers["X-Directory-Reveal"] = "1"
            self.conn.request("POST", "/secrets/reveal", urlencode(fields), headers)
            response = self.conn.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        self.assertNotIn(secret, self.get("/secrets")[1])
        self.assertEqual(self.get("/secrets/reveal")[0], 404)
        self.assertEqual(reveal(form, auth=False)[0], 401)
        self.assertEqual(reveal(form, marker=False)[0], 403)
        self.assertEqual(reveal({**form, "csrf": "wrong"})[0], 403)
        code, body, headers = reveal(form)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {"password": secret})
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(reveal({**form, "service": "admin"})[0], 400)
        self.assertEqual(reveal({**form, "service": "talk"})[0], 404)
        self.assertNotIn(secret, self.get("/secrets")[1])
        for _ in range(5):
            code, body, _ = reveal({**form, "current": "wrong"})
            self.assertEqual(code, 403)
            self.assertNotIn(secret.encode(), body)
        self.assertEqual(reveal(form)[0], 429)
        self.server.reveal_failures.clear()
        self.server.reveal_enabled = False
        self.assertEqual(reveal(form)[0], 403)

    def test_reveal_anonymous_has_no_password(self):
        from bridge.managed_secrets import write_settings
        write_settings(self.secrets_root / "gigaset" / "settings.json", "gigaset",
                       {"username": "reader", "password": "", "required": False})
        self.conn.request("POST", "/secrets/reveal", urlencode({
            "csrf": self.server.csrf, "service": "gigaset", "current": "synthetic-password"}),
            {**self.auth, "Content-Type": "application/x-www-form-urlencoded", "X-Directory-Reveal": "1"})
        response = self.conn.getresponse()
        self.assertEqual(response.status, 404)
        self.assertIn(b"Anonymous", response.read())
