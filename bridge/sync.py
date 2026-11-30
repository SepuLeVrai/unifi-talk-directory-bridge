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
import time
from .scheduling import Plan, PlanStore, due_at, schedule_status

from .activity import record
from .cache import Cache, InvalidSnapshot
from .talk import TalkClient, TalkError
from .managed_secrets import read_settings, service_path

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

    def run_once(self, action="refresh"):
        # Single runner: do not start overlapping requests or mutate a session
        # concurrently. The future administration service can reuse this runner.
        with self._lock:
            try:
                self.cache.record_attempt()
                record(self.cache, "sync", action, "started")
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
                record(self.cache, "sync", action, "success", count=count)
                LOG.info("Synchronization successful: %d contacts", count)
                return True

            self.failures = min(self.failures + 1, 32)
            try:
                self.cache.record_failure(category)
            except sqlite3.Error:
                LOG.warning("Unable to persist synchronization status")
            record(self.cache, "sync", action, "failure", reason=category)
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


class PlannedWorker:
    """One worker owns the session; all manual and automatic requests serialize."""
    def __init__(self, runner, store):
        self.runner = runner
        self.store = store
        self.retry_at = 0.0
        self.last_plan = None

    def tick(self, now=None, monotonic=None):
        now = now or datetime.now(timezone.utc)
        monotonic = time.monotonic() if monotonic is None else monotonic
        plan, effective = self.store.get()
        version = (plan, effective)
        if version != self.last_plan:
            self.retry_at = 0.0
            self.last_plan = version
        manual = self.store.take_manual()
        due = due_at(plan, effective, self.runner.cache.sync_status(), now)
        if not manual and (due is None or due > now or monotonic < self.retry_at):
            return False
        success = self.runner.run_once("manual" if manual else "scheduled")
        if success:
            self.retry_at = 0.0
        else:
            # Backoff is independent of the calendar or refresh interval.
            # It is reset on restart/configuration change; no tight retry loop.
            self.retry_at = monotonic + self.runner.next_delay()
        return True

    def run_forever(self, stop):
        heartbeat = os.environ.get("SYNC_HEARTBEAT_FILE")
        while not stop.is_set():
            if heartbeat:
                Path(heartbeat).touch()
            self.tick()
            if heartbeat:
                Path(heartbeat).touch()
            stop.wait(5)


class ReloadingTalkClient:
    def __init__(self, path, timeout):
        self.path = path
        self.timeout = timeout
        self.current = None
        self.client = None

    def contacts(self):
        try:
            settings = read_settings(self.path, "talk")
            if self.client is None or settings != self.current:
                if settings is None:
                    client = legacy_talk_client(self.timeout)
                else:
                    client = TalkClient(settings["url"], settings["username"], settings["password"],
                                        timeout=self.timeout, ca_data=settings["ca_pem"] or None)
                self.client, self.current = client, settings
        except (ValueError, OSError):
            raise TalkError("Invalid managed Talk settings") from None
        return self.client.contacts()


def legacy_talk_client(timeout):
    password = Path(os.environ["TALK_PASSWORD_FILE"]).read_text(encoding="utf-8").rstrip("\r\n")
    if not password:
        raise ValueError("Empty UniFi service password")
    return TalkClient(
        os.environ["TALK_URL"], os.environ["TALK_USERNAME"], password,
        ca_file=os.environ.get("TALK_CA_FILE") or None, timeout=timeout,
    )



def build_runner(cache, schedule):
    timeout = int(os.environ.get("TALK_TIMEOUT_SECONDS", "15"))
    if not 1 <= timeout <= 120:
        raise ValueError("Invalid Talk request timeout")
    path = service_path()
    client = ReloadingTalkClient(path, timeout) if path else legacy_talk_client(timeout)
    return SyncRunner(client, cache, schedule,
                      allow_empty=os.environ.get("SYNC_ALLOW_EMPTY") == "1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="synchronize once and exit")
    mode.add_argument("--status", action="store_true", help="print cached status as JSON")
    mode.add_argument("--request", action="store_true", help="queue manual refresh for the worker")
    mode.add_argument("--set-plan", help="persist schedule settings as a JSON object")
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        schedule = Schedule.from_env()
        cache = Cache(os.environ["DIRECTORY_DB"])
        default = Plan(mode="interval" if "SYNC_INTERVAL_SECONDS" in os.environ else "calendar",
                       interval_seconds=schedule.interval)
        store = PlanStore(cache, default)
        if args.status:
            print(json.dumps(schedule_status(store, snapshot_status(cache, schedule.stale_after))))
            return 0
        if args.request:
            store.request_manual()
            return 0
        if args.set_plan is not None:
            store.save(Plan.from_dict(json.loads(args.set_plan)))
            return 0
        runner = build_runner(cache, schedule)
        if args.once:
            return 0 if runner.run_once() else 1
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        PlannedWorker(runner, store).run_forever(stop)
        return 0
    except Exception as error:
        LOG.error("Synchronization initialization failed: %s", type(error).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
