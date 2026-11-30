"""Protocol-independent, read-only directory queries over a cached snapshot."""
from contextlib import closing
from dataclasses import dataclass
import re
import unicodedata

import phonenumbers


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


def digits(value):
    return "".join(str(unicodedata.decimal(c)) for c in value if c.isdecimal())


def validate_region(region):
    if region is None or region == "":
        return None
    region = region.upper()
    if region not in phonenumbers.SUPPORTED_REGIONS:
        raise ValueError("Invalid ISO 3166-1 telephone region")
    return region


def parse_number(raw, region=None):
    # Only interpret unambiguous telephone strings; preserve dial strings,
    # extensions and unknown numbers rather than guessing or dropping digits.
    if not re.fullmatch(r"[+\d\s().-]+", raw):
        return None
    candidate = raw.strip()
    if candidate.startswith("00"):
        candidate = "+" + candidate[2:]
    try:
        parsed = phonenumbers.parse(candidate, region)
    except phonenumbers.NumberParseException:
        return None
    if parsed.extension or not phonenumbers.is_possible_number(parsed):
        return None
    return parsed


@dataclass(frozen=True)
class Phone:
    raw: str
    label: str
    e164: str | None
    national: str | None

    @property
    def dial(self):
        return self.e164 or self.raw


@dataclass(frozen=True)
class Contact:
    uid: str
    first_name: str
    last_name: str
    organization: str
    title: str
    phones: tuple[Phone, ...]

    @property
    def name(self):
        return " ".join(filter(None, (self.first_name, self.last_name))) or self.organization


class Directory:
    def __init__(self, cache, region=None):
        self.cache = cache
        self.region = validate_region(region)

    def _phone(self, raw, label):
        parsed = parse_number(raw, self.region)
        if parsed is None:
            return Phone(raw, label, None, None)
        return Phone(raw, label,
                     phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164),
                     phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.NATIONAL))

    def snapshot(self):
        # Single SQL statement gives a consistent snapshot across both tables,
        # even if a synchronization is replacing rows concurrently.
        with closing(self.cache.connect()) as db:
            rows = db.execute("""
                SELECT c.uid, c.first_name, c.last_name, c.organization, c.title,
                       p.did, p.label
                FROM contacts c
                LEFT JOIN phone_numbers p ON p.uid = c.uid
                ORDER BY c.uid, p.ordinal
            """).fetchall()
        records = {}
        for uid, first, last, org, title, did, label in rows:
            entry = records.setdefault(uid, (uid, first, last, org, title, []))
            if did is not None:
                entry[5].append(self._phone(did, label))
        contacts = [Contact(*entry[:5], tuple(entry[5])) for entry in records.values()]
        return sorted(contacts, key=lambda c: (fold(c.last_name), fold(c.first_name),
                                               fold(c.organization), c.uid))

    def search(self, query="", *, limit=100, offset=0):
        if not isinstance(query, str) or len(query) > 256:
            raise ValueError("Invalid search query")
        if not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("Limit must be between 1 and 1000")
        if not isinstance(offset, int) or offset < 0:
            raise ValueError("Offset must be non-negative")
        query = query.strip()
        contacts = self.snapshot()
        if query and re.fullmatch(r"[+\d\s().-]+", query) and digits(query):
            qdigits = digits(query)
            parsed = parse_number(query, self.region)
            canonical = (digits(phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164))
                         if parsed else None)
            def matches(phone):
                if canonical and phone.e164 and canonical == digits(phone.e164):
                    return True
                variants = {digits(v) for v in (phone.raw, phone.e164, phone.national) if v}
                if phone.e164:
                    variants.add("00" + digits(phone.e164))
                return any(v.startswith(qdigits) for v in variants)
            contacts = [c for c in contacts if any(matches(p) for p in c.phones)]
        elif query:
            tokens = fold(query).split()
            contacts = [c for c in contacts if all(
                token in fold(" ".join((c.first_name, c.last_name, c.organization, c.title)))
                for token in tokens)]
        return contacts[offset:offset + limit]
