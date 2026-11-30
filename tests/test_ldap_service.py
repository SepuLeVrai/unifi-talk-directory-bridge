import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from ldap3 import Connection, Server, SUBTREE, MODIFY_REPLACE
from bridge.cache import Cache
from bridge.ldap_service import BASE_DN, BIND_DN


class LDAPIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        folder = Path(cls.temp.name)
        cls.cache = Cache(str(folder / "test.sqlite"))
        cls.cache.replace([{
            "uuid": "synthetic-1", "first_name": "Élodie", "last_name": "Example",
            "organization": "Fictional Company", "title": "",
            "phone_numbers": [{"did": "+12025550101", "label": "work"},
                              {"did": "+12025550102", "label": "mobile"}]
        }])
        password_file = folder / "ldap-secret"
        password_file.write_text("synthetic-test-password")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, DIRECTORY_DB=cls.cache.path, LDAP_LISTEN="127.0.0.1",
                   LDAP_PORT=str(port), LDAP_PASSWORD_FILE=str(password_file),
                   LDAP_TLS_CERT="", LDAP_TLS_KEY="")
        cls.process = subprocess.Popen([sys.executable, "-m", "bridge.ldap_service"], env=env)
        cls.addClassCleanup(cls.stop_server)
        cls.server = Server("127.0.0.1", port=port, connect_timeout=2)
        for _ in range(100):
            if cls.process.poll() is not None:
                raise RuntimeError("LDAP process exited")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("LDAP startup timeout")

    @classmethod
    def stop_server(cls):
        cls.process.terminate()
        try:
            cls.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.process.kill()
            cls.process.wait()

    def connection(self):
        c = Connection(self.server, user=BIND_DN, password="synthetic-test-password",
                       receive_timeout=3)
        self.addCleanup(c.unbind)
        self.assertTrue(c.bind(), c.result)
        return c

    def test_name_search_and_multiple_numbers(self):
        c = self.connection()
        self.assertTrue(c.search(BASE_DN, "(&(objectClass=person)(givenName=elodie*))",
                                 SUBTREE, attributes=["cn", "telephoneNumber", "mobile"]))
        self.assertEqual(len(c.entries), 1)
        self.assertEqual(set(c.entries[0].telephoneNumber.values),
                         {"+12025550101", "+12025550102"})
        self.assertEqual(c.entries[0].mobile.value, "+12025550102")

    def test_bad_password(self):
        c = Connection(self.server, user=BIND_DN, password="incorrect")
        self.addCleanup(c.unbind)
        self.assertFalse(c.bind())
        self.assertEqual(c.result["result"], 49)

    def test_anonymous_search_denied(self):
        c = Connection(self.server)
        self.addCleanup(c.unbind)
        c.open()
        self.assertFalse(c.search(BASE_DN, "(objectClass=person)"))
        self.assertEqual(c.result["result"], 50)

    def test_write_denied(self):
        c = self.connection()
        self.assertTrue(c.search(BASE_DN, "(objectClass=person)", attributes=["cn"]))
        dn = c.entries[0].entry_dn
        self.assertFalse(c.modify(dn, {"cn": [(MODIFY_REPLACE, ["Changed"])]}))
        self.assertEqual(c.result["result"], 53)
        self.assertFalse(c.delete(dn))
        self.assertEqual(c.result["result"], 53)
        self.assertFalse(c.add("cn=new," + BASE_DN, ["person"], {"sn": "Example"}))
        self.assertEqual(c.result["result"], 53)
        self.assertTrue(c.search(BASE_DN, "(objectClass=person)", attributes=["cn"]))
        self.assertEqual(c.entries[0].cn.value, "Élodie Example")

    def test_number_filter_and_requested_attributes(self):
        c = self.connection()
        self.assertTrue(c.search(BASE_DN, "(telephoneNumber=+120255501*)", attributes=["sn"]))
        self.assertEqual(len(c.entries), 1)
        self.assertEqual(c.entries[0].sn.value, "Example")
        self.assertNotIn("telephoneNumber", c.entries[0].entry_attributes)
