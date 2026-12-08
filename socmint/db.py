"""SQLite persistence (WAL mode, FTS5 full-text search).

One file under data/ holds every investigation. Each collected record keeps its
original text, source URL, timestamps and raw API payload so findings can always
be traced back to evidence.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .config import settings

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS investigations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    topic           TEXT NOT NULL,          -- JSON {keywords, hashtags, entities}
    start_date      TEXT NOT NULL,          -- ISO date (inclusive)
    end_date        TEXT NOT NULL,          -- ISO date (inclusive)
    platforms       TEXT NOT NULL,          -- JSON ["telegram","youtube"]
    options         TEXT NOT NULL DEFAULT '{}',
    mode            TEXT NOT NULL CHECK (mode IN ('live','demo')),
    status          TEXT NOT NULL DEFAULT 'created',
    stage           TEXT,
    progress        REAL NOT NULL DEFAULT 0,
    error           TEXT,
    stats           TEXT NOT NULL DEFAULT '{}',
    analysis_meta   TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    ts               TEXT NOT NULL,
    platform         TEXT,
    level            TEXT NOT NULL,
    message          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    platform         TEXT NOT NULL,
    external_id      TEXT NOT NULL,
    kind             TEXT NOT NULL,          -- tg_channel | tg_group | tg_user | yt_channel | yt_commenter
    handle           TEXT,
    display_name     TEXT,
    url              TEXT,
    description      TEXT,
    created_at       TEXT,                   -- only when the platform exposes it
    created_at_source TEXT,                  -- where created_at came from (or NULL)
    followers        INTEGER,
    avatar_url       TEXT,
    avatar_hash      TEXT,                   -- 64-bit perceptual hash (hex) of the profile image
    is_reference     INTEGER NOT NULL DEFAULT 0,   -- designated authoritative reference source
    metadata         TEXT NOT NULL DEFAULT '{}',
    is_synthetic     INTEGER NOT NULL DEFAULT 0,
    UNIQUE (investigation_id, platform, external_id)
);

CREATE TABLE IF NOT EXISTS items (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    platform         TEXT NOT NULL,
    item_type        TEXT NOT NULL,          -- tg_message | yt_video | yt_comment | yt_reply
    external_id      TEXT NOT NULL,
    account_id       INTEGER REFERENCES accounts(id),   -- author
    container_id     INTEGER REFERENCES accounts(id),   -- channel/group the item appeared in
    parent_item_id   INTEGER REFERENCES items(id),      -- comment -> video, reply -> comment
    title            TEXT,
    text             TEXT NOT NULL DEFAULT '',
    lang             TEXT,
    published_at     TEXT NOT NULL,          -- ISO-8601 UTC
    url              TEXT,
    views            INTEGER,
    likes            INTEGER,
    comment_count    INTEGER,
    forwards         INTEGER,
    reply_count      INTEGER,
    fwd_from         TEXT,                   -- JSON {account_external_id, name, message_id, date} or NULL
    fwd_account_id   INTEGER REFERENCES accounts(id),
    media            TEXT,                   -- JSON metadata only (type, size, duration, thumbnail)
    links            TEXT NOT NULL DEFAULT '[]',
    raw              TEXT,
    content_hash     TEXT,                   -- sha1 of normalised text (exact duplicates)
    simhash          TEXT,                   -- 64-bit simhash (near duplicates)
    is_synthetic     INTEGER NOT NULL DEFAULT 0,
    collected_at     TEXT NOT NULL,
    UNIQUE (investigation_id, platform, external_id)
);
CREATE INDEX IF NOT EXISTS ix_items_inv_time ON items(investigation_id, published_at);
CREATE INDEX IF NOT EXISTS ix_items_account ON items(account_id);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    title, text, content='items', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
    INSERT INTO items_fts(rowid, title, text) VALUES (new.id, coalesce(new.title,''), new.text);
END;
CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
    INSERT INTO items_fts(items_fts, rowid, title, text) VALUES ('delete', old.id, coalesce(old.title,''), old.text);
END;
CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE OF title, text ON items BEGIN
    INSERT INTO items_fts(items_fts, rowid, title, text) VALUES ('delete', old.id, coalesce(old.title,''), old.text);
    INSERT INTO items_fts(rowid, title, text) VALUES (new.id, coalesce(new.title,''), new.text);
END;

CREATE TABLE IF NOT EXISTS narratives (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    cluster_key      INTEGER NOT NULL,
    title            TEXT NOT NULL,
    summary          TEXT NOT NULL,
    category         TEXT NOT NULL,
    key_claims       TEXT NOT NULL DEFAULT '[]',
    top_terms        TEXT NOT NULL DEFAULT '[]',
    method           TEXT NOT NULL,          -- llm | deterministic
    model            TEXT,
    size             INTEGER NOT NULL,
    first_seen       TEXT,
    last_seen        TEXT,
    platforms        TEXT NOT NULL DEFAULT '{}',
    engagement       INTEGER NOT NULL DEFAULT 0,
    trend            TEXT NOT NULL DEFAULT '{}',
    representative_ids TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS narrative_items (
    narrative_id     INTEGER NOT NULL REFERENCES narratives(id) ON DELETE CASCADE,
    item_id          INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    similarity       REAL,
    PRIMARY KEY (narrative_id, item_id)
);

CREATE TABLE IF NOT EXISTS claims (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    narrative_id     INTEGER REFERENCES narratives(id) ON DELETE SET NULL,
    text             TEXT NOT NULL,
    item_ids         TEXT NOT NULL DEFAULT '[]',
    extraction_method TEXT NOT NULL,
    check_worthy     INTEGER NOT NULL DEFAULT 1,
    verdict          TEXT NOT NULL,
    confidence       REAL NOT NULL,
    confidence_label TEXT NOT NULL,
    explanation      TEXT NOT NULL,
    framing_flags    TEXT NOT NULL DEFAULT '[]',
    evidence         TEXT NOT NULL DEFAULT '[]',
    assessment_method TEXT NOT NULL,
    narrative_stance TEXT
);

CREATE TABLE IF NOT EXISTS coord_pairs (
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    account_a        INTEGER NOT NULL,
    account_b        INTEGER NOT NULL,
    score            REAL NOT NULL,
    indicators       TEXT NOT NULL,
    PRIMARY KEY (investigation_id, account_a, account_b)
);
CREATE TABLE IF NOT EXISTS coord_clusters (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    members          TEXT NOT NULL,
    score            REAL NOT NULL,
    level            TEXT NOT NULL,
    indicator_summary TEXT NOT NULL,
    explanation      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS propagation_edges (
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    narrative_id     INTEGER,
    from_item_id     INTEGER NOT NULL,
    to_item_id       INTEGER NOT NULL,
    relation         TEXT NOT NULL,         -- forward | link | reply | near_duplicate
    evidence_level   TEXT NOT NULL,         -- confirmed | inferred
    basis            TEXT NOT NULL,
    lag_seconds      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS spikes (
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    narrative_id     INTEGER,
    bucket_start     TEXT NOT NULL,
    count            INTEGER NOT NULL,
    baseline         REAL NOT NULL,
    score            REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ts               TEXT NOT NULL,
    investigation_id INTEGER,
    provider         TEXT NOT NULL,
    model            TEXT NOT NULL,
    task             TEXT NOT NULL,
    prompt_hash      TEXT NOT NULL,
    latency_ms       INTEGER,
    cached           INTEGER NOT NULL DEFAULT 0,
    ok               INTEGER NOT NULL,
    error            TEXT
);
CREATE TABLE IF NOT EXISTS llm_cache (
    key              TEXT PRIMARY KEY,
    response         TEXT NOT NULL,
    created_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_cache (
    key              TEXT PRIMARY KEY,
    response         TEXT NOT NULL,
    fetched_at       TEXT NOT NULL
);
"""

