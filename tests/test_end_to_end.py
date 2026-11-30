"""Real HTTPS session, synchronization, and live directory integration.

All certificates, credentials, contacts and endpoints are generated for testing.
No request is made to an actual UniFi console.
"""
import base64
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

from ldap3 import Connection, Server, Tls

from bridge.admin import AdminServer
from bridge.cache import Cache
from bridge.directory import Directory
from bridge.gigaset_service import GigasetServer
from bridge.ldap_service import BASE_DN, BIND_DN
from bridge.scheduling import Plan, PlanStore
from bridge.sync import PlannedWorker, Schedule, SyncRunner, ReloadingTalkClient
from bridge.talk import TalkClient, TalkError

PASSWORD = "synthetic-integration-secret"


def sample(first="Alex", number="+12025550101"):
    return [{"uuid": "synthetic-contact", "first_name": first,
             "last_name": "Example", "organization": "Fictional Company",
             "phone_numbers": [{"did": number, "label": "work"}]}]


class FakeTalk(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, cert, key):
        self.logins = 0
        self.contacts_calls = 0
        self.other_requests = 0
        self.valid_token = ""
        self.csrf = ""
        self.data = sample()
        self.mode = "ok"
        super().__init__(("127.0.0.1", 0), FakeTalkHandler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.socket = context.wrap_socket(self.socket, server_side=True)


class FakeTalkHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, code, data, headers=None):
        raw = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        if self.path != "/api/auth/login":
            self.server.other_requests += 1
            self.send_json(405, {})
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if payload != {"username": "synthetic-service", "password": PASSWORD}:
            self.send_json(401, {})
            return
        self.server.logins += 1
        self.server.valid_token = "test-session-" + str(self.server.logins)
        self.server.csrf = "test-csrf-" + str(self.server.logins)
        self.send_json(200, {"csrf_token": self.server.csrf},
                       {"Set-Cookie": "TOKEN=" + self.server.valid_token + "; Path=/; Secure; HttpOnly"})

    def do_GET(self):
        if self.path != "/proxy/talk/api/contacts":
            self.server.other_requests += 1
            self.send_json(404, {})
            return
        self.server.contacts_calls += 1
        if self.server.mode == "outage":
            self.send_json(503, {"error": "synthetic outage"})
            return
        if (self.headers.get("Cookie") != "TOKEN=" + self.server.valid_token
                or self.headers.get("X-CSRF-Token") != self.server.csrf):
            self.send_json(401, {})
            return
        if self.server.mode == "redirect":
            self.send_json(302, {}, {"Location": "/not-allowed"})
            return
        if self.server.mode == "invalid":
            self.send_json(200, {"error": "invalid contacts"})
            return
        if self.server.mode == "empty":
            self.send_json(200, [])
            return
        self.server.csrf += "-next"
        self.send_json(200, self.server.data, {"X-Updated-CSRF-Token": self.server.csrf})


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.cert = str(Path(tmp.name) / "test-cert.pem")
        cls.key = str(Path(tmp.name) / "test-key.pem")
        # Deliberately private, short-lived test trust anchor with a loopback SAN.
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes",
            "-keyout", cls.key, "-out", cls.cert, "-days", "2",
            "-subj", "/CN=localhost",
            "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-addext", "basicConstraints=critical,CA:TRUE",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def start(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.cache = Cache(str(self.folder / "directory.sqlite"))
        self.directory = Directory(self.cache, "US")
        self.store = PlanStore(self.cache)
        self.store.save(Plan(mode="manual"))
        self.upstream = self.start(FakeTalk(self.cert, self.key))
        self.url = "https://127.0.0.1:" + str(self.upstream.server_port)
        self.client = TalkClient(self.url, "synthetic-service", PASSWORD, ca_file=self.cert)
        self.runner = SyncRunner(self.client, self.cache, Schedule(10, 40, 30))
        self.worker = PlannedWorker(self.runner, self.store)

    def http(self, server, path, user, method="GET", fields=None, tls=False):
        token = base64.b64encode((user + ":" + PASSWORD).encode()).decode()
        headers = {"Authorization": "Basic " + token}
        conn = (http.client.HTTPSConnection("127.0.0.1", server.server_port, timeout=5,
                    context=ssl.create_default_context(cafile=self.cert))
                if tls else http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5))
        try:
            body = urlencode(fields) if fields is not None else None
            if fields is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def start_tls_http(self, server):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, self.key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        return self.start(server)

    def start_ldap(self):
        password_file = self.folder / "ldap-password"
        password_file.write_text(PASSWORD)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env = dict(os.environ, DIRECTORY_DB=self.cache.path, DIRECTORY_REGION="US",
                   LDAP_LISTEN="127.0.0.1", LDAP_PORT=str(port),
                   LDAP_PASSWORD_FILE=str(password_file), LDAP_TLS_CERT=self.cert,
                   LDAP_TLS_KEY=self.key)
        process = subprocess.Popen([sys.executable, "-m", "bridge.ldap_service"], env=env)

        def stop():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.addCleanup(stop)

        for _ in range(100):
            if process.poll() is not None:
                self.fail("LDAPS process exited")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            self.fail("LDAPS startup timeout")
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=self.cert, valid_names=["localhost"])
        return Server("localhost", port=port, use_ssl=True, tls=tls, connect_timeout=3)

    def check_all(self, ldap, gigaset, admin, first, number, absent=None):
        self.assertTrue(ldap.search(BASE_DN, "(objectClass=person)",
                                    attributes=["givenName", "telephoneNumber"]))
        self.assertEqual(len(ldap.entries), 1)
        self.assertEqual(ldap.entries[0].givenName.value, first)
        self.assertEqual(ldap.entries[0].telephoneNumber.value, number)
        code, raw = self.http(gigaset, "/gigaset/search?command=get_list&ln=Example", "reader", tls=True)
        self.assertEqual(code, 200)
        entry = ET.fromstring(raw).find("entry")
        self.assertEqual(entry.findtext("fn"), first)
        self.assertEqual(entry.findtext("hm"), number)
        code, raw = self.http(admin, "/contacts", "admin", tls=True)
        self.assertEqual(code, 200)
        self.assertIn((first + " Example").encode(), raw)
        self.assertIn(number.encode(), raw)
        code, raw = self.http(admin, "/export.vcf", "admin", tls=True)
        self.assertEqual(code, 200)
        self.assertIn(number.encode(), raw)
        if absent:
            self.assertNotIn(absent.encode(), raw)

    def test_real_session_reuse_csrf_rotation_and_expiry(self):
        self.assertTrue(self.runner.run_once())
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.upstream.logins, 1)
        self.assertEqual(self.upstream.contacts_calls, 2)
        self.upstream.valid_token = "expired"
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.upstream.logins, 2)
        self.assertEqual(self.upstream.contacts_calls, 4)
        self.assertEqual(self.upstream.other_requests, 0)

    def test_untrusted_certificate_and_redirect_rejected(self):
        untrusted = TalkClient(self.url, "synthetic-service", PASSWORD)
        with self.assertRaises(TalkError):
            untrusted.contacts()
        self.assertEqual(self.upstream.logins, 0)
        self.upstream.mode = "redirect"
        with self.assertRaises(TalkError):
            self.client.contacts()
        self.assertEqual(self.upstream.other_requests, 0)

    def test_managed_talk_verified_before_save_and_reloaded(self):
        root = self.folder / "managed"
        for service in ("talk", "polycom", "gigaset", "ldap"):
            (root / service).mkdir(parents=True)
        admin = self.start_tls_http(AdminServer(
            ("127.0.0.1", 0), self.directory, self.store, self.runner.schedule,
            "admin", PASSWORD.encode(), secrets_root=root))
        form = {"csrf": admin.csrf, "service": "talk", "intent": "test",
                "url": self.url, "username": "synthetic-service", "password": PASSWORD,
                "ca_pem": Path(self.cert).read_text()}
        path = root / "talk" / "settings.json"
        def post(fields):
            return self.http(admin, "/secrets/save", "admin", "POST", fields, tls=True)
        self.assertEqual(post({**form, "ca_pem": ""})[0], 400)
        self.assertFalse(path.exists())
        self.assertEqual(post(form)[0], 200)
        self.assertFalse(path.exists())
        self.assertEqual(self.cache.status()["contacts"], 0)
        code, page = post({**form, "intent": "save"})
        self.assertEqual(code, 200)
        self.assertNotIn(PASSWORD.encode(), page)
        previous = path.read_bytes()
        self.assertEqual(post({**form, "intent": "save", "password": "incorrect"})[0], 400)
        self.assertEqual(path.read_bytes(), previous)
        self.assertEqual(post({**form, "intent": "save", "url": "http://localhost"})[0], 400)
        self.assertEqual(path.read_bytes(), previous)
        self.assertEqual(post({**form, "intent": "save", "password": "", "url": "https://other.example.test"})[0], 400)
        runner = SyncRunner(ReloadingTalkClient(path, 5), self.cache)
        self.assertTrue(runner.run_once())
        self.assertEqual(self.cache.status()["contacts"], 1)
        self.assertEqual(self.upstream.other_requests, 0)
        path.write_text("invalid json")
        self.assertFalse(runner.run_once())
        self.assertEqual(self.cache.status()["contacts"], 1)

    def test_full_flow_and_continuity(self):
        admin = self.start_tls_http(AdminServer(
            ("127.0.0.1", 0), self.directory, self.store, self.runner.schedule,
            "admin", PASSWORD.encode()))
        gigaset = self.start_tls_http(GigasetServer(
            ("127.0.0.1", 0), self.directory, "reader", PASSWORD.encode()))
        ldap = Connection(self.start_ldap(), user=BIND_DN, password=PASSWORD, receive_timeout=5)
        self.addCleanup(ldap.unbind)
        self.assertTrue(ldap.bind(), ldap.result)
        code, page = self.http(admin, "/synchronization", "admin", tls=True)
        self.assertEqual(code, 200)
        csrf = re.search(rb'name="csrf" value="([^"]+)"', page).group(1).decode()

        def refresh():
            code, _ = self.http(admin, "/sync/request", "admin", "POST", {"csrf": csrf}, tls=True)
            self.assertEqual(code, 303)
            self.assertTrue(self.worker.tick())

        self.assertFalse(self.worker.tick())
        refresh()
        self.check_all(ldap, gigaset, admin, "Alex", "+12025550101")
        initial = self.cache.sync_status()["last_success"]

        for mode in ("outage", "invalid", "empty"):
            with self.subTest(mode=mode):
                self.upstream.mode = mode
                refresh()
                self.assertEqual(self.cache.sync_status()["last_result"], "failure")
                self.assertEqual(self.cache.sync_status()["last_success"], initial)
                self.check_all(ldap, gigaset, admin, "Alex", "+12025550101")

        self.upstream.mode = "ok"
        self.upstream.valid_token = "expired"
        self.upstream.data = sample("Robin", "+12025550102")
        refresh()
        self.assertEqual(self.cache.sync_status()["last_result"], "success")
        self.check_all(ldap, gigaset, admin, "Robin", "+12025550102", absent="+12025550101")

        reopened = Cache(self.cache.path)
        self.assertEqual(Directory(reopened).snapshot()[0].first_name, "Robin")
        self.assertEqual(PlanStore(reopened).get()[0].mode, "manual")
        self.assertEqual(self.upstream.other_requests, 0)
        self.assertNotIn(PASSWORD, str(reopened.sync_status()))
