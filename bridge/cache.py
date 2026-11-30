"""Validate and replace contact snapshots transactionally."""
import sqlite3
from contextlib import closing
from datetime import datetime, timezone


class InvalidSnapshot(ValueError):
    pass


def _field(obj, key):
    value = obj.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidSnapshot("Invalid contact field: " + key)
    return value.strip()


def normalize_snapshot(data):
    """Keep only directory fields; do not persist arbitrary API attributes."""
    if not isinstance(data, list):
        raise InvalidSnapshot("Expected a contact array")
    contacts = []
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            raise InvalidSnapshot("Expected a contact object")
        uid = _field(item, "uuid")
        if not uid or uid in seen:
            raise InvalidSnapshot("Missing or duplicate contact identifier")
        seen.add(uid)
        numbers = item.get("phone_numbers")
        if not isinstance(numbers, list):
            raise InvalidSnapshot("Expected phone number array")
        phones = []
        for number in numbers:
            if not isinstance(number, dict):
                raise InvalidSnapshot("Expected phone number object")
            did = _field(number, "did")
            label = _field(number, "label")
            if did:
                phones.append((did, label))
        contacts.append((
            uid, _field(item, "first_name"), _field(item, "last_name"),
            _field(item, "organization"), _field(item, "title"), phones
        ))
    return contacts


class Cache:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS contacts (
                    uid TEXT PRIMARY KEY,
                    first_name TEXT NOT NULL,
                    last_name TEXT NOT NULL,
                    organization TEXT NOT NULL,
                    title TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS phone_numbers (
                    uid TEXT NOT NULL REFERENCES contacts(uid) ON DELETE CASCADE,
                    ordinal INTEGER NOT NULL,
                    did TEXT NOT NULL,
                    label TEXT NOT NULL,
                    PRIMARY KEY(uid, ordinal)
                );
                CREATE TABLE IF NOT EXISTS activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    service TEXT NOT NULL,
                    action TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    source TEXT,
                    code INTEGER,
                    result_count INTEGER,
                    reason TEXT
                );
                CREATE TABLE IF NOT EXISTS client_aliases (
                    service TEXT NOT NULL,
                    source TEXT NOT NULL,
                    name TEXT NOT NULL,
                    PRIMARY KEY(service, source)
                );
                CREATE TABLE IF NOT EXISTS polycom_devices (
                    mac TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    max_entries INTEGER NOT NULL,
                    number_format TEXT NOT NULL,
                    poll_seconds INTEGER NOT NULL,
                    standalone INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
            """)
            # Serialise the additive migration across concurrently starting services.
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(activity)")}
            if "query_kind" not in columns:
                db.execute("ALTER TABLE activity ADD COLUMN query_kind TEXT")
            if "device_mac" not in columns:
                db.execute("ALTER TABLE activity ADD COLUMN device_mac TEXT")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def replace(self, raw, *, allow_empty=False):
        contacts = normalize_snapshot(raw)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
            if previous and not contacts and not allow_empty:
                raise InvalidSnapshot("Refusing to replace a populated snapshot with an empty response")
            db.execute("DELETE FROM contacts")
            for uid, first, last, organization, title, phones in contacts:
                db.execute("INSERT INTO contacts VALUES (?, ?, ?, ?, ?)",
                           (uid, first, last, organization, title))
                db.executemany("INSERT INTO phone_numbers VALUES (?, ?, ?, ?)",
                               [(uid, i, did, label) for i, (did, label) in enumerate(phones)])
            db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                       ("last_success", datetime.now(timezone.utc).isoformat()))
            db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)", ("last_result", "success"))
            db.execute("DELETE FROM metadata WHERE key = 'last_error'")
        return len(contacts)

    def status(self):
        with closing(self.connect()) as db, db:
            count = db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
            row = db.execute("SELECT value FROM metadata WHERE key = 'last_success'").fetchone()
            return {"contacts": count, "last_success": row[0] if row else None}

    def record_attempt(self):
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR REPLACE INTO metadata VALUES (?, ?)", [
                ("last_attempt", datetime.now(timezone.utc).isoformat()),
                ("last_result", "running"),
            ])

    def record_failure(self, category):
        # Store only a controlled error category, never exception text.
        if category not in ("upstream", "invalid_snapshot", "storage", "unexpected"):
            raise ValueError("Unknown synchronization error category")
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR REPLACE INTO metadata VALUES (?, ?)", [
                ("last_result", "failure"),
                ("last_error", category),
                ("last_failure", datetime.now(timezone.utc).isoformat()),
            ])

    def sync_status(self):
        with closing(self.connect()) as db, db:
            # One statement provides a coherent count and metadata snapshot.
            rows = db.execute("""
                SELECT key, value FROM metadata
                UNION ALL SELECT 'contacts', CAST(COUNT(*) AS TEXT) FROM contacts
            """).fetchall()
        result = dict(rows)
        return {
            "contacts": int(result["contacts"]),
            "last_success": result.get("last_success"),
            "last_attempt": result.get("last_attempt"),
            "last_failure": result.get("last_failure"),
            "last_result": result.get("last_result", "never"),
            "last_error": result.get("last_error"),
        }
