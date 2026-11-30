"""Periodic synchronization, bounded backoff and sanitized persisted status."""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import signal
import sqlite3
import threading

from .cache import Cache, InvalidSnapshot
from .talk import TalkClient, TalkError

LOG = logging.getLogger("bridge.sync")


@dataclass(frozen=True)
class Schedule:
    interval: int = 300
    max_retry: int = 900
    stale_after: int = 900

    def __post_init__(self):
        if not 10 <= self.interval <= 86400:
            raise ValueError("Sync interval must be between 10 and 86400 seconds")
        if not self.interval <= self.max_retry <= 86400:
            raise ValueError("Maximum retry delay must be at least the sync interval")
        if not self.interval <= self.stale_after <= 604800:
            raise ValueError("Stale threshold must be at least the sync interval")

    @classmethod
    def from_env(cls):
        interval = int(os.environ.get("SYNC_INTERVAL_SECONDS", "300"))
        return cls(
            interval,
            int(os.environ.get("SYNC_MAX_RETRY_SECONDS", str(max(interval, 900)))),
            int(os.environ.get("SYNC_STALE_AFTER_SECONDS", str(max(interval * 3, 900)))),
        )


def snapshot_status(cache, stale_after, now=None):
    state = cache.sync_status()
    now = now or datetime.now(timezone.utc)
    last = state["last_success"]
    if last is None:
        age = None
    else:
        age = max(0, int((now - datetime.fromisoformat(last)).total_seconds()))
    state["age_seconds"] = age
    state["ready"] = last is not None
    state["stale"] = age is None or age >= stale_after
    return state


class SyncRunner:
    def __init__(self, client, cache, schedule=None, allow_empty=False):
        self.client = client
        self.cache = cache
        self.schedule = schedule or Schedule()
        self.allow_empty = allow_empty
        self.failures = 0
        self._lock = threading.Lock()

    def run_once(self):
        # Single runner: do not start overlapping requests or mutate a session
        # concurrently. The future administration service can reuse this runner.
        with self._lock:
            try:
                self.cache.record_attempt()
                count = self.cache.replace(self.client.contacts(), allow_empty=self.allow_empty)
            except TalkError:
                category = "upstream"
            except InvalidSnapshot:
                category = "invalid_snapshot"
            except sqlite3.Error:
                category = "storage"
            except Exception:
                category = "unexpected"
            else:
                self.failures = 0
                LOG.info("Synchronization successful: %d contacts", count)
                return True

            self.failures = min(self.failures + 1, 32)
            try:
                self.cache.record_failure(category)
            except sqlite3.Error:
                LOG.warning("Unable to persist synchronization status")
            LOG.warning("Synchronization failed: %s; retaining last valid snapshot", category)
            return False

    def next_delay(self):
        if not self.failures:
            return self.schedule.interval
        return min(self.schedule.max_retry,
                   self.schedule.interval * (2 ** (self.failures - 1)))

    def run_forever(self, stop):
        # Immediate first attempt, followed by fixed delays measured after each
        # attempt. Event.wait makes shutdown interruptible during the delay.
        while not stop.is_set():
            self.run_once()
            stop.wait(self.next_delay())


def build_runner(cache, schedule):
    password = Path(os.environ["TALK_PASSWORD_FILE"]).read_text(encoding="utf-8").rstrip("\r\n")
    if not password:
        raise ValueError("Empty UniFi service password")
    timeout = int(os.environ.get("TALK_TIMEOUT_SECONDS", "15"))
    if not 1 <= timeout <= 120:
        raise ValueError("Invalid Talk request timeout")
    client = TalkClient(
        os.environ["TALK_URL"], os.environ["TALK_USERNAME"], password,
        ca_file=os.environ.get("TALK_CA_FILE") or None, timeout=timeout,
    )
    return SyncRunner(client, cache, schedule,
                      allow_empty=os.environ.get("SYNC_ALLOW_EMPTY") == "1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="synchronize once and exit")
    mode.add_argument("--status", action="store_true", help="print cached status as JSON")
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        schedule = Schedule.from_env()
        cache = Cache(os.environ["DIRECTORY_DB"])
        if args.status:
            print(json.dumps(snapshot_status(cache, schedule.stale_after)))
            return 0
        runner = build_runner(cache, schedule)
        if args.once:
            return 0 if runner.run_once() else 1
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        runner.run_forever(stop)
        return 0
    except Exception as error:
        LOG.error("Synchronization initialization failed: %s", type(error).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
