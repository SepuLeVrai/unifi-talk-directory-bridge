"""Minimal UniFi OS session client. Only the contacts endpoint is read."""
import http.cookiejar
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 16 * 1024 * 1024


class TalkError(Exception):
    """A sanitized synchronization failure."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward credentials or session headers to a redirect target.
        return None


class TalkClient:
    def __init__(self, base_url, username, password, ca_file=None, timeout=15, ca_data=None):
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError("TALK_URL must be an HTTPS origin")
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        context = ssl.create_default_context(cafile=ca_file)
        if ca_data:
            context.load_verify_locations(cadata=ca_data)
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(self.jar),
            NoRedirect(),
        )
        self.csrf = None

    def _request(self, path, method="GET", payload=None):
        headers = {"Accept": "application/json"}
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path, data=body, headers=headers, method=method
        )
        with self.opener.open(request, timeout=self.timeout) as response:
            if response.status != 200:
                raise TalkError("Unexpected HTTP status")
            self.csrf = (response.headers.get("X-Updated-CSRF-Token")
                         or response.headers.get("X-CSRF-Token") or self.csrf)
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise TalkError("Response exceeds size limit")
            return json.loads(raw)

    def login(self):
        self.jar.clear()
        self.csrf = None
        data = self._request("/api/auth/login", "POST", {
            "username": self.username, "password": self.password
        })
        if not self.csrf and isinstance(data, dict):
            token = data.get("csrf_token")
            self.csrf = token if isinstance(token, str) else None
        if not any(cookie.name == "TOKEN" for cookie in self.jar):
            raise TalkError("Login did not establish a session")

    def contacts(self):
        try:
            if not any(cookie.name == "TOKEN" for cookie in self.jar):
                self.login()
            try:
                return self._request("/proxy/talk/api/contacts")
            except urllib.error.HTTPError as error:
                if error.code != 401:
                    raise
                self.login()
                return self._request("/proxy/talk/api/contacts")
        except urllib.error.HTTPError as error:
            raise TalkError("UniFi HTTP error: {}".format(error.code)) from None
        except (OSError, ValueError) as error:
            raise TalkError("Transport, TLS or JSON error: {}".format(type(error).__name__)) from None
