"""Exercise the optional provisioning container using fictional contacts."""
import os
import urllib.error
import xml.etree.ElementTree as ET
from tests.compose_smoke import get


def main():
    secret = os.environ["SMOKE_PASSWORD"]
    path = "/020000000001-directory.xml"
    data = get(8082, path, "polycom", secret)
    assert ET.fromstring(data).findtext("item_list/item/ct") == "+12025550101"
    master = ET.fromstring(get(8082, "/020000000001.cfg", "polycom", secret))
    assert master.get("CONFIG_FILES") == "020000000001-directory-settings.cfg"
    for path, username, code in ((path, None, 401), ("/020000000002-directory.xml", "polycom", 404)):
        try:
            get(8082, path, username, secret)
        except urllib.error.HTTPError as error:
            assert error.code == code
        else:
            raise AssertionError("Unexpected provisioning access")
    assert b"Synthetic phone" in get(8081, "/polycom", "admin", secret)
    assert b"020000000001" in get(8081, "/activity?service=polycom", "admin", secret)
    print("Polycom provisioning smoke checks passed")


if __name__ == "__main__":
    main()
