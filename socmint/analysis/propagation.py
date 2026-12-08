"""Narrative origin and propagation.

- Earliest OBSERVED item per narrative and per platform. This is the earliest item in the collected data,
  not necessarily the original creator (content may predate collection or come from uncollected sources).
- CONFIRMED edges: explicit platform evidence - a Telegram forward header pointing to a collected post, or a
  post that links to another collected post/video (e.g. a Telegram message linking a YouTube video).
- INFERRED edges: a later near-identical/semantically similar item from a different account in the same
  narrative (we cannot see who copied from whom), and the first appearance on a new platform.
- Spikes: hourly volume buckets with robust z-score (median/MAD) >= 3.5 and >= 3 items.
"""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from datetime import timedelta

import numpy as np

from .. import textutil
from ..db import dumps
from .corpus import Corpus, parse_ts


def _link_targets(it: dict, url_index: dict, ytid_index: dict, tg_index: dict) -> list[dict]:
    out = []
    for link in it.get("links") or []:
        t = url_index.get(link.rstrip("/"))
        if t:
            out.append(t)
            continue
        for vid in textutil.youtube_ids_in(link):
            if vid in ytid_index:
                out.append(ytid_index[vid])
        for name, msg in textutil.telegram_refs_in(link):
            if msg and (name, msg) in tg_index:
                out.append(tg_index[(name, msg)])
    return [t for t in out if t["id"] != it["id"]]


def spikes(timestamps: list, bucket: timedelta = timedelta(hours=1)) -> list[dict]:
    if len(timestamps) < 6:
        return []
    t0 = min(timestamps).replace(minute=0, second=0, microsecond=0)
    idx = Counter(int((t - t0) / bucket) for t in timestamps)
    n = max(idx) + 1
    counts = np.array([idx.get(i, 0) for i in range(n)], dtype=float)
    med = float(np.median(counts))
    mad = float(np.median(np.abs(counts - med))) or 0.5
    out = []
    for i, c in enumerate(counts):
        z = 0.6745 * (c - med) / mad
        if c >= 3 and z >= 3.5:
            out.append({"bucket_start": (t0 + i * bucket), "count": int(c), "baseline": med, "score": round(z, 2)})
    return out


