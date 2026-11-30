"""Verify explicitly enabled anonymous reads and secure defaults."""
import http.client
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from ldap3 import Connection, Server, MODIFY_REPLACE, BASE, NONE

from bridge.activity import recent
from bridge.auth import auth_required
from bridge.cache import Cache
from bridge.directory import Directory
from bridge.gigaset_service import GigasetServer
from bridge.ldap_service import DirectoryFactory, BASE_DN


class OptionalAuthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache(str(Path(tmp.name) / "test.sqlite"))
        self.cache.replace([{"uuid": "synthetic-contact", "first_name": "Alex",
                            "last_name": "Example", "phone_numbers": [
                                {"did": "+12025550101", "label": "work"}]}])
        self.directory = Directory(self.cache)

    def test_defaults_and_invalid_values(self):
        with patch.dict(os.environ, {}, clear=True):
            for name in ("LDAP_AUTH_REQUIRED", "GIGASET_AUTH_REQUIRED"):
                self.assertTrue(auth_required(name))
                with patch.dict(os.environ, {name: "0"}):
                    self.assertFalse(auth_required(name))
                with patch.dict(os.environ, {name: "false"}):
                    with self.assertRaises(ValueError):
                        auth_required(name)
        with self.assertRaises(ValueError):
            DirectoryFactory(self.directory)
        with self.assertRaises(ValueError):
            GigasetServer(("127.0.0.1", 0), self.directory)

    def test_anonymous_http_read_and_write_denial(self):
        server = GigasetServer(("127.0.0.1", 0), self.directory, require_auth=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        self.addCleanup(conn.close)
        path = "/gigaset/search?command=get_list&ln=Example"
        conn.request("GET", path)
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(ET.fromstring(response.read()).findtext("entry/hm"), "+12025550101")
        conn.request("POST", path)
        response = conn.getresponse()
        self.assertEqual(response.status, 405)
        response.read()
        rows = recent(self.cache, service="gigaset")
        self.assertEqual([r["outcome"] for r in rows], ["denied", "success"])
        self.assertEqual(rows[1]["result_count"], 1)

    def test_anonymous_ldap_read_and_write_denial_without_password_file(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, DIRECTORY_DB=self.cache.path, LDAP_LISTEN="127.0.0.1",
                   LDAP_PORT=str(port), LDAP_AUTH_REQUIRED="0",
                   LDAP_TLS_CERT="", LDAP_TLS_KEY="")
        env.pop("LDAP_PASSWORD_FILE", None)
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
                self.fail("LDAP process exited")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    break
            except OSError:
                time.sleep(.1)
        else:
            self.fail("LDAP startup timeout")
        server = Server("127.0.0.1", port=port, connect_timeout=3, get_info=NONE)
        for bind in (False, True):
            with self.subTest(bind=bind):
                conn = Connection(server, receive_timeout=3)
                self.addCleanup(conn.unbind)
                if bind:
                    self.assertTrue(conn.bind(), conn.result)
                else:
                    conn.open()
                self.assertTrue(conn.search("", "(objectClass=*)", search_scope=BASE, attributes=["namingContexts"]))
                self.assertEqual(conn.entries[0].namingContexts.value, BASE_DN)
                self.assertTrue(conn.search(BASE_DN, "(objectClass=person)", attributes=["telephoneNumber"]))
                self.assertEqual(conn.entries[0].telephoneNumber.value, "+12025550101")
                dn = conn.entries[0].entry_dn
                self.assertFalse(conn.modify(dn, {"telephoneNumber": [(MODIFY_REPLACE, ["+12025550102"])]}))
                self.assertEqual(conn.result["result"], 53)
                self.assertFalse(conn.delete(dn))
                self.assertEqual(conn.result["result"], 53)
                conn.unbind()
        self.assertEqual(self.directory.snapshot()[0].phones[0].dial, "+12025550101")
        rows = recent(self.cache, service="ldap")
        self.assertEqual(sum(r["action"] == "search" and r["result_count"] == 1 for r in rows), 2)
        self.assertEqual(sum(r["action"] == "discovery" and r["outcome"] == "success" for r in rows), 2)
        self.assertTrue(any(r["action"] == "bind" and r["outcome"] == "success" for r in rows))
        with Connection(server, receive_timeout=3, auto_bind=True) as conn:
            self.assertTrue(conn.search(BASE_DN, "(telephoneNumber=+12025550101)", attributes=["cn"]))
            self.assertTrue(conn.search(BASE_DN, "(sn=Example)", attributes=["cn"]))
        searches = [r for r in recent(self.cache, service="ldap") if r["action"] == "search"]
        self.assertEqual([r["query_kind"] for r in searches[:2]], ["name", "number"])
        self.assertNotIn("+12025550101", str(searches))
