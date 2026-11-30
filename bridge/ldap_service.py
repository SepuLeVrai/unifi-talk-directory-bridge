"""Authenticated, read-only LDAPv3 adapter for legacy directory clients."""
import hashlib
import hmac
import os
import re
from pathlib import Path

from ldaptor.protocols import pureldap as ldap
from ldaptor.protocols.ldap.ldapserver import LDAPServer
from twisted.internet.protocol import ServerFactory
from twisted.protocols.policies import TimeoutMixin

from .activity import record, record_connection
from .auth import auth_required
from .managed_secrets import read_settings, service_path
from .cache import Cache
from .directory import Directory, fold, digits

BASE_DN = "ou=contacts,dc=directory,dc=example"
BIND_DN = "cn=reader,dc=directory,dc=example"
MAX_RESULTS = 1000
MAX_MESSAGE = 65536


def as_text(value):
    if hasattr(value, "value"):
        value = value.value
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def attributes(contact):
    result = {
        "objectClass": ["top", "person", "organizationalPerson", "inetOrgPerson"],
        "uid": [contact.uid],
        "cn": [contact.name or contact.uid],
        "sn": [contact.last_name or contact.name or contact.uid],
        "givenName": [contact.first_name],
        "o": [contact.organization],
        "title": [contact.title],
        "telephoneNumber": [p.dial for p in contact.phones],
    }
    for label, attr in (("mobile", "mobile"), ("home", "homePhone")):
        result[attr] = [p.dial for p in contact.phones if p.label.casefold() == label]
    return {k: list(dict.fromkeys(v for v in values if v)) for k, values in result.items()
            if any(values)}


def contact_dn(contact):
    key = hashlib.sha256(contact.uid.encode("utf-8")).hexdigest()
    return "cn=" + key + "," + BASE_DN


def match_filter(f, attrs, depth=0):
    if depth > 16:
        raise ValueError("Filter nesting limit")
    lookup = {k.casefold(): v for k, v in attrs.items()}
    if isinstance(f, ldap.LDAPFilter_and):
        return all(match_filter(x, attrs, depth + 1) for x in f)
    if isinstance(f, ldap.LDAPFilter_or):
        return any(match_filter(x, attrs, depth + 1) for x in f)
    if isinstance(f, ldap.LDAPFilter_not):
        return not match_filter(f.value, attrs, depth + 1)
    if isinstance(f, ldap.LDAPFilter_present):
        return bool(lookup.get(as_text(f.value).casefold()))
    if isinstance(f, ldap.LDAPFilter_equalityMatch):
        key = as_text(f.attributeDesc).casefold()
        normalize = digits if key in ("telephonenumber", "mobile", "homephone") else fold
        needle = normalize(as_text(f.assertionValue))
        return bool(needle) and any(normalize(v) == needle for v in lookup.get(key, []))
    if isinstance(f, ldap.LDAPFilter_substrings):
        key = as_text(f.type).casefold()
        normalize = digits if key in ("telephonenumber", "mobile", "homephone") else fold
        pattern = ""
        if not f.substrings:
            raise ValueError("Empty substring filter")
        if not isinstance(f.substrings[0], ldap.LDAPFilter_substrings_initial):
            pattern += ".*"
        for i, part in enumerate(f.substrings):
            if i:
                pattern += ".*"
            pattern += re.escape(normalize(as_text(part.value)))
        if not isinstance(f.substrings[-1], ldap.LDAPFilter_substrings_final):
            pattern += ".*"
        return any(re.fullmatch(pattern, normalize(v), flags=re.DOTALL)
                   for v in lookup.get(key, []))
    raise ValueError("Unsupported LDAP filter")


def search_kind(f, depth=0):
    if depth > 16:
        return "other"
    if isinstance(f, (ldap.LDAPFilter_and, ldap.LDAPFilter_or)):
        kinds = {search_kind(child, depth + 1) for child in f}
        if "mixed" in kinds or {"name", "number"} <= kinds:
            return "mixed"
        if "number" in kinds:
            return "number"
        if "name" in kinds:
            return "name"
        return "other" if "other" in kinds else "browse"
    if isinstance(f, ldap.LDAPFilter_not):
        return search_kind(f.value, depth + 1)
    if isinstance(f, ldap.LDAPFilter_present):
        return "browse"
    if isinstance(f, ldap.LDAPFilter_equalityMatch):
        attr = as_text(f.attributeDesc).casefold()
    elif isinstance(f, ldap.LDAPFilter_substrings):
        attr = as_text(f.type).casefold()
    else:
        return "other"
    if attr in ("telephonenumber", "mobile", "homephone"):
        return "number"
    if attr in ("cn", "sn", "givenname", "o", "displayname"):
        return "name"
    return "browse" if attr == "objectclass" else "other"


