"""Optional read-only HTTP(S) provisioning endpoint for allowlisted Polycom phones."""
import base64
import binascii
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import ssl

from .activity import record
from .cache import Cache
from .directory import Directory
from .polycom import device, render_directory, settings_xml, master_xml, ExportError

PATH = re.compile(r"/([0-9a-fA-F]{12})(-directory\.xml|-directory-settings\.cfg|\.cfg)")


class PolycomServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, directory, username, password):
        if not username or ":" in username or not password:
            raise ValueError("Dedicated provisioning credentials are required")
        self.directory = directory
        self.expected = username.encode("utf-8") + b":" + password
        super().__init__(address, PolycomHandler)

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

    def authorized(self):
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic" or len(token) > 4096:
            return False
        try:
            return hmac.compare_digest(base64.b64decode(token, validate=True), self.server.expected)
        except (ValueError, binascii.Error):
            return False

    def send_body(self, status, body=b"", *, action=None, mac=None, count=None, xml=False, head=False):
        self.send_response(status)
        self.send_header("Content-Type", "application/xml; charset=utf-8" if xml else "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="Polycom directory"')
        self.end_headers()
        if not head:
            self.wfile.write(body)
        if action and not head:
            record(self.server.directory.cache, "polycom", action,
                   "success" if status == 200 else "denied" if status in (401, 403, 405) else "limited" if status == 409 else "failure",
                   source=self.client_address[0], code=status, count=count, device_mac=mac)

    def serve_file(self, head=False):
        match = PATH.fullmatch(self.path) if len(self.path) <= 128 else None
        if not self.authorized():
            self.send_body(401, b"Authentication required", action="download" if match else None, head=head)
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
    with PolycomServer((host, port), directory, os.environ.get("POLYCOM_USERNAME", "polycom"), password) as server:
        if cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
