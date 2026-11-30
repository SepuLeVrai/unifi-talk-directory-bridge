"""Gigaset online phonebook adapter. No external directory lookups."""
import base64
import binascii
import hmac
import os
import re
import ssl
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET

from .activity import record, record_connection
from .auth import auth_required
from .managed_secrets import read_settings, service_path
from .cache import Cache
from .directory import Directory, digits, fold, parse_number
import phonenumbers

MAX_PAGE = 100
MAX_TOTAL = 2048


def xml_text(value):
    # XML 1.0 excludes some control characters, even when escaped.
    return "".join(c for c in value if ord(c) in (9, 10, 13)
                   or 0x20 <= ord(c) <= 0xD7FF
                   or 0xE000 <= ord(c) <= 0xFFFD
                   or 0x10000 <= ord(c) <= 0x10FFFF)


def name_matches(value, query):
    if not query or query == "*":
        return True
    pattern = ".*".join(re.escape(fold(part)) for part in query.split("*"))
    return re.fullmatch(pattern + ".*", fold(value), re.DOTALL) is not None


def number_matches(phone, query, region):
    q = digits(query)
    if not q:
        return False
    parsed = parse_number(query, region)
    if parsed and phone.e164:
        if phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164) == phone.e164:
            return True
    variants = {digits(v) for v in (phone.raw, phone.e164, phone.national) if v}
    if phone.e164:
        variants.add("00" + digits(phone.e164))
    return q in variants


def contact_entries(contact):
    # Gigaset has one home and one mobile slot per entry. Split additional
    # distinct numbers across entries instead of silently discarding them.
    fixed, mobile = [], []
    seen = set()
    for phone in contact.phones:
        if phone.dial in seen:
            continue
        seen.add(phone.dial)
        target = mobile if phone.label.casefold() in ("mobile", "cell", "cellular") else fixed
        target.append(phone.dial)
    for i in range(max(len(fixed), len(mobile))):
        entry = {"ln": contact.last_name or (contact.organization if not contact.first_name else ""),
                 "fn": contact.first_name}
        if i < len(fixed):
            entry["hm"] = fixed[i]
        if i < len(mobile):
            entry["mb"] = mobile[i]
        yield entry


def bounded_int(params, key, default, low, high):
    raw = params.get(key, str(default))
    if not re.fullmatch(r"-?[0-9]{1,9}", raw):
        raise ValueError("Invalid pagination")
    n = int(raw)
    if n < low:
        raise ValueError("Invalid pagination")
    return min(n, high)