def select_attrs(attrs, requested, types_only):
    names = {as_text(k).casefold() for k in requested}
    return [(k.encode(), [] if types_only else [v.encode("utf-8") for v in values])
            for k, values in attrs.items()
            if not names or "*" in names or k.casefold() in names]


class ReadOnlyLDAP(LDAPServer, TimeoutMixin):
    authenticated = False
    authenticated_config = None

    def connectionMade(self):
        super().connectionMade()
        self.setTimeout(60)
        record_connection(self.factory.directory.cache, "ldap", self.transport.getPeer().host)

    def connectionLost(self, reason):
        self.setTimeout(None)
        self.authenticated = False
        super().connectionLost(reason)

    def dataReceived(self, data):
        self.resetTimeout()
        if len(self.buffer) + len(data) > MAX_MESSAGE:
            self.transport.loseConnection()
            return
        try:
            super().dataReceived(data)
        except Exception:
            # Avoid logging malformed requests that may contain credentials.
            self.transport.loseConnection()

    def handle_LDAPBindRequest(self, request, controls, reply):
        result = self._bind(request, controls, reply)
        code = result.resultCode
        record(self.factory.directory.cache, "ldap", "bind",
               "success" if code == 0 else "denied",
               source=self.transport.getPeer().host, code=code)
        return result

    def _bind(self, request, controls, reply):
        self.authenticated = False
        self.checkControls(controls)
        if request.version != 3:
            return ldap.LDAPBindResponse(resultCode=2)
        auth = request.auth
        try:
            config = self.factory.auth_snapshot()
        except (ValueError, OSError):
            return ldap.LDAPBindResponse(resultCode=52)
        required, password, bind_dn = config
        if not required:
            if (isinstance(auth, bytes) and not auth and not as_text(request.dn)
                    and not getattr(request, "sasl", False)):
                return ldap.LDAPBindResponse(resultCode=0)
            return ldap.LDAPBindResponse(resultCode=49)
        if (not isinstance(auth, bytes) or not password
                or getattr(request, "sasl", False)
                or as_text(request.dn).casefold() != bind_dn.casefold()
                or not hmac.compare_digest(auth, password)):
            return ldap.LDAPBindResponse(resultCode=49)
        self.authenticated = True
        self.authenticated_config = config
        return ldap.LDAPBindResponse(resultCode=0)

    def handle_LDAPSearchRequest(self, request, controls, reply):
        count = 0

        def counted_reply(message):
            nonlocal count
            if isinstance(message, ldap.LDAPSearchResultEntry):
                count += 1
            return reply(message)

        result = self._search(request, controls, counted_reply)
        code = result.resultCode
        # Root DSE capability discovery is not a contact search.
        action = "discovery" if request.baseObject in (b"", "") else "search"
        try:
            kind = search_kind(request.filter) if action == "search" else None
        except (ValueError, UnicodeError, RecursionError):
            kind = "other" if action == "search" else None
        record(self.factory.directory.cache, "ldap", action,
               "success" if code == 0 else "limited" if code == 4 else "denied" if code == 50 else "failure",
               source=self.transport.getPeer().host, code=code, count=count,
               query_kind=kind)
        return result

    def _search(self, request, controls, reply):
        self.checkControls(controls)
        try:
            config = self.factory.auth_snapshot()
        except (ValueError, OSError):
            return ldap.LDAPSearchResultDone(resultCode=52)
        if config[0] and (not self.authenticated or self.authenticated_config != config):
            self.authenticated = False
            return ldap.LDAPSearchResultDone(resultCode=50)
        try:
            base = as_text(request.baseObject).casefold()
            scope = request.scope
            if scope not in (0, 1, 2):
                return ldap.LDAPSearchResultDone(resultCode=2)
            if base == "":
                if scope != 0:
                    return ldap.LDAPSearchResultDone(resultCode=32)
                entries = [("", {"objectClass": ["top"], "namingContexts": [BASE_DN],
                                  "supportedLDAPVersion": ["3"]})]
            elif base == BASE_DN.casefold():
                entries = []
                if scope in (0, 2):
                    entries.append((BASE_DN, {"objectClass": ["top", "organizationalUnit"],
                                              "ou": ["contacts"]}))
                if scope in (1, 2):
                    entries.extend((contact_dn(c), attributes(c))
                                   for c in self.factory.directory.snapshot() if c.phones)
            else:
                entries = [(contact_dn(c), attributes(c))
                           for c in self.factory.directory.snapshot()
                           if c.phones and contact_dn(c).casefold() == base]
                if not entries:
                    return ldap.LDAPSearchResultDone(resultCode=32)
                if scope == 1:
                    entries = []
            matched = [(dn, attrs) for dn, attrs in entries if match_filter(request.filter, attrs)]
            size = min(request.sizeLimit or MAX_RESULTS, MAX_RESULTS)
            for dn, attrs in matched[:size]:
                reply(ldap.LDAPSearchResultEntry(
                    objectName=dn.encode(),
                    attributes=select_attrs(attrs, request.attributes, request.typesOnly)))
            return ldap.LDAPSearchResultDone(resultCode=4 if len(matched) > size else 0)
        except (ValueError, UnicodeError, RecursionError):
            return ldap.LDAPSearchResultDone(resultCode=18)
        except Exception:
            return ldap.LDAPSearchResultDone(resultCode=80)

    def handle_LDAPAddRequest(self, request, controls, reply):
        return ldap.LDAPAddResponse(resultCode=53)

    def handle_LDAPModifyRequest(self, request, controls, reply):
        return ldap.LDAPModifyResponse(resultCode=53)

    def handle_LDAPDelRequest(self, request, controls, reply):
        return ldap.LDAPDelResponse(resultCode=53)

    def handle_LDAPModifyDNRequest(self, request, controls, reply):
        return ldap.LDAPModifyDNResponse(resultCode=53)

    def handle_LDAPCompareRequest(self, request, controls, reply):
        return ldap.LDAPCompareResponse(resultCode=53)

    def handle_LDAPExtendedRequest(self, request, controls, reply):
        return ldap.LDAPExtendedResponse(resultCode=53)

    def handle_LDAPAbandonRequest(self, request, controls, reply):
        return None

    def handleUnknown(self, request, controls, callback):
        return ldap.LDAPExtendedResponse(resultCode=2)


