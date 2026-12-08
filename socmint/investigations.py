"""Create / list / delete investigations."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from .db import connect, dumps, one, utcnow


class InvalidInput(ValueError):
    pass


ENTITY_MAX_WORDS = 4


def split_terms(terms) -> list[str]:
    """One free-text box -> terms: split on commas, semicolons and new lines; '#a #b' are two hashtags."""
    raw = terms if isinstance(terms, list) else [terms or ""]
    out: list[str] = []
    for chunk in raw:
        for t in re.split(r"[,;\n،]+", str(chunk)):
            t = t.strip()
            if t.startswith("#"):
                out += ["#" + h for h in re.split(r"[\s#]+", t) if h]
            elif t:
                out.append(t)
    return list(dict.fromkeys(out))


def normalize_topic(topic: dict) -> dict:
    topic = dict(topic or {})
    # Single search box: every term is searched on every platform the same way. It is stored in the existing
    # fields so all analysis keeps working: '#tag' -> hashtags; short names (<= 4 words: people, brands,
    # organisations, events) -> entities, which also make claims about them check-worthy; longer phrases -> keywords.
    for t in split_terms(topic.pop("terms", None) or []):
        if t.startswith("#"):
            topic.setdefault("hashtags", []).append(t[1:])
        elif len(t.split()) <= ENTITY_MAX_WORDS:
            topic.setdefault("entities", []).append(t)
        else:
            topic.setdefault("keywords", []).append(t)
    clean = {k: list(dict.fromkeys(str(v).strip() for v in topic.get(k, []) if str(v).strip()))
             for k in ("keywords", "hashtags", "entities")}
    # Hashtags: "chinesespy #JensenHuang" or "#a,#b" are several hashtags, never one with a space in it.
    tags: list[str] = []
    for h in clean["hashtags"]:
        tags += [t for t in re.split(r"[\s,#]+", h) if t]
    clean["hashtags"] = list(dict.fromkeys(tags))
    return clean


def create(*, name: str, topic: dict, start_date: str, end_date: str, platforms: list[str], mode: str,
           options: dict | None = None) -> int:
    platforms = [p for p in dict.fromkeys(platforms) if p in ("telegram", "youtube")]
    if not platforms:
        raise InvalidInput("Select at least one platform (telegram, youtube).")
    try:
        s, e = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except ValueError as ex:
        raise InvalidInput("Dates must be YYYY-MM-DD.") from ex
    if e < s:
        raise InvalidInput("End date is before start date.")
    clean = normalize_topic(topic)
    if not any(clean.values()):
        raise InvalidInput("Enter at least one search term (keyword, hashtag, person, brand, organisation or event).")
    if mode not in ("live", "demo"):
        raise InvalidInput("mode must be live or demo")
    now = utcnow()
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO investigations(name, topic, start_date, end_date, platforms, options, mode, status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (name.strip() or "Untitled investigation", dumps(clean), start_date, end_date, dumps(platforms),
             dumps(options or {}), mode, "queued", now, now))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def create_demo(use_llm: bool = True) -> int:
    from .demo.generator import DEMO_END, DEMO_START, DEMO_TOPIC
    return create(name="[SYNTHETIC DEMO] Saltmere plant shutdown", topic=DEMO_TOPIC, start_date=DEMO_START,
                  end_date=DEMO_END, platforms=["telegram", "youtube"], mode="demo", options={"use_llm": use_llm})


def change_dates(inv_id: int, start_date: str, end_date: str, apply: bool = False, tz: str | None = None) -> dict | None:
    """New date range for an existing live investigation. Returns what changes: whether the range widens (days never
    collected -> needs Re-collect) and how many stored records fall outside it. With apply=True the dates are saved,
    records outside the new range (top-level posts/videos and their comments/replies) are removed, and the previous
    analysis is cleared (it is recomputed by the run that follows)."""
    from .collectors import inv_tz, iso_z, valid_tz, window_utc
    from .store import clear_analysis
    try:
        s, e = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except ValueError as ex:
        raise InvalidInput("Dates must be YYYY-MM-DD.") from ex
    if e < s:
        raise InvalidInput("End date is before start date.")
    if e > date.today() + timedelta(days=1):
        raise InvalidInput("End date is in the future.")
    conn = connect()
    try:
        inv = one(conn, "SELECT id, mode, start_date, end_date, options FROM investigations WHERE id=?", (inv_id,))
        if not inv:
            return None
        if inv["mode"] == "demo":
            raise InvalidInput("The demonstration dataset has a fixed date range.")
        old_s, old_e = date.fromisoformat(inv["start_date"]), date.fromisoformat(inv["end_date"])
        tz_name = valid_tz(tz) or inv_tz(inv)          # the dates are the user's days, in their time zone
        ws, we = window_utc(start_date, end_date, tz_name)
        ws, we = iso_z(ws), iso_z(we)
        # a record belongs to the range of its top-level post/video (comments may come later than the video)
        all_items = conn.execute("SELECT id, parent_item_id, published_at FROM items WHERE investigation_id=?",
                                 (inv_id,)).fetchall()
        parent = {i: p for i, p, _ in all_items}
        pub = {i: t for i, _, t in all_items}

        def root(i: int) -> int:
            seen = 0
            while parent.get(i) and parent[i] in parent and seen < 10:
                i, seen = parent[i], seen + 1
            return i
        outside = [i for i in parent if not (ws <= (pub[root(i)] or "") < we)]
        top_outside = sum(1 for i in outside if not parent[i])
        widens = s < old_s or e > old_e
        note = (f"Date range changed from {inv['start_date']} - {inv['end_date']} to {start_date} - {end_date}"
                + (f"; removed {len(outside)} stored records outside the new range" if outside else ""))
        res = {"old": [inv["start_date"], inv["end_date"]], "new": [start_date, end_date], "widens": widens,
               "outside": len(outside), "outside_top": top_outside, "total": len(all_items), "note": note,
               "changed": (s, e) != (old_s, old_e)}
        if apply:
            if outside:
                # children before parents (parent_item_id has no ON DELETE action)
                depth = {i: 0 for i in outside}
                for i in outside:
                    j, d = i, 0
                    while parent.get(j) and d < 10:
                        j, d = parent[j], d + 1
                    depth[i] = d
                clear_analysis(conn, inv_id)
                for i in sorted(outside, key=lambda x: -depth[x]):
                    conn.execute("DELETE FROM items WHERE id=?", (i,))
                conn.execute("DELETE FROM accounts WHERE investigation_id=? AND id NOT IN (SELECT account_id FROM items "
                             "WHERE investigation_id=? AND account_id IS NOT NULL UNION SELECT container_id FROM items "
                             "WHERE investigation_id=? AND container_id IS NOT NULL UNION SELECT fwd_account_id FROM items "
                             "WHERE investigation_id=? AND fwd_account_id IS NOT NULL)", (inv_id,) * 4)
            opts = inv.get("options") or {}
            opts = {**(json.loads(opts) if isinstance(opts, str) else opts), "timezone": tz_name}
            conn.execute("UPDATE investigations SET start_date=?, end_date=?, options=?, updated_at=? WHERE id=?",
                         (start_date, end_date, dumps(opts), utcnow(), inv_id))
            conn.commit()
        return res
    finally:
        conn.close()


def delete(inv_id: int) -> bool:
    conn = connect()
    try:
        if not one(conn, "SELECT id FROM investigations WHERE id=?", (inv_id,)):
            return False
        # narrative_items cascade from narratives; items/accounts cascade from investigations
        conn.execute("DELETE FROM investigations WHERE id=?", (inv_id,))
        conn.commit()
        return True
    finally:
        conn.close()