def serialize(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def error_xml(code, message):
    root = ET.Element("error", {"response": "get_list", "type": "pb"})
    ET.SubElement(root, "errorid").text = str(code)
    ET.SubElement(root, "message").text = message
    return serialize(root)


def search_xml(directory, params):
    if params.get("command") != "get_list" or params.get("type", "pb") != "pb":
        return error_xml(2, "Unsupported request")
    if params.get("id", "*") not in ("", "*"):
        return error_xml(2, "Unsupported entry identifier")
    if any(len(v) > 256 for v in params.values()):
        return error_xml(2, "Invalid parameter")
    try:
        first = bounded_int(params, "first", 1, 0, MAX_TOTAL + 1)
        last = bounded_int(params, "last", 0, -1, MAX_TOTAL + 1)
        count = bounded_int(params, "count", 16, 1, MAX_PAGE)
        limit = bounded_int(params, "limit", MAX_TOTAL, 1, MAX_TOTAL)
        if params.get("first", "0") != "0" and last != 0:
            raise ValueError("Conflicting pagination")
    except ValueError:
        return error_xml(2, "Invalid pagination")

    reverse = params.get("hm", "")
    reverse = reverse if reverse not in ("", "*") else ""
    # The cache has no postal addresses. Do not silently ignore an address
    # constraint and return unrelated people.
    unsupported = any(params.get(k, "") not in ("", "*") for k in ("ct", "st", "zc", "co", "nr"))
    entries = []
    if not unsupported:
        for contact in directory.snapshot():
            if not contact.phones:
                continue
            if reverse and not any(number_matches(p, reverse, directory.region) for p in contact.phones):
                continue
            if not all(name_matches(value, params.get(key, "")) for key, value in (
                ("ln", contact.last_name or (contact.organization if not contact.first_name else "")),
                ("fn", contact.first_name), ("cpn", contact.organization))):
                continue
            for entry in contact_entries(contact):
                if reverse:
                    # Return only the entry carrying the matched dial number.
                    matched = {p.dial for p in contact.phones if number_matches(p, reverse, directory.region)}
                    if not matched.intersection((entry.get("hm"), entry.get("mb"))):
                        continue
                entries.append(entry)
                if len(entries) >= limit:
                    break
            if len(entries) >= limit:
                break

    total = len(entries)
    if last == -1:
        start = max(0, total - count)
    elif last > 0:
        end = min(last, total)
        start = max(0, end - count)
        count = end - start
    else:
        start = max(0, first - 1)
    page = entries[start:start + count]
    root = ET.Element("list", {"response": "get_list", "type": "pb", "total": str(total)})
    if page:
        root.set("first", str(start + 1))
        root.set("last", str(start + len(page)))
    elif not total:
        root.set("notfound", "phonenumber" if reverse else "name")
    for entry in page:
        node = ET.SubElement(root, "entry")
        for field, value in entry.items():
            if value:
                ET.SubElement(node, field).text = xml_text(value)
    return serialize(root)


class GigasetServer(HTTPServer):
    allow_reuse_address = True

    def __init__(self, address, directory, username=None, password=None, *, require_auth=True, managed_path=None):
        if require_auth and (not username or ":" in username or not password):
            raise ValueError("Dedicated directory credentials are required")
        self.directory = directory
        self.expected = username.encode("utf-8") + b":" + password if require_auth else None
        self.auth_required = require_auth
        self.managed_path = managed_path
        super().__init__(address, GigasetHandler)

    def auth_snapshot(self):
        settings = read_settings(self.managed_path, "gigaset") if self.managed_path else None
        if settings is None:
            return self.auth_required, self.expected
        required = settings["required"]
        expected = (settings["username"] + ":" + settings["password"]).encode("utf-8") if required else None
        return required, expected

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(10)
        record_connection(self.directory.cache, "gigaset", addr[0])
        return conn, addr

    def handle_error(self, request, client_address):
        # Never log contact queries, credentials or client details.
        pass


class GigasetHandler(BaseHTTPRequestHandler):
    server_version = "DirectoryBridge"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def authorized(self):
        required, expected = self.server.auth_snapshot()
        if not required:
            return True
        value = self.headers.get("Authorization", "")
        scheme, _, token = value.partition(" ")
        if scheme.lower() != "basic" or len(token) > 4096:
            return False
        try:
            supplied = base64.b64decode(token, validate=True)
        except (ValueError, binascii.Error):
            return False
        return hmac.compare_digest(supplied, expected)

    def send_body(self, status, body, content_type="text/plain; charset=utf-8", challenge=False, query_kind=None):
        outcome = "success" if status == 200 else "denied" if status in (401, 403, 405) else "failure"
        count = None
        if status == 200 and content_type.startswith("text/xml"):
            try:
                root = ET.fromstring(body)
                if root.tag == "list":
                    count = len(root.findall("entry"))
                else:
                    outcome = "failure"
            except ET.ParseError:
                outcome = "failure"
        record(self.server.directory.cache, "gigaset",
               "search" if self.command == "GET" else "write",
               outcome, source=self.client_address[0], code=status, count=count, query_kind=query_kind)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if challenge:
            self.send_header("WWW-Authenticate", 'Basic realm="Directory"')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            authorized = self.authorized()
        except (ValueError, OSError):
            self.send_body(503, b"Service unavailable")
            return
        if not authorized:
            self.send_body(401, b"Authentication required", challenge=True)
            return
        if len(self.path) > 4096:
            self.send_body(414, b"Request too long")
            return
        query_kind = None
        try:
            target = urlsplit(self.path)
            if target.path != "/gigaset/search":
                self.send_body(404, b"Not found")
                return
            args = parse_qs(target.query, keep_blank_values=True, max_num_fields=40)
            if any(len(values) != 1 for values in args.values()):
                raise ValueError("Duplicate query parameter")
            params = {k: v[0] for k, v in args.items()}
            number = params.get("hm", "") not in ("", "*")
            name = any(params.get(k, "") not in ("", "*") for k in ("ln", "fn", "cpn"))
            query_kind = ("mixed" if name and number else "number" if number else
                          "name" if name else "browse") if params.get("command") == "get_list" else "other"
            data = search_xml(self.server.directory, params)
        except ValueError:
            data = error_xml(2, "Invalid query")
        except Exception:
            self.send_body(503, error_xml(6, "Service unavailable"), "text/xml; charset=utf-8")
            return
        self.send_body(200, data, "text/xml; charset=utf-8", query_kind=query_kind)

    def do_POST(self):
        self.send_body(405, b"Read-only endpoint")


def main():
    os.umask(0o077)
    directory = Directory(Cache(os.environ["DIRECTORY_DB"]), os.environ.get("DIRECTORY_REGION"))
    required = auth_required("GIGASET_AUTH_REQUIRED")
    username = os.environ["GIGASET_USERNAME"] if required else None
    password = Path(os.environ["GIGASET_PASSWORD_FILE"]).read_bytes().rstrip(b"\r\n") if required else None
    host = os.environ.get("GIGASET_LISTEN", "127.0.0.1")
    port = int(os.environ.get("GIGASET_PORT", "8080"))
    cert, key = os.environ.get("GIGASET_TLS_CERT"), os.environ.get("GIGASET_TLS_KEY")
    if bool(cert) != bool(key):
        raise ValueError("Both TLS certificate and key are required")
    if not cert and host != "127.0.0.1" and os.environ.get("GIGASET_ALLOW_PLAINTEXT") != "1":
        raise ValueError("Non-loopback plaintext HTTP requires explicit opt-in")
    with GigasetServer((host, port), directory, username, password, require_auth=required, managed_path=service_path()) as server:
        if cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
