"""Bounded HTTP Digest authentication for legacy provisioning clients."""
import hashlib
import hmac
import re
import secrets
import threading
import time

REALM = "Polycom directory"
NONCE_TTL = 300
MAX_REPLAY_KEYS = 4096
TOKEN = re.compile(r'[ \t]*([A-Za-z][A-Za-z0-9_-]*)[ \t]*=[ \t]*(?:"([^"\\\r\n]*)"|([^, \t\r\n]+))[ \t]*(,|$)')


def md5(value):
    # RFC 2617 compatibility for legacy phones; not a password storage scheme.
    return hashlib.md5(value, usedforsecurity=False).hexdigest()


def parse_fields(value):
    fields = {}
    pos = 0
    while pos < len(value):
        match = TOKEN.match(value, pos)
        if not match:
            return {}
        key, quoted, plain, separator = match.groups()
        key = key.lower()
        if key in fields:
            return {}
        fields[key] = quoted if quoted is not None else plain
        pos = match.end()
        if separator and pos == len(value):
            return {}
    return fields


class DigestAuth:
    def __init__(self, username, password, *, clock=time.time):
        self.username = username
        self.ha1 = md5(username.encode("utf-8") + b":" + REALM.encode() + b":" + password)
        self.clock = clock
        self.key = secrets.token_bytes(32)
        self.lock = threading.Lock()
        self.seen = {}

    def nonce(self):
        payload = str(int(self.clock())) + "." + secrets.token_hex(16)
        signature = hmac.new(self.key, payload.encode(), hashlib.sha256).hexdigest()
        return payload + "." + signature

    def challenge(self, stale=False):
        return (f'Digest realm="{REALM}", nonce="{self.nonce()}", algorithm=MD5, qop="auth"'
                + (", stale=true" if stale else ""))

    def nonce_status(self, nonce):
        if not re.fullmatch(r"[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}", nonce):
            return "invalid", 0
        stamp, random, signature = nonce.split(".")
        expected = hmac.new(self.key, (stamp + "." + random).encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return "invalid", 0
        expires = int(stamp) + NONCE_TTL
        now = self.clock()
        if int(stamp) > now:
            return "invalid", 0
        return ("stale" if now >= expires else "ok"), expires

    def verify(self, token, method, uri):
        if len(token) > 4096:
            return "invalid"
        fields = parse_fields(token)
        if not fields or any(k not in fields for k in
                             ("username", "realm", "nonce", "uri", "response", "qop", "nc", "cnonce")):
            return "invalid"
        if (fields["username"] != self.username or fields["realm"] != REALM
                or fields["uri"] != uri or fields.get("algorithm", "MD5").upper() != "MD5"
                or fields["qop"] != "auth"
                or not re.fullmatch(r"[0-9a-fA-F]{8}", fields["nc"])
                or not re.fullmatch(r"[0-9a-fA-F]{32}", fields["response"])
                or not 1 <= len(fields["cnonce"]) <= 128):
            return "invalid"
        nc = int(fields["nc"], 16)
        if nc == 0:
            return "invalid"
        status, expires = self.nonce_status(fields["nonce"])
        if status == "invalid":
            return status
        ha2 = md5((method + ":" + uri).encode("utf-8"))
        expected = md5(":".join((self.ha1, fields["nonce"], fields["nc"],
                                 fields["cnonce"], "auth", ha2)).encode("utf-8"))
        if not hmac.compare_digest(fields["response"].lower(), expected):
            return "invalid"
        if status == "stale":
            return status
        key = (fields["nonce"], fields["cnonce"])
        with self.lock:
            now = self.clock()
            if now >= expires:
                return "stale"
            self.seen = {k: v for k, v in self.seen.items() if v[1] > now}
            previous = self.seen.get(key)
            if previous and nc <= previous[0]:
                return "invalid"
            if previous is None and len(self.seen) >= MAX_REPLAY_KEYS:
                return "invalid"
            self.seen[key] = (nc, expires)
        return "ok"
