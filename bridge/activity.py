"""Bounded local diagnostic events; never persist request contents or secrets."""
from contextlib import closing
from datetime import datetime, timezone
import ipaddress
import sqlite3

MAX_EVENTS = 1000
ACTIONS = {"ldap": {"bind", "search", "discovery"}, "gigaset": {"search", "write"},
           "sync": {"refresh", "scheduled", "manual"}}
OUTCOMES = {"started", "success", "failure", "denied", "limited"}
REASONS = {"upstream", "invalid_snapshot", "storage", "unexpected"}


def record(cache, service, action, outcome, *, source=None, code=None, count=None, reason=None):
    if action not in ACTIONS.get(service, ()) or outcome not in OUTCOMES:
        return False
    if reason is not None and reason not in REASONS:
        return False
    if source is not None:
        try:
            source = str(ipaddress.ip_address(source))
        except ValueError:
            source = None
    if code is not None and (type(code) is not int or not 0 <= code <= 999):
        return False
    if count is not None and (type(count) is not int or count < 0):
        return False
    try:
        # Short lock wait: diagnostics must not block directory availability.
        with closing(cache.connect()) as db, db:
            db.execute("PRAGMA busy_timeout=100")
            db.execute("""INSERT INTO activity
                          (timestamp,service,action,outcome,source,code,result_count,reason)
                          VALUES (?,?,?,?,?,?,?,?)""",
                       (datetime.now(timezone.utc).isoformat(), service, action,
                        outcome, source, code, count, reason))
            db.execute("""DELETE FROM activity WHERE id <= COALESCE(
                          (SELECT id FROM activity ORDER BY id DESC LIMIT 1 OFFSET ?),0)""",
                       (MAX_EVENTS,))
        return True
    except sqlite3.Error:
        # No sensitive exception text; a failed diagnostic never fails a query.
        return False


def recent(cache, *, service="all", limit=100):
    if service != "all" and service not in ACTIONS:
        raise ValueError("Unknown service")
    if not 1 <= limit <= MAX_EVENTS:
        raise ValueError("Invalid activity limit")
    with closing(cache.connect()) as db:
        db.row_factory = sqlite3.Row
        sql = "SELECT * FROM activity"
        args = []
        if service != "all":
            sql += " WHERE service=?"
            args.append(service)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [dict(row) for row in db.execute(sql, args)]
