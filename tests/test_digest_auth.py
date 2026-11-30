import hashlib
import unittest
from unittest.mock import patch

from bridge.digest_auth import DigestAuth, REALM, NONCE_TTL


def digest_token(nonce, uri="/020000000001-directory.xml", method="GET",
                 password="synthetic-password", nc="00000001", cnonce="synthetic-cnonce"):
    def h(value):
        return hashlib.md5(value.encode(), usedforsecurity=False).hexdigest()
    a1 = h("polycom:" + REALM + ":" + password)
    a2 = h(method + ":" + uri)
    response = h(":".join((a1, nonce, nc, cnonce, "auth", a2)))
    return (f'username="polycom", realm="{REALM}", nonce="{nonce}", uri="{uri}", '
            f'response="{response}", algorithm=MD5, qop=auth, nc={nc}, cnonce="{cnonce}"')


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.now = 1700000000
        self.auth = DigestAuth("polycom", b"synthetic-password", clock=lambda: self.now)
        self.uri = "/020000000001-directory.xml"

    def test_digest_nonce_and_replay(self):
        nonce = self.auth.nonce()
        token = digest_token(nonce)
        self.assertEqual(self.auth.verify(token, "GET", self.uri), "ok")
        self.assertEqual(self.auth.verify(token, "GET", self.uri), "invalid")
        self.assertEqual(self.auth.verify(digest_token(nonce, nc="00000002"), "GET", self.uri), "ok")
        self.now += NONCE_TTL
        self.assertEqual(self.auth.verify(digest_token(nonce, nc="00000003"), "GET", self.uri), "stale")
        self.assertIn("stale=true", self.auth.challenge(stale=True))

    def test_reject_wrong_credentials_uri_method_and_nonce(self):
        nonce = self.auth.nonce()
        token = digest_token(nonce)
        for invalid, method, uri in (
            (digest_token(nonce, password="wrong"), "GET", self.uri),
            (token, "HEAD", self.uri),
            (token, "GET", "/other"),
            (digest_token(nonce[:-1] + ("0" if nonce[-1] != "0" else "1")), "GET", self.uri),
            (token + ', username="polycom"', "GET", self.uri),
            (token.replace("qop=auth", "qop=auth-int"), "GET", self.uri),
            (digest_token(nonce, nc="00000000"), "GET", self.uri),
            (token.replace("algorithm=MD5", "algorithm=SHA-256"), "GET", self.uri),
            ("malformed", "GET", self.uri),
        ):
            self.assertEqual(self.auth.verify(invalid, method, uri), "invalid")
        self.assertEqual(self.auth.verify(token, "GET", self.uri), "ok")

    def test_replay_cache_is_bounded_and_expires(self):
        with patch("bridge.digest_auth.MAX_REPLAY_KEYS", 1):
            nonce = self.auth.nonce()
            token = digest_token(nonce)
            self.assertEqual(self.auth.verify(token, "GET", self.uri), "ok")
            self.assertEqual(self.auth.verify(digest_token(nonce, cnonce="another"), "GET", self.uri), "invalid")
            self.assertEqual(self.auth.verify(token, "GET", self.uri), "invalid")
            self.now += NONCE_TTL
            self.assertEqual(self.auth.verify(digest_token(self.auth.nonce()), "GET", self.uri), "ok")
