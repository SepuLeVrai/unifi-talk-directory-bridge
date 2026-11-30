"""Read-only Polycom directory generation and local provisioning registry."""
from contextlib import closing
import re
import sqlite3
import xml.etree.ElementTree as ET

import phonenumbers

from .directory import digits

PROFILES = {"vvx": 500, "soundpoint": 9999}
MAX_DEVICES = 256


class ExportError(ValueError):
    def __init__(self, message, count=None):
        super().__init__(message)
        self.count = count


def normalize_mac(value):
    value = value.strip().lower().replace(":", "").replace("-", "")
    if not re.fullmatch(r"[0-9a-f]{12}", value) or value in ("000000000000", "ffffffffffff"):
        raise ValueError("Invalid MAC address")
    if int(value[:2], 16) & 1:
        raise ValueError("Multicast MAC address")
    return value


def save_device(cache, mac, name, profile, enabled, max_entries, number_format, poll_seconds, standalone):
    mac = normalize_mac(mac)
    name = name.strip().replace(chr(0x2014), "-")
    if not name or len(name) > 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("Invalid name")
    if profile not in PROFILES or not 1 <= max_entries <= PROFILES[profile]:
        raise ValueError("Invalid profile or capacity")
    if number_format not in ("e164", "national", "raw") or not 3600 < poll_seconds <= 604800:
        raise ValueError("Invalid number format or polling interval")
    if enabled not in (0, 1) or standalone not in (0, 1):
        raise ValueError("Invalid option")
    with closing(cache.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM polycom_devices WHERE mac=?", (mac,)).fetchone():
            if db.execute("SELECT COUNT(*) FROM polycom_devices").fetchone()[0] >= MAX_DEVICES:
                raise ValueError("Device limit reached")
        db.execute("""INSERT OR REPLACE INTO polycom_devices
                      VALUES (?,?,?,?,?,?,?,?)""",
                   (mac, name, profile, enabled, max_entries, number_format, poll_seconds, standalone))
    return mac


def devices(cache):
    with closing(cache.connect()) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("""
            SELECT d.*,
              (SELECT MAX(timestamp) FROM activity WHERE device_mac=d.mac AND service='polycom'
                AND action='download' AND outcome='success') AS last_download,
              (SELECT result_count FROM activity WHERE device_mac=d.mac AND service='polycom'
                AND action='download' AND outcome='success' ORDER BY id DESC LIMIT 1) AS last_count,
              (SELECT code FROM activity WHERE device_mac=d.mac AND service='polycom'
                AND action='download' ORDER BY id DESC LIMIT 1) AS last_code
            FROM polycom_devices d ORDER BY name,mac
        """)]


def device(cache, mac):
    with closing(cache.connect()) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM polycom_devices WHERE mac=?", (normalize_mac(mac),)).fetchone()
        return dict(row) if row else None


def clean(value, max_bytes=40):
    value = "".join(c for c in value.replace(chr(0x2014), "-")
                    if ord(c) >= 32 and (ord(c) <= 0xd7ff or 0xe000 <= ord(c) <= 0xfffd or
                                        0x10000 <= ord(c) <= 0x10ffff))
    return value.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")


def dial_value(phone, region, mode):
    if mode == "raw":
        value = phone.raw
    elif mode == "national" and phone.e164 and region:
        parsed = phonenumbers.parse(phone.e164)
        value = digits(phone.national or "") if parsed.country_code == phonenumbers.country_code_for_region(region) else phone.e164
    else:
        value = phone.dial
    # Strip ordinary display formatting only. Preserve extensions and dial strings
    # by rejecting unsupported values rather than changing them silently.
    if re.fullmatch(r"[+0-9 .()\-]+", value):
        value = re.sub(r"[ .()\-]", "", value)
    if not re.fullmatch(r"\+?[0-9*#]+", value) or len(value) > 128:
        raise ExportError("Unsupported dial value; no directory exported")
    return value


def render_directory(directory, settings):
    root = ET.Element("directory")
    items = ET.SubElement(root, "item_list")
    seen = set()
    duplicates = 0
    count = 0
    for contact in directory.snapshot():
        for phone in contact.phones:
            dial = dial_value(phone, directory.region, settings["number_format"])
            if dial in seen:
                duplicates += 1
                continue
            seen.add(dial)
            count += 1
            if count > settings["max_entries"]:
                raise ExportError("Directory exceeds configured device capacity", count)
            item = ET.SubElement(items, "item")
            ET.SubElement(item, "ln").text = clean(contact.last_name or (contact.organization if not contact.first_name else "") or ("Contact" if not contact.first_name else ""))
            ET.SubElement(item, "fn").text = clean(contact.first_name)
            ET.SubElement(item, "ct").text = dial
    if not count:
        raise ExportError("Empty directory refused to protect the phone's local directory", 0)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), count, duplicates


def settings_xml(settings):
    # Directory-only parameters; never send registration, dial plan or firmware.
    root = ET.Element("polycomConfig")
    ET.SubElement(root, "directory", {
        "dir.local.readonly": "1",
        "dir.local.contacts.maxNum": str(settings["max_entries"]),
        "up.useDirectoryNames": "1",
        "prov.polling.enabled": "1",
        "prov.polling.mode": "rel",
        "prov.polling.period": str(settings["poll_seconds"]),
    })
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def master_xml(settings):
    root = ET.Element("APPLICATION", {
        "APP_FILE_PATH": "sip.ld",
        "CONFIG_FILES": settings["mac"] + "-directory-settings.cfg",
        "CONTACTS_DIRECTORY": "",
    })
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
