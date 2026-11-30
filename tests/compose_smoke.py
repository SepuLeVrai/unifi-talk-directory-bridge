"""Exercise all four containers against fictional, preseeded data."""
import base64
import os
import urllib.request
import xml.etree.ElementTree as ET

from ldap3 import Connection, Server

from bridge.ldap_service import BASE_DN, BIND_DN


def get(port, path, username, password):
    headers = {}
    if username is not None:
        token = base64.b64encode((username + ":" + password).encode()).decode()
        headers["Authorization"] = "Basic " + token
    request = urllib.request.Request("http://127.0.0.1:" + str(port) + path, headers=headers)
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.read()


def main():
    secret = os.environ["SMOKE_PASSWORD"]
    anonymous = os.environ.get("SMOKE_ANONYMOUS") == "1"
    ldap_enabled = os.environ.get("SMOKE_LDAP") == "1"
    if ldap_enabled:
        ldap_auth = {} if anonymous else {"user": BIND_DN, "password": secret}
        with Connection(Server("127.0.0.1", port=1389), **ldap_auth,
                        auto_bind=True, receive_timeout=5) as ldap:
            assert ldap.search(BASE_DN, "(sn=Example)", attributes=["telephoneNumber"])
            assert "+12025550101" in ldap.entries[0].telephoneNumber.values

    body = get(8080, "/gigaset/search?command=get_list&ln=Example", None if anonymous else "reader", secret)
    assert ET.fromstring(body).findtext("entry/hm") == "+12025550101"
    page = get(8081, "/", "admin", secret).decode()
    assert page.count("TCP reachable") == (3 if ldap_enabled else 2)
    assert "Cached directory" in page
    contacts = get(8081, "/contacts", "admin", secret).decode()
    assert "Example" in contacts and "+12025550101" in contacts
    assert b"+12025550101" in get(8081, "/export.vcf", "admin", secret)
    activity = get(8081, "/activity", "admin", secret).decode()
    assert "Search type" in activity and "name" in activity
    clients = get(8081, "/clients", "admin", secret).decode()
    assert "Last number search" in clients and "GIGASET" in clients
    if ldap_enabled:
        assert "LDAP" in clients
    print("Compose protocol smoke checks passed")


if __name__ == "__main__":
    main()