_init_lock = threading.Lock()
_initialised: set[str] = set()


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    key = str(path.resolve())
    if key not in _initialised:
        with _init_lock:
            if key not in _initialised:
                conn.executescript(SCHEMA)
                _migrate(conn)
                _initialised.add(key)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive migrations for databases created by earlier versions."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(items)")}
    if "quality_flag" not in cols:
        # NULL = normal; otherwise why the item is excluded from narratives/claims (spam, hashtag hijacking...)
        conn.execute("ALTER TABLE items ADD COLUMN quality_flag TEXT")
    ccols = {r[1] for r in conn.execute("PRAGMA table_info(claims)")}
    if ccols and "narrative_stance" not in ccols:
        # how the narrative's posts treat the claim: asserts / questions / reports (NULL = not judged)
        conn.execute("ALTER TABLE claims ADD COLUMN narrative_stance TEXT")
    conn.commit()


@contextmanager
def session(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


JSON_COLUMNS = {
    "topic", "platforms", "options", "stats", "analysis_meta", "metadata", "fwd_from", "media", "links",
    "raw", "key_claims", "top_terms", "trend", "representative_ids", "item_ids", "framing_flags",
    "evidence", "indicators", "members", "indicator_summary",
}


def row_to_dict(row: sqlite3.Row | None, drop: Iterable[str] = ()) -> dict[str, Any] | None:
    if row is None:
        return None
    out: dict[str, Any] = {}
    keys = row.keys()
    for k in keys:
        if k in drop:
            continue
        v = row[k]
        if k in JSON_COLUMNS and isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        # narrative titles are shown as clean sentences ("Reports that X" -> "X"), also for runs stored before the
        # title rules: narrative rows (title + size) and joined narrative_title columns; item titles are untouched
        if isinstance(v, str) and (k == "narrative_title" or (k == "title" and "size" in keys)) \
                and not v.startswith("“"):
            from .analysis.narratives import clean_title
            v = clean_title(v)
        out[k] = v
    return out


def rows(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = (), drop: Iterable[str] = ()) -> list[dict]:
    return [row_to_dict(r, drop) for r in conn.execute(sql, tuple(params)).fetchall()]


def one(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = (), drop: Iterable[str] = ()) -> dict | None:
    return row_to_dict(conn.execute(sql, tuple(params)).fetchone(), drop)


def dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def log(conn: sqlite3.Connection, investigation_id: int, message: str, level: str = "info", platform: str | None = None) -> None:
    conn.execute(
        "INSERT INTO collection_log(investigation_id, ts, platform, level, message) VALUES (?,?,?,?,?)",
        (investigation_id, utcnow(), platform, level, message),
    )
    conn.commit()


_last_step: dict[int, tuple[str, str, float, str | None]] = {}   # inv -> (family, last logged, time, skipped text)


def _log_step(conn: sqlite3.Connection, investigation_id: int, stage: str) -> None:
    """Copy progress messages into the run log so the user can follow what is happening. A new kind of step is
    always logged; repeats of the same kind ("claim 3/60", "claim 4/60" ...) at most every 4 seconds. When the
    kind changes, the last skipped message of the previous kind is written first, so final counts are never lost
    (e.g. "662 videos found", not an intermediate "290 videos found")."""
    import time as _t
    family = re.sub(r"\d+", "#", stage)
    prev = _last_step.get(investigation_id)
    now = _t.monotonic()

    def write(text: str) -> None:
        conn.execute("INSERT INTO collection_log(investigation_id, ts, platform, level, message) VALUES (?,?,?,?,?)",
                     (investigation_id, utcnow(), None, "step", text))

    if prev and prev[1] == stage:
        return
    if prev and prev[0] == family and now - prev[2] < 4:
        _last_step[investigation_id] = (prev[0], prev[1], prev[2], stage)       # remember, maybe flush later
        return
    if prev and prev[3] and prev[0] != family:
        write(prev[3])
    _last_step[investigation_id] = (family, stage, now, None)
    write(stage)


def set_progress(conn: sqlite3.Connection, investigation_id: int, *, status: str | None = None,
                 stage: str | None = None, progress: float | None = None, error: str | None = None) -> None:
    if stage and stage not in ("failed",):
        _log_step(conn, investigation_id, stage)
    sets, params = ["updated_at=?"], [utcnow()]
    for col, val in (("status", status), ("stage", stage), ("progress", progress), ("error", error)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(val)
    params.append(investigation_id)
    conn.execute(f"UPDATE investigations SET {', '.join(sets)} WHERE id=?", params)
    conn.commit()
