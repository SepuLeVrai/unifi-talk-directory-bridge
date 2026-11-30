"""Small standalone administration UI; no external frontend assets."""
import base64
import binascii
from contextlib import closing
from datetime import datetime
from html import escape
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import socket
import ssl
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo, available_timezones

from .activity import recent, clients, set_alias
from .managed_secrets import SERVICES, enabled as secrets_enabled, read_settings, write_settings, validate
from .talk import TalkClient, TalkError
from .cache import normalize_snapshot
from .ldap_service import BIND_DN
from .polycom import devices, device, save_device, render_directory, settings_xml, ExportError
from .cache import Cache
from .directory import Directory
from .scheduling import Plan, PlanStore, schedule_status
from .sync import Schedule, snapshot_status
from .vcard import export_vcf

PAGE_SIZE = 50
MAX_FORM = 65536
CSS = """
:root{color-scheme:light dark;--bg:#f2f5fa;--surface:#fff;--text:#152238;--muted:#52647a;--border:#dce3ee;--accent:#175bc0;--on:#fff;--good:#137044;--warn:#9a5312}
@media(prefers-color-scheme:dark){:root{--bg:#111827;--surface:#1b2638;--text:#e9eff9;--muted:#a9b8ce;--border:#34435a;--accent:#77aaff;--on:#10213a;--good:#6cdaa5;--warn:#ffc477}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,sans-serif}
header{background:var(--surface);border-bottom:1px solid var(--border);padding:20px max(20px,calc((100vw - 1080px)/2))}
header strong{font-size:20px}header small{display:block;color:var(--muted)}
nav{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}nav a{padding:8px 12px;border-radius:8px;text-decoration:none;color:var(--text)}
nav a[aria-current=page]{background:var(--accent);color:var(--on)}
main{max-width:1080px;margin:24px auto;padding:0 16px 32px}h1{font-size:26px;margin:0 0 16px}h2{font-size:18px;margin:0 0 12px}
.panel{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:20px;margin-bottom:16px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:12px;margin-bottom:16px}
.metric{font-size:28px;font-weight:650;overflow-wrap:anywhere}.muted,small{color:var(--muted)}.good{color:var(--good)}.warning{color:var(--warn)}
button,.button{display:inline-block;background:var(--accent);color:var(--on);font:inherit;font-weight:600;border:0;border-radius:8px;padding:10px 16px;cursor:pointer;text-decoration:none}
input,select,textarea{font:inherit;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text);padding:9px;max-width:100%}
textarea{width:100%;max-width:380px}label{display:block;margin:8px 0}fieldset{border:1px solid var(--border);border-radius:8px;margin:16px 0;padding:12px}legend{font-weight:600}
.days{display:flex;flex-wrap:wrap;gap:12px}.days label{white-space:nowrap}.days input{accent-color:var(--accent)}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse}th,td{text-align:left;border-bottom:1px solid var(--border);padding:10px;vertical-align:top;overflow-wrap:anywhere}
dl{display:grid;grid-template-columns:minmax(130px,1fr) 2fr;gap:8px}dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}a{color:var(--accent)}footer{color:var(--muted);font-size:13px;margin-top:20px}
@media(max-width:540px){header{padding:16px}.panel{padding:14px}dl{grid-template-columns:1fr}dd{margin-bottom:6px}th,td{padding:7px}}
"""


def e(value):
    return escape(str(value), quote=True)


def page(title, active, body, *, auto_refresh=False):
    links = [("/", "Dashboard"), ("/contacts", "Contacts"),
             ("/synchronization", "Synchronization"), ("/clients", "Directory clients"), ("/polycom", "Polycom provisioning"), ("/activity", "Activity"), ("/secrets", "Secrets Management"), ("/about", "Settings / About")]
    nav = "".join('<a href="' + path + '"' + (' aria-current="page"' if path == active else "")
                  + ">" + label + "</a>" for path, label in links)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            "<title>" + e(title) + " | Directory Bridge</title><style>" + CSS + "</style>"
            + ('<script src="/assets/activity.js" defer></script>' if auto_refresh else "")
            + ('<script src="/assets/secrets.js" defer></script>' if active in ("/secrets", "/about") else "") + "</head>"
            '<body><header><strong>UniFi Talk Directory Bridge</strong>'
            '<small>Read-only contact directory</small><nav>' + nav + "</nav></header>"
            "<main><h1>" + e(title) + "</h1>" + body
            + "<footer>Unofficial community project · Contacts are managed in UniFi Talk.</footer>"
              "</main></body></html>").encode("utf-8")


def detail(label, value):
    return "<dt>" + e(label) + "</dt><dd>" + e(value if value is not None else "-") + "</dd>"


def metric(label, value, style=""):
    return ('<div class="panel"><div class="muted">' + e(label) + '</div><div class="metric '
            + style + '">' + e(value) + "</div></div>")


