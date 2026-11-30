"""One-time local migration of existing deployment credentials to managed files."""
import os
from pathlib import Path

from .auth import auth_required
from .ldap_service import BIND_DN
from .managed_secrets import SERVICES, read_settings, validate, write_settings


def import_existing(legacy, managed):
    legacy, managed = Path(legacy), Path(managed)
    pending = []
    skipped = []
    for service in SERVICES:
        path = managed / service / "settings.json"
        if read_settings(path, service) is not None:
            skipped.append((service, "already managed"))
            continue
        required = auth_required(service.upper() + "_AUTH_REQUIRED") if service in ("ldap", "gigaset") else True
        username = {
            "talk": os.environ.get("TALK_USERNAME", ""),
            "polycom": os.environ.get("POLYCOM_USERNAME", "polycom"),
            "gigaset": os.environ.get("GIGASET_USERNAME", "reader"),
            "ldap": BIND_DN,
        }[service]
        password_file = legacy / service / "password"
        if required and service == "ldap" and not password_file.is_file():
            skipped.append((service, "optional service has no password file"))
            continue
        password = password_file.read_text(encoding="utf-8").rstrip("\r\n") if required else ""
        value = {"username": username, "password": password}
        if service in ("ldap", "gigaset"):
            value["required"] = required
        if service == "talk":
            ca_file = os.environ.get("TALK_CA_FILE", "")
            ca = ""
            if ca_file:
                source = Path(ca_file)
                if not source.is_absolute() or not source.is_relative_to("/run/config") or ".." in source.parts:
                    raise ValueError("Unsupported legacy CA path")
                ca = (legacy / "talk" / source.relative_to("/run/config")).read_text(encoding="utf-8")
            value.update(url=os.environ["TALK_URL"], ca_pem=ca)
        validate(service, value)
        pending.append((service, path, value))
    # Validate all candidates before writing any. Existing managed settings
    # are never overwritten; run only while the project is stopped.
    for service, path, value in pending:
        write_settings(path, service, value)
    return [(service, "imported") for service, _, _ in pending] + skipped


def main():
    os.umask(0o077)
    try:
        results = import_existing("/run/legacy", "/run/managed")
    except (OSError, ValueError, KeyError) as error:
        print("Import failed:", type(error).__name__)
        return 1
    for service, status in results:
        print(service + ": " + status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
