"""Optional read-only HTTP(S) provisioning endpoint for allowlisted Polycom phones."""
import base64
import binascii
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import ssl
import threading

from .activity import record
from .cache import Cache
from .directory import Directory
from .digest_auth import DigestAuth, REALM
from .managed_secrets import read_settings, service_path
from .polycom import device, render_directory, settings_xml, master_xml, ExportError

PATH = re.compile(r"/([0-9a-fA-F]{12})(-directory\.xml|-directory-settings\.cfg|\.cfg)")


class PolycomServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, directory, username, password, *, managed_path=None):
        if not username or ":" in username or not password:
            raise ValueError("Dedicated provisioning credentials are required")
        self.directory = directory
        self.expected = username.encode("utf-8") + b":" + password
        self.digest = DigestAuth(username, password)
        self.baseline = (username, password)
        self.current = self.baseline
        self.managed_path = managed_path
        self.auth_lock = threading.Lock()
        super().__init__(address, PolycomHandler)

    def auth_snapshot(self):
        with self.auth_lock:
            if self.managed_path:
                settings = read_settings(self.managed_path, "polycom")
                pair = (settings["username"], settings["password"].encode()) if settings else self.baseline
                if pair != self.current:
                    self.expected = pair[0].encode("utf-8") + b":" + pair[1]
                    self.digest = DigestAuth(*pair)
                    self.current = pair
            return self.expected, self.digest

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(10)
        return conn, addr

    def handle_error(self, request, client_address):
        pass


class PolycomHandler(BaseHTTPRequestHandler):
    server_version = "DirectoryBridge"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def auth_status(self):
        header = self.headers.get("Authorization", "")
        if not header:
            return "challenge"
        scheme, _, token = header.partition(" ")
        if len(token) > 4096:
            return "invalid"
        if scheme.lower() == "digest":
            return self.request_digest.verify(token, self.command, self.path)
        if scheme.lower() != "basic":
            return "invalid"
        try:
            return "ok" if hmac.compare_digest(base64.b64decode(token, validate=True), self.request_expected) else "invalid"
        except (ValueError, binascii.Error):
            return "invalid"

    def send_body(self, status, body=b"", *, action=None, mac=None, count=None, xml=False, head=False, auth_status=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/xml; charset=utf-8" if xml else "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 401:
            # Digest first for legacy clients; Basic remains available to VVX.
            self.send_header("WWW-Authenticate", self.request_digest.challenge(stale=auth_status == "stale"))
            self.send_header("WWW-Authenticate", f'Basic realm="{REALM}"')
        self.end_headers()
        if not head:
            self.wfile.write(body)
        if action and (not head or status == 401):
            record(self.server.directory.cache, "polycom", action,
                   "started" if auth_status in ("challenge", "stale") else "success" if status == 200 else "denied" if status in (401, 403, 405) else "limited" if status == 409 else "failure",
                   source=self.client_address[0], code=status, count=count, device_mac=mac)

    def serve_file(self, head=False):
        match = PATH.fullmatch(self.path) if len(self.path) <= 128 else None
        try:
            self.request_expected, self.request_digest = self.server.auth_snapshot()
        except (ValueError, OSError):
            self.send_body(503, b"Service unavailable")
            return
        auth_status = self.auth_status()
        if auth_status != "ok":
            self.send_body(401, b"Authentication required", action="auth", head=head,
                           auth_status=auth_status, mac=match.group(1).lower() if match else None)
            return
        if not match:
            self.send_body(404, b"Not found", head=head)
            return
        mac, suffix = match.group(1).lower(), match.group(2)
        action = "download" if suffix == "-directory.xml" else "config"
        try:
            settings = device(self.server.directory.cache, mac)
        except ValueError:
            settings = None
        except Exception:
            self.send_body(503, b"Service unavailable", action=action, head=head)
            return
        if not settings or not settings["enabled"]:
            self.send_body(404, b"Not found", action=action, mac=mac if settings else None, head=head)
            return
        try:
            count = None
            if suffix == "-directory.xml":
                body, count, _ = render_directory(self.server.directory, settings)
            elif suffix == "-directory-settings.cfg":
                body = settings_xml(settings)
            elif settings["standalone"]:
                body = master_xml(settings)
            else:
                self.send_body(404, b"Not found", head=head)
                return
        except ExportError as exc:
            self.send_body(409, b"Directory unavailable: verify capacity and dial format",
                           action=action, mac=mac, count=exc.count, head=head)
            return
        except Exception:
            self.send_body(503, b"Service unavailable", action=action, mac=mac, head=head)
            return
        self.send_body(200, body, action=action, mac=mac, count=count, xml=True, head=head)

    def do_GET(self):
        self.serve_file()

    def do_HEAD(self):
        self.serve_file(head=True)

    def deny_write(self):
        self.send_body(405, b"Read-only endpoint", action="write")

    do_POST = do_PUT = do_DELETE = do_PATCH = deny_write


def main():
    os.umask(0o077)
    directory = Directory(Cache(os.environ["DIRECTORY_DB"]), os.environ.get("DIRECTORY_REGION"))
    password = Path(os.environ["POLYCOM_PASSWORD_FILE"]).read_bytes().rstrip(b"\r\n")
    host = os.environ.get("POLYCOM_LISTEN", "127.0.0.1")
    port = int(os.environ.get("POLYCOM_PORT", "8082"))
    cert, key = os.environ.get("POLYCOM_TLS_CERT"), os.environ.get("POLYCOM_TLS_KEY")
    if bool(cert) != bool(key):
        raise ValueError("Both TLS certificate and key are required")
    if not cert and host != "127.0.0.1" and os.environ.get("POLYCOM_ALLOW_PLAINTEXT") != "1":
        raise ValueError("Non-loopback HTTP requires explicit opt-in")
    with PolycomServer((host, port), directory, os.environ.get("POLYCOM_USERNAME", "polycom"), password, managed_path=service_path()) as server:
        if cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
