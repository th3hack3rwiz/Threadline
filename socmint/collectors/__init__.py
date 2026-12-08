"""Platform collectors. Each collector writes through socmint.store so duplicates are merged."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ..config import settings


def valid_tz(name: str | None) -> str | None:
    """An IANA time zone name ("Asia/Kolkata") if Python knows it, else None."""
    if not name or not isinstance(name, str):
        return None
    try:
        ZoneInfo(name)
        return name
    except (ValueError, KeyError, OSError):
        return None


def inv_tz(inv: dict) -> str:
    """The time zone an investigation's dates are read in: the user's browser time zone when it was created (or its
    dates last changed); investigations from before 2026-12-07 use the configured default (Gulf time)."""
    opts = inv.get("options") or {}
    if isinstance(opts, str):
        import json
        opts = json.loads(opts or "{}")
    return valid_tz(opts.get("timezone")) or settings.timezone


def inv_window(inv: dict) -> tuple[datetime, datetime]:
    return window_utc(inv["start_date"], inv["end_date"], inv_tz(inv))


def window_utc(start: str, end: str, tz_name: str | None = None) -> tuple[datetime, datetime]:
    """Inclusive local-date range -> [start, end) UTC datetimes in the given (else the configured) time zone."""
    tz = ZoneInfo(valid_tz(tz_name) or settings.timezone)
    s = datetime.combine(date.fromisoformat(start), time.min, tz).astimezone(timezone.utc)
    e = datetime.combine(date.fromisoformat(end) + timedelta(days=1), time.min, tz).astimezone(timezone.utc)
    return s, e


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def search_terms(topic: dict) -> list[str]:
    terms: list[str] = []
    for key in ("keywords", "entities"):
        terms += [t.strip() for t in topic.get(key, []) if t and t.strip()]
    terms += ["#" + h.strip().lstrip("#") for h in topic.get("hashtags", []) if h and h.strip()]
    seen, out = set(), []
    for t in terms:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out