class DirectoryFactory(ServerFactory):
    protocol = ReadOnlyLDAP

    def __init__(self, directory, password=None, *, require_auth=True, managed_path=None):
        if require_auth and (not isinstance(password, bytes) or not password):
            raise ValueError("A dedicated nonempty LDAP password is required")
        self.directory = directory
        self.password = password
        self.auth_required = require_auth
        self.managed_path = managed_path

    def auth_snapshot(self):
        settings = read_settings(self.managed_path, "ldap") if self.managed_path else None
        if settings is None:
            return self.auth_required, self.password, BIND_DN
        return settings["required"], settings["password"].encode(), settings["username"]


def main():
    from twisted.internet import reactor, ssl
    os.umask(0o077)
    required = auth_required("LDAP_AUTH_REQUIRED")
    password = Path(os.environ["LDAP_PASSWORD_FILE"]).read_bytes().rstrip(b"\r\n") if required else None
    factory = DirectoryFactory(Directory(Cache(os.environ["DIRECTORY_DB"]),
                                         os.environ.get("DIRECTORY_REGION")), password,
                               require_auth=required, managed_path=service_path())
    host = os.environ.get("LDAP_LISTEN", "127.0.0.1")
    port = int(os.environ.get("LDAP_PORT", "1389"))
    cert, key = os.environ.get("LDAP_TLS_CERT"), os.environ.get("LDAP_TLS_KEY")
    if cert and key:
        reactor.listenSSL(port, factory, ssl.DefaultOpenSSLContextFactory(key, cert), interface=host)
    elif cert or key:
        raise ValueError("Both TLS certificate and key are required")
    elif host == "127.0.0.1" or os.environ.get("LDAP_ALLOW_PLAINTEXT") == "1":
        reactor.listenTCP(port, factory, interface=host)
    else:
        raise ValueError("Non-loopback plaintext LDAP requires explicit opt-in")
    reactor.run()


if __name__ == "__main__":
    main()