def timestamp(value, zone):
    if not value:
        return "-"
    return datetime.fromisoformat(value).astimezone(ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M:%S %Z")


def activity_time(value, zone):
    if not value:
        return "-"
    return '<time datetime="' + e(value) + '">' + e(timestamp(value, zone)) + '</time>'


# Same-origin script only. Render browser-local time and poll by reloading
# read-only pages. Stop while a filter has focus or is being edited.
ACTIVITY_JS = b"""
document.querySelectorAll('time[datetime]').forEach(t => {
    const d = new Date(t.dateTime);
    if (!Number.isNaN(d.getTime())) {
        t.textContent = d.toLocaleString(undefined, {
            year:'numeric', month:'2-digit', day:'2-digit',
            hour:'2-digit', minute:'2-digit', second:'2-digit', timeZoneName:'short'
        });
    }
});
const toggle = document.getElementById('live-refresh');
if (toggle) {
    toggle.checked = sessionStorage.getItem('directory-live-refresh') !== 'off';
    toggle.addEventListener('change', () => {
        sessionStorage.setItem('directory-live-refresh', toggle.checked ? 'on' : 'off');
    });
    let editing = false;
    document.querySelectorAll('form').forEach(f => f.addEventListener('input', () => { editing = true; }));
    setInterval(() => {
        if (toggle.checked && !document.hidden && !editing &&
            !document.activeElement?.closest('form')) {
            location.reload();
        }
    }, 5000);
}
"""


SECRETS_JS = b"""
document.querySelectorAll('[data-generate]').forEach(button => {
    button.addEventListener('click', () => {
        const input = document.getElementById(button.dataset.generate);
        const random = new Uint8Array(15);
        crypto.getRandomValues(random);
        input.value = Array.from(random, n => n.toString(16).padStart(2, '0')).join('');
        if (button.dataset.confirm) document.getElementById(button.dataset.confirm).value = input.value;
        input.type = 'text';
        input.focus();
        input.select();
    });
});
document.querySelectorAll('[data-copy]').forEach(button => {
    button.addEventListener('click', async () => {
        const input = document.getElementById(button.dataset.copy);
        if (!input.value) return;
        input.type = 'text';
        input.focus();
        input.select();
        try {
            if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(input.value);
            else if (!document.execCommand('copy')) throw new Error('copy unavailable');
            button.textContent = 'Copied';
        } catch (_) {
            button.textContent = 'Selected - press Ctrl+C';
        }
    });
});
document.querySelectorAll('[data-reveal]').forEach(button => {
    button.addEventListener('click', () => {
        const input = document.getElementById(button.dataset.reveal);
        input.type = input.type === 'password' ? 'text' : 'password';
        input.focus();
        if (input.type === 'text') input.select();
    });
});
const revealForm = document.getElementById('reveal-secret');
if (revealForm) {
    const panel = document.getElementById('revealed-panel');
    const value = document.getElementById('revealed-value');
    const current = document.getElementById('reveal-current');
    const status = document.getElementById('reveal-status');
    const submit = document.getElementById('reveal-submit');
    let timer, generation = 0;
    function hide(message = '') {
        generation++;
        clearTimeout(timer);
        value.value = '';
        panel.hidden = true;
        status.textContent = message;
        submit.disabled = false;
    }
    submit.disabled = false;
    document.getElementById('reveal-hide').addEventListener('click', () => hide());
    document.getElementById('reveal-service').addEventListener('change', () => { current.value = ''; hide(); });
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) { current.value = ''; hide(); }
    });
    window.addEventListener('pagehide', () => { current.value = ''; hide(); });
    revealForm.addEventListener('submit', async event => {
        event.preventDefault();
        hide();
        const id = generation;
        const data = new URLSearchParams(new FormData(revealForm));
        current.value = '';
        submit.disabled = true;
        status.textContent = 'Verifying...';
        try {
            const response = await fetch('/secrets/reveal', {
                method: 'POST', credentials: 'same-origin', cache: 'no-store',
                headers: {'X-Directory-Reveal': '1'}, body: data
            });
            if (id !== generation || document.hidden) return;
            if (!response.ok) {
                const message = {403: 'Reveal refused. Verify the administration password.',
                    404: 'No managed active password. Import deployment settings or save credentials first.',
                    429: 'Too many attempts. Try again in one minute.'}[response.status];
                hide(message || 'Unable to reveal password.');
                return;
            }
            const result = await response.json();
            if (id !== generation || document.hidden) return;
            value.value = result.password;
            value.type = 'text';
            panel.hidden = false;
            submit.disabled = false;
            status.textContent = 'Visible for 30 seconds. Copy only if needed.';
            timer = setTimeout(() => hide('Password hidden.'), 30000);
        } catch (_) {
            if (id === generation) hide('Unable to reveal password.');
        } finally {
            data.delete('current');
        }
    });
}
"""


def live_controls():
    return '<label><input id="live-refresh" type="checkbox" checked> Auto refresh (5 seconds)</label><p class="muted">Times use your browser time zone when JavaScript is available.</p>'


def csrf_field(token):
    return '<input type="hidden" name="csrf" value="' + e(token) + '">'


def adapter_reachability(host, port):
    """TCP listener check, not an authenticated directory transaction."""
    if not host:
        return "Not configured"
    try:
        with socket.create_connection((host, port), timeout=1):
            return "TCP reachable"
    except OSError:
        return "TCP unavailable"


def refresh_form(token):
    return '<form method="post" action="/sync/request">' + csrf_field(token) + '<button>Synchronize now</button></form>'


class AdminServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, directory, store, schedule, username, password, *, password_file=None, secrets_root=None, reveal_enabled=False):
        if not username or ":" in username or not password:
            raise ValueError("Dedicated administration credentials are required")
        self.directory = directory
        self.store = store
        self.schedule = schedule
        self.username = username
        self.expected = username.encode("utf-8") + b":" + password
        self.password_file = Path(password_file) if password_file else None
        self.password_lock = threading.Lock()
        self.secrets_root = Path(secrets_root) if secrets_root else None
        self.secrets_lock = threading.Lock()
        self.reveal_enabled = reveal_enabled
        self.reveal_failures = []
        self.csrf = secrets.token_urlsafe(32)
        super().__init__(address, AdminHandler)

    def change_password(self, current, new, confirmation):
        if self.password_file is None:
            raise ValueError("Password changes are disabled")
        old = current.encode("utf-8")
        new_bytes = new.encode("utf-8")
        if (new != confirmation or not 12 <= len(new) <= 128
                or len(new_bytes) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in new)):
            raise ValueError("Invalid new password")
        prefix = self.username.encode("utf-8") + b":"
        with self.password_lock:
            if not hmac.compare_digest(prefix + old, self.expected):
                raise ValueError("Incorrect current password")
            if hmac.compare_digest(old, new_bytes):
                raise ValueError("New password must differ")
            # Replace atomically in the admin-only mount; never truncate the live file.
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.password_file.parent,
                                                 prefix=".password-", delete=False) as handle:
                    tmp = Path(handle.name)
                    os.fchmod(handle.fileno(), 0o600)
                    handle.write(new_bytes)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, self.password_file)
                tmp = None
                self.expected = prefix + new_bytes
                self.csrf = secrets.token_urlsafe(32)
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(10)
        return sock, address

    def handle_error(self, request, client_address):
        # Do not disclose requests, contact searches, or secrets in logs.
        pass

    def status(self):
        return schedule_status(self.store, snapshot_status(
            self.directory.cache, self.schedule.stale_after))


