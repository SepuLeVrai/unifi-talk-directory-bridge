"""One-shot synchronization CLI for initial integration testing."""
import os
import sys
from pathlib import Path
from .cache import Cache, InvalidSnapshot
from .talk import TalkClient, TalkError


def main():
    os.umask(0o077)
    try:
        password = Path(os.environ["TALK_PASSWORD_FILE"]).read_text(encoding="utf-8").rstrip("\r\n")
        client = TalkClient(
            os.environ["TALK_URL"], os.environ["TALK_USERNAME"], password,
            ca_file=os.environ.get("TALK_CA_FILE") or None
        )
        cache = Cache(os.environ["DIRECTORY_DB"])
        count = cache.replace(client.contacts())
        print("Synchronization successful: {} contacts".format(count))
        return 0
    except (TalkError, InvalidSnapshot) as error:
        print("Synchronization failed: {}".format(error), file=sys.stderr)
    except Exception as error:
        print("Synchronization failed: {}".format(type(error).__name__), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
