"""Bounded local diagnostic events; never persist request contents or secrets."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import os
import socket
import time
import ipaddress
import sqlite3
import re

MAX_EVENTS = 1000
ACTIONS = {"ldap": {"bind", "search", "discovery", "connection"}, "gigaset": {"search", "write", "connection"},
           "sync": {"refresh", "scheduled", "manual"}, "polycom": {"download", "config", "write", "auth"}}
OUTCOMES = {"started", "success", "failure", "denied", "limited"}
REASONS = {"upstream", "invalid_snapshot", "storage", "unexpected"}
QUERY_KINDS = {"name", "number", "mixed", "browse", "other"}
CLIENT_SERVICES = {"ldap", "gigaset"}
MAX_ALIASES = 256


def record(cache, service, action, outcome, *, source=None, code=None, count=None, reason=None, query_kind=None, device_mac=None):
    if action not in ACTIONS.get(service, ()) or outcome not in OUTCOMES:
        return False
    if device_mac is not None and (service != "polycom" or not re.fullmatch(r"[0-9a-f]{12}", device_mac)):
        return False
    if query_kind is not None and (action != "search" or service not in CLIENT_SERVICES or query_kind not in QUERY_KINDS):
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
                          (timestamp,service,action,outcome,source,code,result_count,reason,query_kind,device_mac)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (datetime.now(timezone.utc).isoformat(), service, action,
                        outcome, source, code, count, reason, query_kind, device_mac))
            db.execute("""DELETE FROM activity WHERE id <= COALESCE(
                          (SELECT id FROM activity ORDER BY id DESC LIMIT 1 OFFSET ?),0)""",
                       (MAX_EVENTS,))
        return True
    except sqlite3.Error:
        # No sensitive exception text; a failed diagnostic never fails a query.
        return False


def recent(cache, *, service="all", limit=100, source=None):
    if service != "all" and service not in ACTIONS:
        raise ValueError("Unknown service")
    if not 1 <= limit <= MAX_EVENTS:
        raise ValueError("Invalid activity limit")
    with closing(cache.connect()) as db:
        db.row_factory = sqlite3.Row
        sql = "SELECT * FROM activity WHERE 1=1"
        args = []
        if service != "all":
            sql += " AND service=?"
            args.append(service)
        if source is not None:
            sql += " AND source=?"
            args.append(str(ipaddress.ip_address(source)))
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [dict(row) for row in db.execute(sql, args)]


@lru_cache(maxsize=8)
def probe_addresses(host, bucket):
    try:
        return {str(ipaddress.ip_address(item[4][0]))
                for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError:
        return set()


def record_connection(cache, service, source):
    """Exclude loopback and the configured internal dashboard probe host."""
    address = ipaddress.ip_address(source)
    if address.is_loopback:
        return False
    host = os.environ.get("DIRECTORY_PROBE_HOST")
    if host and str(address) in probe_addresses(host, int(time.monotonic() // 30)):
        return False
    return record(cache, service, "connection", "success", source=str(address))


def set_alias(cache, service, source, name):
    if service not in CLIENT_SERVICES:
        raise ValueError("Invalid client service")
    source = str(ipaddress.ip_address(source))
    name = name.strip().replace("\u2014", "-")
    if len(name) > 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("Invalid client name")
    with closing(cache.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not name:
            db.execute("DELETE FROM client_aliases WHERE service=? AND source=?", (service, source))
            return
        exists = db.execute("SELECT 1 FROM client_aliases WHERE service=? AND source=?",
                            (service, source)).fetchone()
        if not exists and db.execute("SELECT COUNT(*) FROM client_aliases").fetchone()[0] >= MAX_ALIASES:
            raise ValueError("Client alias limit")
        db.execute("INSERT OR REPLACE INTO client_aliases VALUES (?,?,?)", (service, source, name))


def clients(cache, now=None):
    """Statistics over the retained journal, not an online presence check."""
    now = now or datetime.now(timezone.utc)
    day = (now - timedelta(days=1)).isoformat()
    week = (now - timedelta(days=7)).isoformat()
    with closing(cache.connect()) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("""
            WITH keys AS (
                SELECT service,source FROM activity WHERE service IN ('ldap','gigaset') AND source IS NOT NULL
                UNION SELECT service,source FROM client_aliases
            )
            SELECT k.service,k.source,n.name,
                   MAX(a.timestamp) AS last_seen,
                   MAX(CASE WHEN a.action='connection' THEN a.timestamp END) AS last_connection,
                   MAX(CASE WHEN a.action='bind' THEN a.timestamp END) AS last_bind,
                   MAX(CASE WHEN a.action='search' THEN a.timestamp END) AS last_search,
                   MAX(CASE WHEN a.action='search' AND a.query_kind IN ('number','mixed') THEN a.timestamp END) AS last_number,
                   SUM(CASE WHEN a.action='search' AND a.timestamp>=? THEN 1 ELSE 0 END) AS searches_day,
                   SUM(CASE WHEN a.action='search' AND a.timestamp>=? THEN 1 ELSE 0 END) AS searches_week,
                   SUM(CASE WHEN a.outcome IN ('failure','denied','limited') AND a.timestamp>=? THEN 1 ELSE 0 END) AS errors_day
            FROM keys k LEFT JOIN activity a ON a.service=k.service AND a.source=k.source
            LEFT JOIN client_aliases n ON n.service=k.service AND n.source=k.source
            GROUP BY k.service,k.source,n.name ORDER BY last_seen DESC,k.service,k.source
        """, (day, week, day))]
