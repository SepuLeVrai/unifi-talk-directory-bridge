"""Exercise live overrides across isolated Compose mounts with fictional credentials."""
import base64
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from ldap3 import Connection, Server
from bridge.ldap_service import BASE_DN
from tests.compose_smoke import get

OLD = os.environ["SMOKE_PASSWORD"]
NEW = "0123456789abcdef0123456789abcd"
BASE = "http://127.0.0.1:8081"


def save(service, **fields):
    page = get(8081, "/secrets", "admin", OLD)
    csrf = re.search(rb'name="csrf" value="([^"]+)"', page).group(1).decode()
    data = urllib.parse.urlencode(dict(service=service, intent="save", csrf=csrf, **fields)).encode()
    token = base64.b64encode(("admin:" + OLD).encode()).decode()
    request = urllib.request.Request(BASE + "/secrets/save", data=data,
                                    headers={"Authorization": "Basic " + token})
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200 and b"Configuration saved" in response.read()


def denied(port, path, user, password):
    try:
        get(port, path, user, password)
    except urllib.error.HTTPError as error:
        assert error.code == 401
    else:
        raise AssertionError("Previous credentials still accepted")


def main():
    path = "/020000000001-directory.xml"
    save("polycom", username="rotated-phone", password=NEW)
    import json
    page = get(8081, "/secrets", "admin", OLD)
    assert NEW.encode() not in page
    csrf = re.search(rb'name="csrf" value="([^"]+)"', page).group(1).decode()
    data = urllib.parse.urlencode(dict(service="polycom", current=OLD, csrf=csrf)).encode()
    token = base64.b64encode(("admin:" + OLD).encode()).decode()
    request = urllib.request.Request(BASE + "/secrets/reveal", data=data,
                                    headers={"Authorization": "Basic " + token, "X-Directory-Reveal": "1"})
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.headers["Cache-Control"] == "no-store"
        assert json.load(response) == {"password": NEW}
    denied(8082, path, "polycom", OLD)
    assert b"+12025550101" in get(8082, path, "rotated-phone", NEW)
    url = "http://127.0.0.1:8082" + path
    manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    manager.add_password("Polycom directory", url, "rotated-phone", NEW)
    with urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(manager)).open(url, timeout=5) as response:
        assert b"+12025550101" in response.read()
    path = "/gigaset/search?command=get_list&ln=Example"
    save("gigaset", username="rotated-reader", password=NEW, required="1")
    denied(8080, path, None, OLD)
    assert b"+12025550101" in get(8080, path, "rotated-reader", NEW)
    save("gigaset", username="rotated-reader", password="", required="0", allow_anonymous="1")
    assert b"+12025550101" in get(8080, path, None, OLD)
    dn = "cn=rotated,dc=directory,dc=example"
    save("ldap", username=dn, password=NEW, required="1")
    with Connection(Server("127.0.0.1", port=1389), user=dn, password=NEW,
                    auto_bind=True, receive_timeout=5) as conn:
        assert conn.search(BASE_DN, "(sn=Example)", attributes=["telephoneNumber"])
        save("ldap", username=dn, password="synthetic-next-password", required="1")
        assert not conn.search(BASE_DN, "(sn=Example)", attributes=["telephoneNumber"])
    print("Managed phone credential changes verified")


if __name__ == "__main__":
    main()
