import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bridge.import_secrets import import_existing
from bridge.managed_secrets import read_settings, write_settings


class ImportSecretsTests(unittest.TestCase):
    def test_import_preserves_credentials_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy, managed = root / "legacy", root / "managed"
            for service in ("talk", "polycom", "gigaset", "ldap"):
                (legacy / service).mkdir(parents=True)
                (managed / service).mkdir(parents=True)
            (legacy / "talk" / "password").write_text("synthetic-talk-password\n")
            (legacy / "polycom" / "password").write_text("0123456789abcdef0123456789abcd\n")
            (legacy / "talk" / "ca.pem").write_text("-----BEGIN CERTIFICATE-----\nsynthetic\n-----END CERTIFICATE-----")
            env = {"TALK_USERNAME": "synthetic-service", "TALK_URL": "https://talk.example.test",
                   "TALK_CA_FILE": "/run/config/ca.pem", "GIGASET_AUTH_REQUIRED": "0", "LDAP_AUTH_REQUIRED": "1"}
            with patch.dict(os.environ, env, clear=True):
                result = dict(import_existing(legacy, managed))
                self.assertEqual(result["talk"], "imported")
                self.assertEqual(result["ldap"], "optional service has no password file")
                self.assertEqual(read_settings(managed / "talk/settings.json", "talk")["password"], "synthetic-talk-password")
                self.assertIn("BEGIN CERTIFICATE", read_settings(managed / "talk/settings.json", "talk")["ca_pem"])
                self.assertFalse(read_settings(managed / "gigaset/settings.json", "gigaset")["required"])
                path = managed / "polycom/settings.json"
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                write_settings(path, "polycom", {"username": "polycom", "password": "synthetic-rotated"})
                self.assertEqual(dict(import_existing(legacy, managed))["polycom"], "already managed")
                self.assertEqual(read_settings(path, "polycom")["password"], "synthetic-rotated")

    def test_invalid_candidate_does_not_import_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy, managed = root / "legacy", root / "managed"
            for service in ("talk", "polycom", "gigaset", "ldap"):
                (legacy / service).mkdir(parents=True)
                (managed / service).mkdir(parents=True)
            (legacy / "talk/password").write_text("synthetic-talk-password")
            (legacy / "polycom/password").write_text("x" * 32)
            with patch.dict(os.environ, {"TALK_USERNAME": "synthetic-service", "TALK_URL": "https://talk.example.test", "GIGASET_AUTH_REQUIRED": "0"}, clear=True):
                with self.assertRaises(ValueError):
                    import_existing(legacy, managed)
                self.assertFalse((managed / "talk/settings.json").exists())
