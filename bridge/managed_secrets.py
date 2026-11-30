"""Private, per-service credential overrides. Never store secrets in SQLite."""
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

SERVICES = ("talk", "polycom", "gigaset", "ldap")
MAX_SETTINGS = 65536


def enabled():
    return os.environ.get("MANAGED_SECRETS", "0") == "1"


def validate(service, value):
    if service not in SERVICES or not isinstance(value, dict):
        raise ValueError("Invalid service settings")
    keys = {"username", "password"}
    if service == "talk":
        keys |= {"url", "ca_pem"}
    elif service in ("gigaset", "ldap"):
        keys.add("required")
    if set(value) != keys:
        raise ValueError("Invalid credential fields")
    username, password = value["username"], value["password"]
    for field in (username, password):
        if not isinstance(field, str) or any(ord(c) < 32 or ord(c) == 127 for c in field):
            raise ValueError("Invalid credential characters")
    if not username or len(username.encode("utf-8")) > 256 or len(password.encode("utf-8")) > 512:
        raise ValueError("Invalid credential length")
    if service in ("polycom", "gigaset") and ":" in username:
        raise ValueError("Invalid HTTP username")
    if service in ("gigaset", "ldap"):
        if type(value["required"]) is not bool:
            raise ValueError("Invalid authentication policy")
        if not value["required"] and password:
            raise ValueError("Anonymous mode does not store a password")
    if value.get("required", True) and not password:
        raise ValueError("Password required")
    if service == "polycom" and (not 12 <= len(password) <= 30 or
                                any(not 33 <= ord(c) <= 126 for c in password)):
        raise ValueError("Polycom password must use 12-30 printable ASCII characters")
    if service in ("gigaset", "ldap") and value["required"] and len(password) < 12:
        raise ValueError("Use a password of at least 12 characters")
    if service == "talk":
        url, ca = value["url"], value["ca_pem"]
        if not isinstance(url, str) or len(url) > 1024 or any(ord(c) <= 32 for c in url):
            raise ValueError("Invalid HTTPS origin")
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError("Invalid HTTPS origin")
        _ = parsed.port
        if not isinstance(ca, str) or len(ca) > 16000:
            raise ValueError("Invalid CA certificate")
        if ca and ("-----BEGIN CERTIFICATE-----" not in ca or "PRIVATE KEY" in ca):
            raise ValueError("Only public CA certificates are accepted")
    return value


def read_settings(path, service):
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(MAX_SETTINGS + 1)
    except FileNotFoundError:
        return None
    if len(raw) > MAX_SETTINGS:
        raise ValueError("Settings too large")
    return validate(service, json.loads(raw))


def write_settings(path, service, value):
    validate(service, value)
    path = Path(path)
    raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_SETTINGS:
        raise ValueError("Settings too large")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".settings-", delete=False) as handle:
            tmp = Path(handle.name)
            os.fchmod(handle.fileno(), 0o600)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def service_path():
    return Path(os.environ.get("MANAGED_SETTINGS_FILE", "/run/managed/settings.json")) if enabled() else None
