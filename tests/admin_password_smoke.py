"""Exercise persistent admin password rotation in Compose with synthetic credentials."""
import base64
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OLD = os.environ["SMOKE_PASSWORD"]
NEW = "synthetic-rotated-admin-password"
URL = "http://127.0.0.1:8081"


def request(path, password, data=None):
    token = base64.b64encode(("admin:" + password).encode()).decode()
    req = urllib.request.Request(URL + path, data=data, headers={"Authorization": "Basic " + token})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def main():
    if sys.argv[1] == "change":
        status, page = request("/about", OLD)
        assert status == 200 and b"Change password" in page
        csrf = re.search(rb'name="csrf" value="([^"]+)"', page).group(1).decode()
        data = urllib.parse.urlencode({"csrf": csrf, "current": OLD, "new": NEW, "confirm": NEW}).encode()
        # urllib follows the redirect; old credentials must be rejected.
        assert request("/admin/password", OLD, data)[0] == 401
    for _ in range(30):
        try:
            if request("/", NEW)[0] == 200:
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        raise AssertionError("New password unavailable")
    assert request("/", OLD)[0] == 401
    print("Admin password rotation verified")


if __name__ == "__main__":
    main()
