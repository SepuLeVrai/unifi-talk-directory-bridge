"""Persistent, timezone-aware synchronization settings and due-time calculation."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc


@dataclass(frozen=True)
class Plan:
    mode: str = "calendar"
    timezone: str = "UTC"
    days: tuple = (0, 1, 2, 3, 4, 5, 6)
    times: tuple = ("00:00",)
    interval_seconds: int = 300

    def __post_init__(self):
        if self.mode not in ("calendar", "interval", "manual"):
            raise ValueError("Unknown synchronization mode")
        if not isinstance(self.timezone, str) or len(self.timezone) > 128:
            raise ValueError("Invalid time zone")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Invalid IANA time zone") from exc
        if (not isinstance(self.days, (tuple, list)) or not self.days or
                any(type(d) is not int or not 0 <= d <= 6 for d in self.days)):
            raise ValueError("Select weekdays from 0 (Monday) to 6 (Sunday)")
        if (not isinstance(self.times, (tuple, list)) or not 1 <= len(self.times) <= 48 or
                any(not isinstance(t, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t)
                    for t in self.times)):
            raise ValueError("Select 1 to 48 times in HH:MM format")
        if type(self.interval_seconds) is not int or not 10 <= self.interval_seconds <= 86400:
            raise ValueError("Interval must be between 10 and 86400 seconds")
        object.__setattr__(self, "days", tuple(sorted(set(self.days))))
        object.__setattr__(self, "times", tuple(sorted(set(self.times))))

    def as_dict(self):
        return {"mode": self.mode, "timezone": self.timezone,
                "days": list(self.days), "times": list(self.times),
                "interval_seconds": self.interval_seconds}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Schedule must be an object")
        if set(data) - {"mode", "timezone", "days", "times", "interval_seconds"}:
            raise ValueError("Unknown schedule settings")
        return cls(**data)

    def _slots(self, now):
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("An aware datetime is required")
        zone = ZoneInfo(self.timezone)
        day = now.astimezone(zone).date()
        # Two weeks each way cover weekly rules and a skipped DST occurrence.
        for offset in range(-14, 15):
            date = day + timedelta(days=offset)
            if date.weekday() not in self.days:
                continue
            for text in self.times:
                hour, minute = map(int, text.split(":"))
                local = datetime(date.year, date.month, date.day, hour, minute, tzinfo=zone, fold=0)
                instant = local.astimezone(UTC)
                # Skip nonexistent wall-clock times. For duplicated fall-back
                # times, use the first occurrence only.
                if instant.astimezone(zone).replace(tzinfo=None) == local.replace(tzinfo=None):
                    yield instant

    def previous_slot(self, now):
        if self.mode != "calendar":
            return None
        return max((s for s in self._slots(now) if s <= now), default=None)

    def next_slot(self, now):
        if self.mode != "calendar":
            return None
        return min((s for s in self._slots(now) if s > now), default=None)


class PlanStore:
    """Single persisted settings record and coalescing manual request flag."""
    def __init__(self, cache, default=None):
        self.cache = cache
        self.default = default or Plan()

    def get(self):
        with closing(self.cache.connect()) as db:
            row = db.execute("SELECT value FROM metadata WHERE key='sync_plan'").fetchone()
        if not row:
            return self.default, None
        record = json.loads(row[0])
        return Plan.from_dict(record["plan"]), datetime.fromisoformat(record["effective_at"])

    def save(self, plan, now=None):
        if not isinstance(plan, Plan):
            raise ValueError("Invalid plan")
        now = now or datetime.now(UTC)
        with closing(self.cache.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                       ("sync_plan", json.dumps({"plan": plan.as_dict(),
                                                "effective_at": now.isoformat()})))

    def request_manual(self):
        with closing(self.cache.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('sync_manual_pending','1')")

    def manual_pending(self):
        with closing(self.cache.connect()) as db:
            return db.execute("SELECT 1 FROM metadata WHERE key='sync_manual_pending'").fetchone() is not None

    def take_manual(self):
        with closing(self.cache.connect()) as db, db:
            result = db.execute("DELETE FROM metadata WHERE key='sync_manual_pending'")
            return result.rowcount > 0


def parse_timestamp(value):
    return datetime.fromisoformat(value) if value else None


def due_at(plan, effective_at, state, now):
    """Return the next or overdue automatic occurrence; manual mode returns None."""
    if plan.mode == "manual":
        return None
    success = parse_timestamp(state.get("last_success"))
    if success is None:
        return now  # bootstrap without waiting until the first planned slot
    if plan.mode == "interval":
        return max(success, effective_at or success) + timedelta(seconds=plan.interval_seconds)
    slot = plan.previous_slot(now)
    if slot is not None and slot > success and (effective_at is None or slot >= effective_at):
        return slot
    return plan.next_slot(now)


def schedule_status(store, state, now=None, grace_seconds=900):
    now = now or datetime.now(UTC)
    plan, effective = store.get()
    due = due_at(plan, effective, state, now)
    success = parse_timestamp(state.get("last_success"))
    return {
        **state,
        "plan": plan.as_dict(),
        "manual_pending": store.manual_pending(),
        "next_due": due.isoformat() if due else None,
        "stale": success is None or (due is not None and now >= due + timedelta(seconds=grace_seconds)),
    }