class AdminHandler(BaseHTTPRequestHandler):
    server_version = "DirectoryBridge"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def authorized(self):
        with self.server.password_lock:
            return self.authorized_unlocked()

    def authorized_unlocked(self):
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic" or len(token) > 4096:
            return False
        try:
            supplied = base64.b64decode(token, validate=True)
        except (ValueError, binascii.Error):
            return False
        return hmac.compare_digest(supplied, self.server.expected)

    def respond(self, status, body=b"", content_type="text/plain; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; form-action 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; connect-src 'self'")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def authenticate(self):
        if self.authorized():
            return True
        self.respond(401, b"Administration authentication required",
                     headers={"WWW-Authenticate": 'Basic realm="Directory administration", charset="UTF-8"'})
        return False

    def html(self, title, active, body, status=200, *, auto_refresh=False):
        self.respond(status, page(title, active, body, auto_refresh=auto_refresh), "text/html; charset=utf-8")

    def do_GET(self):
        if not self.authenticate():
            return
        if len(self.path) > 4096:
            self.respond(414, b"Request too long")
            return
        try:
            target = urlsplit(self.path)
            if target.path == "/":
                self.dashboard()
            elif target.path == "/contacts":
                self.contacts(target.query)
            elif target.path == "/synchronization":
                self.synchronization(target.query)
            elif target.path == "/activity":
                self.activity(target.query)
            elif target.path == "/clients":
                self.client_list()
            elif target.path == "/clients/edit":
                self.client_edit(target.query)
            elif target.path == "/polycom":
                self.polycom_list()
            elif target.path == "/polycom/edit":
                self.polycom_edit(target.query)
            elif target.path == "/polycom/export":
                self.polycom_export(target.query)
            elif target.path == "/assets/activity.js":
                self.respond(200, ACTIVITY_JS, "text/javascript; charset=utf-8")
            elif target.path == "/secrets":
                self.secrets_page()
            elif target.path == "/assets/secrets.js":
                self.respond(200, SECRETS_JS, "text/javascript; charset=utf-8")
            elif target.path == "/about":
                self.about()
            elif target.path == "/export.vcf":
                self.respond(200, export_vcf(self.server.directory.snapshot()), "text/vcard; charset=utf-8",
                             {"Content-Disposition": 'attachment; filename="contacts.vcf"'})
            else:
                self.respond(404, b"Not found")
        except (ValueError, OverflowError):
            self.respond(400, b"Invalid request")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.respond(503, b"Service unavailable")

    def dashboard(self):
        state = self.server.status()
        zone = state["plan"]["timezone"]
        with closing(self.server.directory.cache.connect()) as db:
            numbers = db.execute("SELECT COUNT(*) FROM phone_numbers").fetchone()[0]
        health = "No snapshot" if not state["ready"] else "Stale" if state["stale"] else "Available"
        body = '<div class="cards">' + metric("Contacts", state["contacts"]) + metric("Phone numbers", numbers)
        body += metric("Cached directory", health, "good" if health == "Available" else "warning") + "</div>"
        body += '<section class="panel"><h2>Synchronization</h2><dl>'
        body += detail("Last result", state["last_result"]) + detail("Last success", timestamp(state["last_success"], zone))
        body += detail("Last attempt", timestamp(state["last_attempt"], zone))
        body += detail("Next scheduled / overdue", timestamp(state["next_due"], zone))
        body += detail("Manual request", "Queued" if state["manual_pending"] else "None")
        body += detail("Last error category", state["last_error"]) + "</dl>"
        body += refresh_form(self.server.csrf) + '<p class="muted">Upstream status reflects the last attempt, not a live connectivity probe.</p></section>'
        body += '<section class="panel"><h2>Directory adapters</h2><dl>'
        body += detail("LDAP / LDAPS", adapter_reachability(os.environ.get("LDAP_HEALTH_HOST"), 1389))
        body += detail("Polycom HTTP/XML", adapter_reachability(os.environ.get("POLYCOM_HEALTH_HOST"), 8082))
        body += detail("Gigaset HTTP/XML", adapter_reachability(os.environ.get("GIGASET_HEALTH_HOST"), 8080))
        body += '</dl><p class="muted">TCP reachability only; authenticated protocol health is not implied.</p><a href="/contacts">Browse directory</a></section>'
        self.html("Dashboard", "/", body)

    def contacts(self, query):
        params = parse_qs(query, keep_blank_values=True, max_num_fields=8)
        search = params.get("q", [""])[0]
        offset = int(params.get("offset", ["0"])[0])
        if not 0 <= offset <= 10_000_000:
            raise ValueError("Invalid offset")
        records = self.server.directory.search(search, limit=PAGE_SIZE + 1, offset=offset)
        more = len(records) > PAGE_SIZE
        body = '<section class="panel"><form class="row" method="get" action="/contacts">'
        body += '<label for="q">Search</label><input id="q" name="q" maxlength="256" value="' + e(search) + '" placeholder="Name or number">'
        body += '<button>Search</button><a class="button" href="/export.vcf">Export all VCF</a></form>'
        body += '<div class="table-wrap"><table><thead><tr><th>Name</th><th>Organization</th><th>Phone numbers</th></tr></thead><tbody>'
        for contact in records[:PAGE_SIZE]:
            numbers = "<br>".join(e(p.dial) + (" <small>(" + e(p.label) + ")</small>" if p.label else "") for p in contact.phones)
            body += "<tr><td>" + e(contact.name or "Unnamed contact") + "</td><td>" + e(contact.organization) + "</td><td>" + (numbers or "-") + "</td></tr>"
        if not records:
            body += '<tr><td colspan="3">No matching contacts.</td></tr>'
        body += "</tbody></table></div><p class=\"row\">"
        if offset:
            body += '<a href="/contacts?' + e(urlencode({"q": search, "offset": max(0, offset - PAGE_SIZE)})) + '">Previous</a> '
        if more:
            body += '<a href="/contacts?' + e(urlencode({"q": search, "offset": offset + PAGE_SIZE})) + '">Next</a>'
        self.html("Contacts", "/contacts", body + "</p></section>")

    def synchronization(self, query="", error=None, status=200):
        plan, _ = self.server.store.get()
        state = self.server.status()
        body = '<section class="panel"><h2>Refresh controls</h2><dl>'
        body += detail("Last success", timestamp(state["last_success"], plan.timezone))
        body += detail("Next scheduled / overdue", timestamp(state["next_due"], plan.timezone))
        body += detail("Last result", state["last_result"])
        body += detail("Manual request", "Queued" if state["manual_pending"] else "None")
        body += "</dl>" + refresh_form(self.server.csrf) + "</section>"
        body += '<section class="panel"><h2>Schedule settings</h2>'
        if error:
            body += '<p class="warning" role="alert">' + e(error) + "</p>"
        elif query == "saved=1":
            body += '<p class="good" role="status">Schedule saved.</p>'
        body += '<form method="post" action="/sync/plan">' + csrf_field(self.server.csrf)
        body += '<label for="mode">Synchronization mode</label><select id="mode" name="mode">'
        for value, label in (("calendar", "Scheduled"), ("interval", "Periodic"), ("manual", "Manual only")):
            body += '<option value="' + value + '"' + (" selected" if plan.mode == value else "") + ">" + label + "</option>"
        body += '</select><fieldset><legend>Calendar schedule</legend><p class="muted">Used in scheduled mode. Each time applies to every selected day.</p><div class="days">'
        for i, day in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            body += '<label><input type="checkbox" name="days" value="' + str(i) + '"' + (" checked" if i in plan.days else "") + "> " + day + "</label>"
        body += '</div><label for="times">Times (HH:MM, one per line)</label><textarea id="times" name="times" rows="4">' + e("\n".join(plan.times)) + "</textarea>"
        body += '<label for="zone">Time zone</label><input id="zone" name="timezone" list="zones" required maxlength="128" value="' + e(plan.timezone) + '"><datalist id="zones">'
        body += "".join('<option value="' + e(z) + '"></option>' for z in sorted(available_timezones()))
        body += '</datalist></fieldset><fieldset><legend>Periodic interval</legend><label for="interval">Interval in seconds</label>'
        body += '<input id="interval" name="interval_seconds" type="number" min="10" max="86400" required value="' + str(plan.interval_seconds) + '"><p class="muted">Used only in periodic mode. 300 seconds = 5 minutes.</p></fieldset>'
        body += '<button>Save schedule</button></form><p class="muted">Manual requests do not change calendar times. No restart is required.</p></section>'
        self.html("Synchronization", "/synchronization", body, status)

    def activity(self, query=""):
        params = parse_qs(query, max_num_fields=4)
        service = params.get("service", ["all"])[0]
        if service not in ("all", "sync", "ldap", "gigaset", "polycom"):
            raise ValueError("Invalid service")
        zone = self.server.store.get()[0].timezone
        source = params.get("source", [""])[0]
        body = '<section class="panel"><form class="row" method="get" action="/activity"><label for="service">Service</label><select name="service" id="service">'
        for value, label in (("all", "All services"), ("sync", "Talk synchronization"), ("ldap", "LDAP"), ("gigaset", "Gigaset"), ("polycom", "Polycom")):
            body += '<option value="' + value + '"' + (" selected" if value == service else "") + ">" + label + "</option>"
        body += '</select><label for="source">Source IP</label><input id="source" name="source" maxlength="64" value="' + e(source) + '"><button>Filter / Refresh</button></form>'
        body += live_controls()
        body += '<p class="muted">Most recent 100 matching events. No search text, contact payloads or credentials are recorded. Loopback and configured dashboard probes are excluded from connection events.</p>'
        body += '<div class="table-wrap"><table><thead><tr><th>Time</th><th>Service</th><th>Source IP</th><th>Device MAC</th><th>Operation</th><th>Search type</th><th>Result</th><th>Code</th><th>Records</th></tr></thead><tbody>'
        rows = recent(self.server.directory.cache, service=service, source=source or None)
        for event in rows:
            result = event["outcome"] + (" (" + event["reason"] + ")" if event["reason"] else "")
            style = "good" if event["outcome"] == "success" else "warning" if event["outcome"] in ("failure", "denied", "limited") else ""
            values = [event["service"], event["source"], event["device_mac"], event["action"], event["query_kind"]]
            body += "<tr><td>" + activity_time(event["timestamp"], zone) + "</td>"
            body += "".join("<td>" + e(v if v is not None else "-") + "</td>" for v in values)
            body += '<td class="' + style + '">' + e(result) + "</td>"
            body += "".join("<td>" + e(v if v is not None else "-") + "</td>" for v in (event["code"], event["result_count"])) + "</tr>"
        if not rows:
            body += '<tr><td colspan="9">No recorded events.</td></tr>'
        self.html("Activity", "/activity", body + "</tbody></table></div></section>", auto_refresh=True)

    def client_list(self):
        rows = clients(self.server.directory.cache)
        zone = self.server.store.get()[0].timezone
        body = '<div class="cards">' + metric("Clients", len(rows))
        body += metric("Searches / 24 h", sum(r["searches_day"] for r in rows))
        body += metric("Errors / 24 h", sum(r["errors_day"] for r in rows)) + "</div>"
        body += '<section class="panel">' + live_controls()
        body += '<p class="muted">Observed source addresses, not verified device identities or online status. NAT can merge clients. Statistics and last activity cover only the retained 1000 events.</p>'
        body += '<p><a class="button" href="/clients/edit">Add or rename client</a></p>'
        body += '<div class="table-wrap"><table><thead><tr><th>Client / protocol</th><th>Last seen</th><th>Last TCP connection</th><th>Last bind</th><th>Last search</th><th>Last number search</th><th>Searches 24 h / 7 d</th><th>Errors 24 h</th><th>Actions</th></tr></thead><tbody>'
        for row in rows:
            service, source = row["service"], row["source"]
            query = e(urlencode({"service": service, "source": source}))
            label = e(row["name"] or source)
            body += '<tr><td><strong>' + label + '</strong><br><small>' + e(service.upper()) + ' / ' + e(source) + '</small></td>'
            for key in ("last_seen", "last_connection", "last_bind", "last_search", "last_number"):
                body += "<td>" + activity_time(row[key], zone) + "</td>"
            body += '<td>' + e(row["searches_day"]) + ' / ' + e(row["searches_week"]) + '</td><td>' + e(row["errors_day"]) + '</td>'
            body += '<td><a href="/activity?' + query + '">History</a><br><a href="/clients/edit?' + query + '">Rename</a></td></tr>'
        if not rows:
            body += '<tr><td colspan="9">No clients observed. Add a client to label its expected address.</td></tr>'
        self.html("Directory clients", "/clients", body + "</tbody></table></div></section>", auto_refresh=True)

    def client_edit(self, query="", error=None, status=200):
        params = parse_qs(query, keep_blank_values=True, max_num_fields=4)
        service = params.get("service", ["ldap"])[0]
        source = params.get("source", [""])[0]
        if service not in ("ldap", "gigaset"):
            raise ValueError("Invalid service")
        name = next((r["name"] or "" for r in clients(self.server.directory.cache)
                     if r["service"] == service and r["source"] == source), "")
        body = '<section class="panel"><h2>Client label</h2>'
        if error:
            body += '<p class="warning" role="alert">' + e(error) + '</p>'
        body += '<form method="post" action="/clients/alias">' + csrf_field(self.server.csrf)
        body += '<label for="service">Protocol</label><select id="service" name="service">'
        for value in ("ldap", "gigaset"):
            body += '<option value="' + value + '"' + (" selected" if value == service else "") + '>' + value.upper() + '</option>'
        body += '</select><label for="source">Observed IP address</label><input id="source" name="source" maxlength="64" required value="' + e(source) + '">'
        body += '<label for="name">Friendly name</label><input id="name" name="name" maxlength="80" value="' + e(name) + '">'
        body += '<p class="muted">Leave the name empty to remove a label. Labels are local and do not change phone settings.</p><button>Save label</button> <a href="/clients">Cancel</a></form></section>'
        self.html("Client label", "/clients", body, status)

    def polycom_list(self):
        rows = devices(self.server.directory.cache)
        zone = self.server.store.get()[0].timezone
        body = '<section class="panel">' + live_controls()
        body += '<p class="muted">Optional provisioning service on port 8082. A download is not proof the phone installed the file. The last download shown is from the retained journal.</p>'
        body += '<p><a class="button" href="/polycom/edit">Add phone</a> <a href="/activity?service=polycom">Download history</a></p>'
        body += '<div class="table-wrap"><table><thead><tr><th>Phone / MAC</th><th>Profile</th><th>Enabled</th><th>Entries / capacity</th><th>Polling</th><th>Last download</th><th>Last code</th><th>Actions</th></tr></thead><tbody>'
        for row in rows:
            mac = e(row["mac"])
            profile = "VVX" if row["profile"] == "vvx" else "SoundPoint IP450 / IP650"
            try:
                _, count, duplicates = render_directory(self.server.directory, row)
                preview = str(count) + " / " + str(row["max_entries"])
                if duplicates:
                    preview += " (" + str(duplicates) + " duplicate numbers omitted)"
            except ExportError as exc:
                preview = str(exc)
            body += '<tr><td><strong>' + e(row["name"]) + '</strong><br><small>' + mac + '</small></td>'
            body += '<td>' + e(profile) + '</td><td>' + ("Yes" if row["enabled"] else "No") + '</td><td>' + e(preview) + '</td>'
            body += '<td>' + e(row["poll_seconds"]) + ' s</td><td>' + activity_time(row["last_download"], zone)
            body += '<br><small>' + e(row["last_count"] if row["last_count"] is not None else "-") + ' entries</small></td><td>' + e(row["last_code"] if row["last_code"] is not None else "-") + '</td>'
            body += '<td><a href="/polycom/edit?mac=' + mac + '">Edit</a><br><a href="/polycom/export?mac=' + mac + '">XML</a><br><a href="/polycom/export?mac=' + mac + '&amp;kind=settings">Settings CFG</a></td></tr>'
        if not rows:
            body += '<tr><td colspan="8">No phones registered.</td></tr>'
        self.html("Polycom provisioning", "/polycom", body + "</tbody></table></div></section>", auto_refresh=True)

    def polycom_edit(self, query="", error=None, status=200):
        params = parse_qs(query, keep_blank_values=True, max_num_fields=4)
        mac = params.get("mac", [""])[0]
        row = device(self.server.directory.cache, mac) if mac else None
        if mac and not row:
            self.respond(404, b"Not found")
            return
        row = row or {"mac": "", "name": "", "profile": "soundpoint", "enabled": 0,
                      "max_entries": 500, "number_format": "e164", "poll_seconds": 86400, "standalone": 0}
        body = '<section class="panel"><h2>Phone settings</h2>'
        if error:
            body += '<p class="warning" role="alert">' + e(error) + '</p>'
        body += '<form method="post" action="/polycom/save">' + csrf_field(self.server.csrf)
        body += '<label for="mac">MAC address</label><input id="mac" name="mac" maxlength="17" required value="' + e(row["mac"]) + '"' + (" readonly" if mac else "") + '>'
        body += '<label for="name">Name</label><input id="name" name="name" maxlength="80" required value="' + e(row["name"]) + '">'
        body += '<label for="profile">Profile</label><select id="profile" name="profile">'
        for value, label in (("soundpoint", "SoundPoint IP450 / IP650"), ("vvx", "VVX (500 entries maximum)")):
            body += '<option value="' + value + '"' + (" selected" if row["profile"] == value else "") + '>' + label + '</option>'
        body += '</select><label for="max_entries">Maximum directory entries</label><input id="max_entries" name="max_entries" type="number" min="1" max="9999" required value="' + e(row["max_entries"]) + '">'
        body += '<p class="muted">SoundPoint defaults to 500 pending hardware qualification. Over-capacity or unsupported dial values prevent export rather than silently dropping numbers.</p>'
        body += '<label for="number_format">Dial format</label><select id="number_format" name="number_format">'
        for value, label in (("e164", "International (+E.164)"), ("national", "National for local region"), ("raw", "Source format")):
            body += '<option value="' + value + '"' + (" selected" if row["number_format"] == value else "") + '>' + label + '</option>'
        body += '</select><label for="poll_seconds">Polling interval (seconds)</label><input id="poll_seconds" name="poll_seconds" type="number" min="3601" max="604800" required value="' + e(row["poll_seconds"]) + '">'
        body += '<label><input type="checkbox" name="enabled" value="1"' + (" checked" if row["enabled"] else "") + '> Enable file downloads</label>'
        body += '<label><input type="checkbox" name="standalone" value="1"' + (" checked" if row["standalone"] else "") + '> Serve standalone master CFG (test phone only)</label>'
        body += '<p class="muted">Do not replace an existing provisioning server on a registered phone without backing up its configuration. The directory is read-only and can replace local entries and speed dials. No SIP parameters or firmware are served.</p>'
        body += '<button>Save phone</button> <a href="/polycom">Cancel</a></form></section>'
        self.html("Phone settings", "/polycom", body, status)

    def polycom_export(self, query):
        params = parse_qs(query, max_num_fields=4)
        mac = params.get("mac", [""])[0]
        row = device(self.server.directory.cache, mac)
        if not row:
            self.respond(404, b"Not found")
            return
        kind = params.get("kind", ["directory"])[0]
        if kind == "settings":
            data = settings_xml(row)
            suffix = "-directory-settings.cfg"
        elif kind == "directory":
            try:
                data, _, _ = render_directory(self.server.directory, row)
            except ExportError:
                self.respond(409, b"Directory unavailable: verify capacity and dial format")
                return
            suffix = "-directory.xml"
        else:
            raise ValueError("Invalid export type")
        self.respond(200, data, "application/xml; charset=utf-8",
                     {"Content-Disposition": 'attachment; filename="' + row["mac"] + suffix + '"'})

    def admin_password_form(self, error=None):
        body = '<section class="panel"><h2>Administration password</h2>'
        if error:
            body += '<p class="warning" role="alert">' + e(error) + '</p>'
        if self.server.password_file is None:
            body += '<p>Password changes are disabled by the deployment configuration.</p>'
        else:
            body += '<p>Change only the administration password. Your browser will request the new credentials.</p>'
            body += '<form method="post" action="/admin/password">' + csrf_field(self.server.csrf)
            for name, label, autocomplete in (("current", "Current password", "current-password"),
                                               ("new", "New password", "new-password"),
                                               ("confirm", "Confirm new password", "new-password")):
                body += '<label for="' + name + '">' + label + '</label><input id="' + name + '" name="' + name + '" type="password" required autocomplete="' + autocomplete + '">'
            body += '<div class="row"><button type="button" data-generate="new" data-confirm="confirm">Generate password</button><button type="button" data-reveal="new">Show / hide new password</button><button type="button" data-copy="new">Copy new password</button></div>'
            body += '<p class="muted">Use a unique password of 12 to 128 characters. Use a trusted HTTPS connection.</p><button>Change password</button></form>'
        body += '</section>'
        return body

    def secrets_page(self, message=None, status=200):
        body = '<p class="muted">Manage private credentials. Existing passwords are hidden by default. Use trusted HTTPS for this page.</p>'
        if message:
            body += '<p class="' + ("warning" if status >= 400 else "good") + '" role="status">' + e(message) + '</p>'
        body += self.admin_password_form()
        if self.server.secrets_root is None:
            body += '<section class="panel"><p>Service credential management is disabled by the deployment configuration.</p></section>'
            self.html("Secrets Management", "/secrets", body, status=status)
            return
        if self.server.reveal_enabled:
            body += '<section class="panel"><h2>Reveal saved password</h2>'
            body += '<p class="muted">Re-enter the administration password to reveal one managed service password for 30 seconds. It is hidden when you leave this tab. The administration password itself is never returned.</p>'
            body += '<form id="reveal-secret" method="post" action="/secrets/reveal">' + csrf_field(self.server.csrf)
            body += '<label for="reveal-service">Service</label><select id="reveal-service" name="service"><option value="polycom">Polycom</option><option value="talk">UniFi Talk</option><option value="gigaset">Gigaset</option><option value="ldap">LDAP</option></select>'
            body += '<label for="reveal-current">Administration password</label><input id="reveal-current" name="current" type="password" required autocomplete="current-password">'
            body += '<button id="reveal-submit" disabled>Reveal password</button></form>'
            body += '<div id="revealed-panel" hidden><label for="revealed-value">Saved password</label><input id="revealed-value" type="text" readonly autocomplete="off">'
            body += '<div class="row"><button type="button" data-copy="revealed-value">Copy</button><button type="button" id="reveal-hide">Hide now</button></div></div>'
            body += '<p id="reveal-status" role="status" aria-live="polite"></p></section>'
        else:
            body += '<section class="panel"><p>Saved password reveal is disabled by the deployment configuration.</p></section>'
        defaults = {
            "talk": ("UniFi Talk service account", os.environ.get("TALK_USERNAME", ""), True),
            "polycom": ("Polycom provisioning", os.environ.get("POLYCOM_USERNAME", "polycom"), True),
            "gigaset": ("Gigaset authentication", os.environ.get("GIGASET_USERNAME", "reader"), os.environ.get("GIGASET_AUTH_REQUIRED", "1") != "0"),
            "ldap": ("LDAP authentication (optional service)", BIND_DN, os.environ.get("LDAP_AUTH_REQUIRED", "1") != "0"),
        }
        for service, (label, username, required) in defaults.items():
            settings = read_settings(self.server.secrets_root / service / "settings.json", service)
            body += '<section class="panel"><h2>' + e(label) + '</h2>'
            body += '<p class="muted">' + ("Managed configuration" if settings is not None else "Using deployment configuration until saved") + '</p>'
            body += '<form method="post" action="/secrets/save">' + csrf_field(self.server.csrf)
            body += '<input type="hidden" name="service" value="' + service + '">'
            if service == "talk":
                url = settings["url"] if settings else os.environ.get("TALK_URL", "")
                body += '<label for="talk-url">UniFi OS HTTPS origin</label><input id="talk-url" name="url" required maxlength="1024" value="' + e(url) + '">'
            field = service + "-username"
            body += '<label for="' + field + '">' + ("Bind DN" if service == "ldap" else "Username") + '</label><input id="' + field + '" name="username" required maxlength="256" value="' + e(settings["username"] if settings else username) + '">'
            if service in ("gigaset", "ldap"):
                current = settings["required"] if settings else required
                body += '<label for="' + service + '-required">Authentication policy</label><select name="required" id="' + service + '-required"><option value="1"' + (" selected" if current else "") + '>Required</option><option value="0"' + ("" if current else " selected") + '>Anonymous (trusted network only)</option></select>'
                body += '<label><input type="checkbox" name="allow_anonymous" value="1"> I understand anonymous clients can read all contacts.</label>'
            pw_id = service + "-password"
            body += '<label for="' + pw_id + '">New password</label><input id="' + pw_id + '" name="password" type="password" autocomplete="new-password" maxlength="' + ("30" if service == "polycom" else "512") + '">'
            body += '<p class="muted">Leave blank to keep an existing managed password for the same account. First save or account change requires a new password if authentication is required.</p>'
            if service != "talk":
                body += '<div class="row"><button type="button" data-generate="' + pw_id + '">Generate password</button><button type="button" data-reveal="' + pw_id + '">Show / hide new password</button><button type="button" data-copy="' + pw_id + '">Copy new password</button></div>'
            if service == "polycom":
                body += '<p class="warning">SoundPoint compatible: 12-30 printable ASCII characters. Copy the new password before saving, then update every registered phone.</p>'
            if service == "talk":
                body += '<label for="talk-ca">Private CA certificate (optional public PEM)</label><textarea id="talk-ca" name="ca_pem" maxlength="16000" rows="4" placeholder="Leave blank to keep managed CA or use system trust"></textarea>'
                body += '<label><input type="checkbox" name="clear_ca" value="1"> Use system trust only</label>'
                body += '<p class="muted">Test and save verify TLS and read the contacts endpoint without changing the local snapshot. Enter the new password when changing the origin.</p>'
                body += '<button name="intent" value="test">Test connection</button> '
            body += '<button name="intent" value="save">Save configuration</button></form></section>'
        self.html("Secrets Management", "/secrets", body, status=status)

    def reveal_secret(self, one):
        # No reusable unlock session: every disclosure requires fresh reauthentication.
        if (self.server.secrets_root is None or not self.server.reveal_enabled
                or self.headers.get("X-Directory-Reveal") != "1"):
            self.respond(403, b"Password reveal unavailable")
            return
        service = one("service")
        if service not in SERVICES:
            raise ValueError("Invalid service")
        supplied = one("current").encode("utf-8")
        with self.server.secrets_lock, self.server.password_lock:
            now = time.monotonic()
            self.server.reveal_failures = [t for t in self.server.reveal_failures if now - t < 60]
            if len(self.server.reveal_failures) >= 5:
                self.respond(429, b"Too many attempts. Try again in one minute.")
                return
            expected = self.server.username.encode("utf-8") + b":" + supplied
            if (not self.authorized_unlocked()
                    or not hmac.compare_digest(expected, self.server.expected)):
                self.server.reveal_failures.append(now)
                self.respond(403, b"Incorrect administration password")
                return
            self.server.reveal_failures.clear()
            settings = read_settings(self.server.secrets_root / service / "settings.json", service)
            if settings is None:
                self.respond(404, b"Deployment password not imported into Secrets Management")
                return
            if not settings.get("required", True):
                self.respond(404, b"Anonymous access: no active password")
                return
            body = json.dumps({"password": settings["password"]}).encode("utf-8")
            self.respond(200, body, "application/json; charset=utf-8")

    def update_secret(self, one, params):
        if self.server.secrets_root is None:
            raise ValueError("Secret management disabled")
        service = one("service")
        if service not in SERVICES:
            raise ValueError("Invalid service")
        intent = one("intent")
        if intent not in ("save", "test") or (intent == "test" and service != "talk"):
            raise ValueError("Invalid intent")
        path = self.server.secrets_root / service / "settings.json"
        with self.server.secrets_lock:
            previous = read_settings(path, service)
            username, password = one("username"), one("password")
            value = {"username": username, "password": password}
            same = previous is not None and previous["username"] == username
            if service == "talk":
                url = one("url").rstrip("/")
                same = same and previous["url"].rstrip("/") == url
                ca = one("ca_pem").strip()
                if "clear_ca" in params:
                    ca = ""
                elif not ca and previous is not None:
                    ca = previous["ca_pem"]
                value.update(url=url, ca_pem=ca)
            elif service in ("gigaset", "ldap"):
                policy = one("required")
                if policy not in ("0", "1"):
                    raise ValueError("Invalid authentication policy")
                value["required"] = policy == "1"
                if not value["required"]:
                    if one("allow_anonymous") != "1":
                        raise ValueError("Anonymous confirmation required")
                    value["password"] = ""
            if value.get("required", True) and not password and same:
                value["password"] = previous["password"]
            validate(service, value)
            if service == "talk":
                try:
                    client = TalkClient(value["url"], username, value["password"],
                                        timeout=10, ca_data=value["ca_pem"] or None)
                    normalize_snapshot(client.contacts())
                except (TalkError, ValueError, OSError):
                    raise ValueError("Talk connection failed") from None
                if intent == "test":
                    return "Talk connection verified. Nothing saved."
            # Recheck authentication after a potentially slow connection test.
            with self.server.password_lock:
                if not self.authorized_unlocked():
                    raise ValueError("Administration credentials changed")
                write_settings(path, service, value)
        return "Configuration saved. Service uses it on its next request or synchronization."

    def about(self, error=None, status=200):
        body = '<section class="panel"><h2>Runtime settings</h2><dl>'
        body += detail("Telephone region", self.server.directory.region or "Not configured")
        body += detail("Retry base (seconds)", self.server.schedule.interval)
        body += detail("Retry cap (seconds)", self.server.schedule.max_retry)
        body += '</dl><p>Connection settings and credentials are configured locally through environment variables and secret files. They are never shown here.</p></section>'
        body += '<p><a href="/secrets">Open Secrets Management</a></p>'
        # Keep the existing administration form here for backwards compatibility.
        body += self.admin_password_form(error)
        body += '<section class="panel"><h2>About</h2><p>Release candidate · MIT license</p><p><a href="https://github.com/SepuLeVrai/unifi-talk-directory-bridge" rel="noreferrer">Project repository</a></p><p>Not affiliated with Ubiquiti, Poly or Gigaset.</p></section>'
        self.html("Settings / About", "/about", body, status=status)

    def do_POST(self):
        if not self.authenticate():
            return
        if self.path not in ("/sync/request", "/sync/plan", "/clients/alias", "/polycom/save", "/admin/password", "/secrets/save", "/secrets/reveal"):
            self.respond(404, b"Not found")
            return
        try:
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                self.respond(415, b"Unsupported form encoding")
                return
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= size <= MAX_FORM:
                self.respond(413, b"Invalid form size")
                return
            params = parse_qs(self.rfile.read(size).decode("utf-8"), keep_blank_values=True, max_num_fields=32)
            def one(key):
                values = params.get(key, [])
                if len(values) != 1:
                    raise ValueError("Missing or duplicated field")
                return values[0]
            token = one("csrf")
            if not hmac.compare_digest(token.encode("utf-8"), self.server.csrf.encode("utf-8")):
                self.respond(403, b"Invalid request token")
                return
            if self.path == "/secrets/reveal":
                self.reveal_secret(one)
                return
            if self.path == "/secrets/save":
                message = self.update_secret(one, params)
                self.secrets_page(message)
                return
            if self.path == "/admin/password":
                self.server.change_password(one("current"), one("new"), one("confirm"))
                self.respond(303, headers={"Location": "/secrets"})
                return
            if self.path == "/sync/request":
                self.server.store.request_manual()
                location = "/synchronization"
            elif self.path == "/polycom/save":
                save_device(self.server.directory.cache, one("mac"), one("name"), one("profile"),
                            int(one("enabled")) if "enabled" in params else 0,
                            int(one("max_entries")), one("number_format"), int(one("poll_seconds")),
                            int(one("standalone")) if "standalone" in params else 0)
                location = "/polycom"
            elif self.path == "/clients/alias":
                set_alias(self.server.directory.cache, one("service"), one("source"), one("name"))
                location = "/clients"
            else:
                current, _ = self.server.store.get()
                mode = one("mode")
                selected_days = tuple(int(d) for d in params.get("days", []))
                times = tuple(t.strip() for t in one("times").splitlines() if t.strip())
                if mode != "calendar":
                    selected_days = selected_days or current.days
                    times = times or current.times
                plan = Plan(mode=mode, timezone=one("timezone"), days=selected_days,
                            times=times, interval_seconds=int(one("interval_seconds")))
                self.server.store.save(plan)
                location = "/synchronization?saved=1"
            self.respond(303, headers={"Location": location})
        except (ValueError, UnicodeError, OverflowError):
            if self.path == "/secrets/reveal":
                self.respond(400, b"Invalid reveal request")
            elif self.path == "/secrets/save":
                self.secrets_page("Configuration rejected. Verify credentials, policy, permissions and TLS trust. Existing configuration was not changed.", status=400)
            elif self.path == "/admin/password":
                self.about(error="Password change rejected. Verify the current password, length and confirmation.", status=400)
            elif self.path == "/polycom/save":
                self.polycom_edit(error="Invalid phone settings. Verify MAC, name, profile, capacity and polling interval.", status=400)
            elif self.path == "/clients/alias":
                self.client_edit(error="Invalid protocol, IP address or label.", status=400)
            else:
                self.synchronization(error="Invalid schedule or form. Check days, times, interval and time zone.", status=400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.respond(503, b"Service unavailable")


def main():
    os.umask(0o077)
    cache = Cache(os.environ["DIRECTORY_DB"])
    schedule = Schedule.from_env()
    default = Plan(mode="interval" if "SYNC_INTERVAL_SECONDS" in os.environ else "calendar",
                   interval_seconds=schedule.interval)
    directory = Directory(cache, os.environ.get("DIRECTORY_REGION"))
    password_file = Path(os.environ["ADMIN_PASSWORD_FILE"])
    password = password_file.read_bytes().rstrip(b"\r\n")
    writable_password = password_file if os.environ.get("ADMIN_PASSWORD_CHANGE", "0") == "1" else None
    host = os.environ.get("ADMIN_LISTEN", "127.0.0.1")
    port = int(os.environ.get("ADMIN_PORT", "8081"))
    cert, key = os.environ.get("ADMIN_TLS_CERT"), os.environ.get("ADMIN_TLS_KEY")
    if bool(cert) != bool(key):
        raise ValueError("Both TLS certificate and key are required")
    if not cert and host != "127.0.0.1" and os.environ.get("ADMIN_ALLOW_PLAINTEXT") != "1":
        raise ValueError("Non-loopback plaintext administration requires explicit opt-in")
    with AdminServer((host, port), directory, PlanStore(cache, default), schedule,
                     os.environ["ADMIN_USERNAME"], password, password_file=writable_password,
                     secrets_root=Path("/run/managed") if secrets_enabled() else None,
                     reveal_enabled=os.environ.get("ADMIN_SECRET_REVEAL", "0") == "1") as server:
        if cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
