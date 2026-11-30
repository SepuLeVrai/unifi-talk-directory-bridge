"""Local liveness checks. Upstream outages must not invalidate a cached directory."""
import argparse
import os
from pathlib import Path
import socket
import sys
import time


def tcp_ready(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except OSError:
        return False


def worker_ready(path, max_age=600, now=None):
    try:
        age = (time.time() if now is None else now) - Path(path).stat().st_mtime
        return -5 <= age <= max_age
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("tcp", "sync"))
    parser.add_argument("port", type=int, nargs="?")
    args = parser.parse_args()
    if args.mode == "tcp":
        if args.port is None or not 1 <= args.port <= 65535:
            parser.error("A valid TCP port is required")
        ready = tcp_ready(args.port)
    else:
        ready = worker_ready(os.environ.get("SYNC_HEARTBEAT_FILE", "/tmp/sync-heartbeat"))
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
