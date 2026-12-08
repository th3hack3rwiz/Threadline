"""In-memory view of one investigation's collected records, shared by the analysis modules."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from .. import textutil
from ..db import rows
from ..llm import LLMGateway
from .vectors import sim_matrix, text_vectors

MIN_TEXT = 25  # characters of normalised text needed to analyse an item on its own


def parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass
class Corpus:
    inv: dict
    items: list[dict]
    accounts: dict[int, dict]
    by_id: dict[int, dict] = field(default_factory=dict)
    by_ext: dict[str, dict] = field(default_factory=dict)
    texts: dict[int, str] = field(default_factory=dict)          # item_id -> analysable text
    uniq_texts: list[str] = field(default_factory=list)
    uniq_of: dict[int, int] = field(default_factory=dict)         # item_id -> index into uniq_texts
    members_of_uniq: list[list[int]] = field(default_factory=list)
    X: object = None
    S: np.ndarray | None = None
    vector_method: str = ""
    reference_accounts: set[int] = field(default_factory=set)
    all_texts: dict[int, str] = field(default_factory=dict)       # incl. items later excluded as spam
    dropped: set[int] = field(default_factory=set)               # posts of removed (off-topic) narratives

    @classmethod
    def load(cls, conn: sqlite3.Connection, inv: dict, llm: LLMGateway | None) -> "Corpus":
        items = rows(conn, """SELECT id, platform, item_type, external_id, account_id, container_id, parent_item_id,
                                     title, text, lang, published_at, url, views, likes, comment_count, forwards,
                                     reply_count, fwd_from, fwd_account_id, links, content_hash, simhash, is_synthetic
                              FROM items WHERE investigation_id=? ORDER BY published_at, id""", (inv["id"],))
        accounts = {a["id"]: a for a in rows(conn, "SELECT * FROM accounts WHERE investigation_id=?", (inv["id"],))}
        c = cls(inv=inv, items=items, accounts=accounts)
        c.by_id = {i["id"]: i for i in items}
        c.by_ext = {i["external_id"]: i for i in items}
        c.reference_accounts = {a for a, v in accounts.items() if v.get("is_reference")}
        for it in items:
            it["ts"] = parse_ts(it["published_at"])
            t = "\n".join(x for x in (it.get("title"), it.get("text")) if x).strip()
            if len(textutil.normalize(t)) >= MIN_TEXT:
                c.texts[it["id"]] = t
        c.all_texts = dict(c.texts)
        # collapse exact duplicates before vectorising
        key_to_u: dict[str, int] = {}
        for iid, t in c.texts.items():
            key = textutil.content_hash(t) or f"id:{iid}"
            if key not in key_to_u:
                key_to_u[key] = len(c.uniq_texts)
                c.uniq_texts.append(t)
                c.members_of_uniq.append([])
            c.uniq_of[iid] = key_to_u[key]
            c.members_of_uniq[key_to_u[key]].append(iid)
        if c.uniq_texts:
            c.X, c.vector_method = text_vectors(c.uniq_texts, llm, cache_key=f"inv{inv['id']}")
            c.S = sim_matrix(c.X)
        return c

    def exclude(self, item_ids: set[int]) -> None:
        """Remove items from text analysis (narratives, claims). They stay in self.items and self.all_texts, so
        coordination analysis still sees them."""
        if not item_ids:
            return
        for i in item_ids:
            self.texts.pop(i, None)
        live = [u for u, mem in enumerate(self.members_of_uniq) if any(i not in item_ids for i in mem)]
        remap = {old: new for new, old in enumerate(live)}
        self.uniq_texts = [self.uniq_texts[u] for u in live]
        self.members_of_uniq = [[i for i in self.members_of_uniq[u] if i not in item_ids] for u in live]
        self.uniq_of = {i: remap[u] for i, u in self.uniq_of.items() if u in remap and i not in item_ids}
        if self.X is not None:
            self.X = self.X[live]
            self.S = self.S[np.ix_(live, live)] if self.S is not None else None

    def drop_texts(self, item_ids: set[int]) -> None:
        """Take items out of claim analysis without rebuilding the vectors (exclude() copies the similarity matrix,
        ~500 MB for 11,000 texts). Used for posts of narratives removed as off-topic after the narratives exist."""
        self.dropped |= set(item_ids)
        for i in item_ids:
            self.texts.pop(i, None)

    def sim(self, a: int, b: int) -> float:
        ua, ub = self.uniq_of.get(a), self.uniq_of.get(b)
        if ua is None or ub is None or self.S is None:
            return 0.0
        return float(self.S[ua, ub])

    def forward_source(self, it: dict) -> dict | None:
        """The forwarded item, if it was collected too (confirmed relation)."""
        f = it.get("fwd_from")
        if not f:
            return None
        if f.get("source_external_id") and f["source_external_id"] in self.by_ext:
            return self.by_ext[f["source_external_id"]]
        if f.get("from_id") and f.get("channel_post"):
            return self.by_ext.get(f"{f['from_id']}/{f['channel_post']}")
        return None

    def engagement(self, it: dict) -> int:
        return sum(int(it.get(k) or 0) for k in ("views", "likes", "forwards", "comment_count", "reply_count"))