def run(conn: sqlite3.Connection, corpus: Corpus) -> dict:
    inv_id = corpus.inv["id"]
    members: dict[int, list[dict]] = defaultdict(list)
    narr_of = {}
    for item_id, nid in conn.execute("SELECT ni.item_id, ni.narrative_id FROM narrative_items ni JOIN narratives n "
                                     "ON n.id=ni.narrative_id WHERE n.investigation_id=?", (inv_id,)):
        members[nid].append(corpus.by_id[item_id])
        narr_of[item_id] = nid
    url_index = {it["url"].rstrip("/"): it for it in corpus.items if it.get("url")}
    ytid_index = {it["external_id"]: it for it in corpus.items if it["item_type"] == "yt_video"}
    tg_index = {}
    for it in corpus.items:
        if it["platform"] == "telegram" and it.get("url"):
            refs = textutil.telegram_refs_in(it["url"])
            if refs:
                tg_index[refs[0]] = it

    edges = []
    # confirmed: forwards + links (recorded even across narratives; narrative_id = target's narrative)
    for it in corpus.items:
        src = corpus.forward_source(it)
        if src:
            edges.append((narr_of.get(it["id"]) or narr_of.get(src["id"]), src, it, "forward", "confirmed",
                          "Telegram forward header references this post"))
        for tgt in _link_targets(it, url_index, ytid_index, tg_index):
            if tgt["ts"] <= it["ts"]:
                cross = tgt["platform"] != it["platform"]
                kind = {"tg_message": "Telegram post", "yt_video": "YouTube video", "yt_comment": "YouTube comment",
                        "yt_reply": "YouTube reply"}.get(tgt["item_type"], tgt["item_type"])
                edges.append((narr_of.get(it["id"]) or narr_of.get(tgt["id"]), tgt, it, "link", "confirmed",
                              f"Contains a link to this {kind}{' (cross-platform)' if cross else ''}"))
    confirmed_targets = {e[2]["id"] for e in edges}

    # inferred: for each item without a confirmed source, the earliest earlier near-duplicate from another account
    for nid, its in members.items():
        its.sort(key=lambda x: x["ts"])
        textual = [i for i in its if i["id"] in corpus.texts]
        for k, it in enumerate(textual):
            if it["id"] in confirmed_targets:
                continue
            best = None
            for prev in textual[:k]:
                if prev["account_id"] == it["account_id"] or prev["ts"] >= it["ts"]:
                    continue
                s = corpus.sim(prev["id"], it["id"])
                near = textutil.hamming_hex(prev.get("simhash"), it.get("simhash")) <= 10 or s >= 0.9
                if near:
                    best = (prev, s)
                    break  # earliest qualifying
            if best:
                edges.append((nid, best[0], it, "near_duplicate", "inferred",
                              f"Near-identical text published later by a different account (similarity {best[1]:.2f}); "
                              "direction of copying is assumed from timestamps"))
        # first appearance on each additional platform
        first_by_plat = {}
        for it in its:
            first_by_plat.setdefault(it["platform"], it)
        if len(first_by_plat) > 1:
            ordered = sorted(first_by_plat.values(), key=lambda x: x["ts"])
            for later in ordered[1:]:
                if later["id"] in confirmed_targets:
                    continue
                edges.append((nid, ordered[0], later, "cross_platform", "inferred",
                              f"First observed {later['platform']} item in this narrative, after the earliest "
                              f"{ordered[0]['platform']} item; same narrative cluster, no explicit link"))

    for nid, src, dst, rel, level, basis in edges:
        conn.execute("INSERT INTO propagation_edges(investigation_id, narrative_id, from_item_id, to_item_id, relation, "
                     "evidence_level, basis, lag_seconds) VALUES (?,?,?,?,?,?,?,?)",
                     (inv_id, nid, src["id"], dst["id"], rel, level, basis, int((dst["ts"] - src["ts"]).total_seconds())))

    n_spikes = 0
    for nid, its in list(members.items()) + [(None, corpus.items)]:
        for sp in spikes([i["ts"] for i in its]):
            conn.execute("INSERT INTO spikes(investigation_id, narrative_id, bucket_start, count, baseline, score) "
                         "VALUES (?,?,?,?,?,?)", (inv_id, nid, sp["bucket_start"].isoformat().replace("+00:00", "Z"),
                                                  sp["count"], sp["baseline"], sp["score"]))
            n_spikes += 1
    conn.commit()
    c = Counter((e[3], e[4]) for e in edges)
    return {"edges": len(edges), "by_type": {f"{k[0]}/{k[1]}": v for k, v in c.items()}, "spikes": n_spikes}


EDGE_HOURS = 6     # earliest item within this many hours of the window start -> probably began earlier


def origin_summary(conn: sqlite3.Connection, inv_id: int, narrative_id: int) -> dict:
    """Earliest observed items overall and per platform, with their accounts."""
    from ..collectors import inv_window, iso_z
    from ..db import one, rows
    inv = one(conn, "SELECT start_date, end_date, options FROM investigations WHERE id=?", (inv_id,))
    s, e = inv_window(inv) if inv else (None, None)
    # Only items inside the investigation window count (e.g. a comment timestamped before its video's
    # scheduled publish time, or before the window, must not become the "earliest observed" item).
    its = rows(conn, """SELECT i.id, i.platform, i.item_type, i.published_at, i.url, i.title, substr(i.text,1,300) AS text,
                               i.views, i.likes, i.forwards, i.comment_count, i.reply_count, i.account_id, a.display_name, a.handle, a.url AS account_url, a.created_at, i.is_synthetic
                        FROM narrative_items ni JOIN items i ON i.id=ni.item_id LEFT JOIN accounts a ON a.id=i.account_id
                        WHERE ni.narrative_id=? AND i.investigation_id=? AND i.published_at >= ? AND i.published_at < ?
                        ORDER BY i.published_at, i.id""",
               (narrative_id, inv_id, iso_z(s) if s else "", iso_z(e) if e else "9999"))
    first_by_platform = {}
    for it in its:
        first_by_platform.setdefault(it["platform"], it)
    # A narrative whose earliest item sits right at the start of the window was most likely already running before it:
    # the window, not the data, decided where its "origin" is. Say so instead of presenting that item as the start.
    before_window = bool(its and s and (parse_ts(its[0]["published_at"]) - s) <= timedelta(hours=EDGE_HOURS))
    return {"earliest_observed": its[:3], "first_by_platform": first_by_platform, "total": len(its),
            "started_before_window": before_window,
            "caveat": "Earliest item in the COLLECTED data. The true originator may be outside the collection "
                      "(earlier posts, other platforms, private groups or deleted content)."}
