"""Idempotent upserts for accounts and items (shared by live collectors and demo mode).

Duplicates are handled by the UNIQUE(investigation, platform, external_id) constraint:
a re-collected record updates mutable metrics (views, likes...) but never its original text.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from . import textutil
from .db import dumps, utcnow

ACCOUNT_FIELDS = ["kind", "handle", "display_name", "url", "description", "created_at", "created_at_source",
                  "followers", "avatar_url", "avatar_hash", "is_reference", "metadata", "is_synthetic"]


def upsert_account(conn: sqlite3.Connection, investigation_id: int, platform: str, external_id: str,
                   **fields: Any) -> int:
    fields.setdefault("kind", "unknown")
    if "metadata" in fields and not isinstance(fields["metadata"], str):
        fields["metadata"] = dumps(fields["metadata"])
    cols = [c for c in ACCOUNT_FIELDS if c in fields]
    row = conn.execute(
        "SELECT id FROM accounts WHERE investigation_id=? AND platform=? AND external_id=?",
        (investigation_id, platform, str(external_id)),
    ).fetchone()
    if row:
        # Fill in / refresh only fields we actually received (never blank out known values).
        upd = [c for c in cols if fields[c] is not None]
        if upd:
            conn.execute(
                f"UPDATE accounts SET {', '.join(f'{c}=?' for c in upd)} WHERE id=?",
                [fields[c] for c in upd] + [row["id"]],
            )
        return row["id"]
    cur = conn.execute(
        f"INSERT INTO accounts(investigation_id, platform, external_id{''.join(', ' + c for c in cols)}) "
        f"VALUES (?,?,?{',?' * len(cols)})",
        [investigation_id, platform, str(external_id)] + [fields[c] for c in cols],
    )
    return cur.lastrowid


METRIC_FIELDS = ["views", "likes", "comment_count", "forwards", "reply_count"]


def upsert_item(conn: sqlite3.Connection, investigation_id: int, platform: str, item_type: str,
                external_id: str, *, text: str, published_at: str, account_id: int | None = None,
                container_id: int | None = None, parent_item_id: int | None = None, title: str | None = None,
                url: str | None = None, fwd_from: dict | None = None, fwd_account_id: int | None = None,
                media: dict | list | None = None, raw: Any = None, is_synthetic: bool = False,
                **metrics: Any) -> tuple[int, bool]:
    """Insert an item or refresh its metrics. Returns (item_id, inserted)."""
    row = conn.execute(
        "SELECT id FROM items WHERE investigation_id=? AND platform=? AND external_id=?",
        (investigation_id, platform, str(external_id)),
    ).fetchone()
    if row:
        upd = [m for m in METRIC_FIELDS if metrics.get(m) is not None]
        if upd:
            conn.execute(f"UPDATE items SET {', '.join(f'{m}=?' for m in upd)} WHERE id=?",
                         [metrics[m] for m in upd] + [row["id"]])
        return row["id"], False
    full = f"{title or ''}\n{text or ''}".strip()
    cur = conn.execute(
        """INSERT INTO items(investigation_id, platform, item_type, external_id, account_id, container_id,
               parent_item_id, title, text, lang, published_at, url, views, likes, comment_count, forwards,
               reply_count, fwd_from, fwd_account_id, media, links, raw, content_hash, simhash, is_synthetic,
               collected_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            investigation_id, platform, item_type, str(external_id), account_id, container_id, parent_item_id,
            title, text or "", textutil.detect_lang(full), published_at, url,
            metrics.get("views"), metrics.get("likes"), metrics.get("comment_count"), metrics.get("forwards"),
            metrics.get("reply_count"), dumps(fwd_from) if fwd_from else None, fwd_account_id,
            dumps(media) if media else None, dumps(textutil.extract_links(full)),
            dumps(raw) if raw is not None else None, textutil.content_hash(full), textutil.simhash(full),
            1 if is_synthetic else 0, utcnow(),
        ),
    )
    return cur.lastrowid, True


def clear_analysis(conn: sqlite3.Connection, investigation_id: int) -> None:
    for t in ("propagation_edges", "spikes", "coord_pairs", "coord_clusters", "claims"):
        conn.execute(f"DELETE FROM {t} WHERE investigation_id=?", (investigation_id,))
    conn.execute("DELETE FROM narratives WHERE investigation_id=?", (investigation_id,))
