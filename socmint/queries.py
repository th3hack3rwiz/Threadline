"""Read-side queries shared by the API, exports and reports."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict

from .analysis.propagation import origin_summary
from .db import one, rows
from .analysis.assessment import narrative_assessment

ITEM_COLS = """i.id, i.platform, i.item_type, i.external_id, i.title, i.text, i.lang, i.published_at, i.url, i.views,
               i.likes, i.comment_count, i.forwards, i.reply_count, i.fwd_from, i.media, i.links, i.parent_item_id,
               i.is_synthetic, i.quality_flag, i.account_id, i.container_id, a.display_name AS account_name, a.handle AS account_handle,
               a.url AS account_url, a.kind AS account_kind, a.is_reference AS account_is_reference,
               a.avatar_url AS account_avatar, c.display_name AS container_name"""
ITEM_FROM = """FROM items i LEFT JOIN accounts a ON a.id=i.account_id LEFT JOIN accounts c ON c.id=i.container_id"""


def investigation(conn, inv_id: int) -> dict | None:
    return one(conn, "SELECT * FROM investigations WHERE id=?", (inv_id,))


def list_investigations(conn) -> list[dict]:
    out = rows(conn, """SELECT v.id, v.name, v.topic, v.start_date, v.end_date, v.platforms, v.mode, v.status, v.stage,
                               v.progress, v.error, v.created_at, v.updated_at, json_extract(v.stats, '$.run') AS run, json_extract(v.analysis_meta, '$.timings_s') AS timings,
                               (SELECT count(*) FROM items WHERE investigation_id=v.id) AS items,
                               (SELECT count(*) FROM narratives WHERE investigation_id=v.id) AS narratives,
                               (SELECT count(*) FROM claims WHERE investigation_id=v.id) AS claims,
                               (SELECT count(*) FROM coord_clusters WHERE investigation_id=v.id) AS clusters
                        FROM investigations v ORDER BY v.id DESC""")
    for r in out:
        r["run"] = json.loads(r["run"]) if isinstance(r.get("run"), str) else r.get("run")
        t = json.loads(r.pop("timings")) if isinstance(r.get("timings"), str) else None
        if not r["run"] and t:      # runs before timing was recorded: the analysis steps' own timings
            r["run"] = {"elapsed_s": round(sum(t.values())), "kind": "analysis only (earlier run)", "approx": True}
    return out


def _fts_query(q: str) -> str:
    toks = re.findall(r"[\w؀-ۿ]+", q)
    return " ".join(f'"{t}"' for t in toks)


def search_items(conn, inv_id: int, *, q: str | None = None, platform: str | None = None,
                 item_type: str | None = None, account_id: int | None = None, narrative_id: str | None = None,
                 start: str | None = None, end: str | None = None, sort: str = "time_desc",
                 page: int = 1, page_size: int = 50, ids: list[int] | None = None,
                 account_ids: list[int] | None = None, quality: str | None = None) -> dict:
    where, params = ["i.investigation_id=?"], [inv_id]
    if quality == "spam":
        where.append("i.quality_flag IS NOT NULL")
    elif quality == "clean":
        where.append("i.quality_flag IS NULL")
    if account_ids:
        where.append(f"i.account_id IN ({','.join('?' * len(account_ids))})"); params += account_ids
    if q and _fts_query(q):
        where.append("i.id IN (SELECT rowid FROM items_fts WHERE items_fts MATCH ?)")
        params.append(_fts_query(q))
    if platform:
        where.append("i.platform=?"); params.append(platform)
    if item_type:
        where.append("i.item_type=?"); params.append(item_type)
    if account_id:
        where.append("(i.account_id=? OR i.container_id=?)"); params += [account_id, account_id]
    if narrative_id == "none":
        where.append("i.id NOT IN (SELECT ni.item_id FROM narrative_items ni JOIN narratives n ON n.id=ni.narrative_id "
                     "WHERE n.investigation_id=?)"); params.append(inv_id)
    elif narrative_id:
        where.append("i.id IN (SELECT item_id FROM narrative_items WHERE narrative_id=?)"); params.append(int(narrative_id))
    if start:
        where.append("i.published_at >= ?"); params.append(start)
    if end:
        where.append("i.published_at < ?"); params.append(end + "T23:59:59Z" if len(end) == 10 else end)
    if ids is not None:
        where.append(f"i.id IN ({','.join('?' * len(ids))})" if ids else "0"); params += ids
    order = {"time_desc": "i.published_at DESC", "time_asc": "i.published_at ASC",
             "engagement": "(coalesce(i.views,0)+coalesce(i.likes,0)*10+coalesce(i.forwards,0)*20) DESC"}.get(sort, "i.published_at DESC")
    w = " AND ".join(where)
    total = conn.execute(f"SELECT count(*) {ITEM_FROM} WHERE {w}", params).fetchone()[0]
    page_size = max(1, min(2000, page_size))
    its = rows(conn, f"SELECT {ITEM_COLS} {ITEM_FROM} WHERE {w} ORDER BY {order}, i.id LIMIT ? OFFSET ?",
               params + [page_size, (max(1, page) - 1) * page_size])
    _attach_narratives(conn, its)
    return {"total": total, "page": page, "page_size": page_size, "items": its}


def _attach_narratives(conn, its: list[dict]) -> None:
    if not its:
        return
    ids = [i["id"] for i in its]
    m = {r["item_id"]: (r["narrative_id"], r["title"]) for r in rows(
        conn, f"SELECT ni.item_id, ni.narrative_id, n.title FROM narrative_items ni JOIN narratives n ON n.id=ni.narrative_id "
              f"WHERE ni.item_id IN ({','.join('?' * len(ids))})", ids)}
    for i in its:
        nid, title = m.get(i["id"], (None, None))
        i["narrative_id"], i["narrative_title"] = nid, title


def item_detail(conn, inv_id: int, item_id: int) -> dict | None:
    it = one(conn, f"SELECT {ITEM_COLS}, i.raw, i.collected_at, i.content_hash, i.simhash {ITEM_FROM} "
                   "WHERE i.investigation_id=? AND i.id=?", (inv_id, item_id))
    if not it:
        return None
    _attach_narratives(conn, [it])
    it["account"] = one(conn, "SELECT * FROM accounts WHERE id=?", (it["account_id"],)) if it["account_id"] else None
    it["parent"] = one(conn, f"SELECT {ITEM_COLS} {ITEM_FROM} WHERE i.id=?", (it["parent_item_id"],)) \
        if it["parent_item_id"] else None
    it["children"] = rows(conn, f"SELECT {ITEM_COLS} {ITEM_FROM} WHERE i.parent_item_id=? ORDER BY i.published_at LIMIT 50",
                          (item_id,))
    it["claims"] = rows(conn, "SELECT c.id, c.text, c.verdict, c.confidence_label FROM claims c, json_each(c.item_ids) j "
                              "WHERE c.investigation_id=? AND j.value=?", (inv_id, item_id))
    it["propagation"] = rows(conn, """SELECT e.*, fi.published_at AS from_time, fi.platform AS from_platform,
                                             ti.published_at AS to_time, ti.platform AS to_platform
                                      FROM propagation_edges e JOIN items fi ON fi.id=e.from_item_id
                                      JOIN items ti ON ti.id=e.to_item_id
                                      WHERE e.investigation_id=? AND (e.from_item_id=? OR e.to_item_id=?) LIMIT 100""",
                             (inv_id, item_id, item_id))
    it["near_duplicates"] = rows(conn, f"SELECT {ITEM_COLS} {ITEM_FROM} WHERE i.investigation_id=? AND i.id!=? AND "
                                       "i.content_hash=? ORDER BY i.published_at LIMIT 25",
                                 (inv_id, item_id, it["content_hash"] or "-"))
    return it


def overview(conn, inv_id: int) -> dict:
    inv = investigation(conn, inv_id)
    by = rows(conn, "SELECT platform, item_type, count(*) AS n, min(published_at) AS first, max(published_at) AS last, "
                    "sum(coalesce(views,0)) AS views, sum(coalesce(likes,0)) AS likes, sum(coalesce(forwards,0)) AS forwards "
                    "FROM items WHERE investigation_id=? GROUP BY platform, item_type", (inv_id,))
    daily = rows(conn, "SELECT substr(published_at,1,10) AS day, platform, count(*) AS n FROM items WHERE investigation_id=? "
                       "GROUP BY day, platform ORDER BY day", (inv_id,))
    accounts = rows(conn, "SELECT platform, kind, count(*) AS n FROM accounts WHERE investigation_id=? GROUP BY platform, kind",
                    (inv_id,))
    narratives = rows(conn, "SELECT id, title, category, size, platforms, engagement, trend, first_seen, last_seen, method "
                            "FROM narratives WHERE investigation_id=? ORDER BY size DESC", (inv_id,))
    checked_of = fact_check_selection(conn, inv_id)
    verdicts = dict(Counter(r["verdict"] for r in rows(conn, "SELECT verdict FROM claims WHERE investigation_id=?", (inv_id,))))
    by_narr: dict[int, list[dict]] = defaultdict(list)
    for c in rows(conn, "SELECT * FROM claims WHERE investigation_id=?", (inv_id,)):
        by_narr[c["narrative_id"]].append(c)
    for n in narratives:
        a = narrative_assessment(by_narr.get(n["id"], []), checked_of(n["id"]), n.get("title") or "")
        n["assessment"] = {k: a[k] for k in ("bucket", "label", "tone", "counts", "summary")}
    clusters = rows(conn, "SELECT id, members, score, level FROM coord_clusters WHERE investigation_id=? ORDER BY score DESC",
                    (inv_id,))
    spikes = rows(conn, "SELECT narrative_id, bucket_start, count, score FROM spikes WHERE investigation_id=? "
                        "ORDER BY score DESC LIMIT 10", (inv_id,))
    top_accounts = rows(conn, """SELECT a.id, a.display_name, a.platform, a.kind, a.is_reference, count(*) AS n
                                 FROM items i JOIN accounts a ON a.id=i.account_id WHERE i.investigation_id=?
                                 GROUP BY a.id ORDER BY n DESC LIMIT 10""", (inv_id,))
    log = run_log(conn, inv_id)
    synthetic = conn.execute("SELECT count(*) FROM items WHERE investigation_id=? AND is_synthetic=1", (inv_id,)).fetchone()[0]
    spam = {r["quality_flag"]: r["n"] for r in rows(conn, "SELECT quality_flag, count(*) AS n FROM items WHERE investigation_id=? "
                                                         "AND quality_flag IS NOT NULL GROUP BY quality_flag", (inv_id,))}
    spam_accounts = conn.execute("SELECT count(DISTINCT account_id) FROM items WHERE investigation_id=? AND quality_flag "
                                 "IS NOT NULL", (inv_id,)).fetchone()[0]
    total = sum(b["n"] for b in by)
    return {"investigation": inv, "items_by_type": by, "total_items": total, "synthetic_items": synthetic,
            "daily": daily, "accounts": accounts, "narratives": narratives, "verdicts": verdicts,
            "clusters": [{**c, "size": len(c["members"])} for c in clusters], "spikes": spikes,
            "top_accounts": top_accounts, "log": log,
            "spam": {"by_reason": spam, "total": sum(spam.values()), "accounts": spam_accounts}}


def fact_check_selection(conn, inv_id: int):
    """id -> True/False (was the narrative in the run's fact-check selection), or None for runs before 2026-12-07."""
    raw = conn.execute("SELECT json_extract(analysis_meta, '$.claims.selection.narrative_ids') FROM investigations "
                       "WHERE id=?", (inv_id,)).fetchone()
    ids = set(json.loads(raw[0])) if raw and raw[0] else None
    off = conn.execute("SELECT json_extract(analysis_meta, '$.claims.selection.off_topic') FROM investigations "
                       "WHERE id=?", (inv_id,)).fetchone()
    off = json.loads(off[0]) if off and off[0] else {}
    side = conn.execute("SELECT json_extract(analysis_meta, '$.claims.selection.side_discussion') FROM investigations "
                        "WHERE id=?", (inv_id,)).fetchone()
    side = json.loads(side[0]) if side and side[0] else {}
    # "off_topic:<reason>" (older runs: spam kept in the results) / "side:<reason>" (not about the topic: kept,
    # not fact-checked)
    return lambda nid: (f"off_topic:{off[str(nid)]}" if str(nid) in off
                        else f"side:{side[str(nid)]}" if str(nid) in side
                        else (nid in ids) if ids is not None else None)


def narratives_list(conn, inv_id: int) -> list[dict]:
    ns = rows(conn, "SELECT * FROM narratives WHERE investigation_id=? ORDER BY size DESC", (inv_id,))
    counts = {r["narrative_id"]: r for r in rows(
        conn, """SELECT n.id AS narrative_id, count(DISTINCT i.account_id) AS accounts
                 FROM narratives n JOIN narrative_items ni ON ni.narrative_id=n.id JOIN items i ON i.id=ni.item_id
                 WHERE n.investigation_id=? GROUP BY n.id""", (inv_id,))}
    by_narr: dict[int, list[dict]] = defaultdict(list)
    for c in rows(conn, "SELECT * FROM claims WHERE investigation_id=?", (inv_id,)):
        by_narr[c["narrative_id"]].append(c)
    checked_of = fact_check_selection(conn, inv_id)
    for n in ns:
        n["accounts"] = counts.get(n["id"], {}).get("accounts", 0)
        n["claims"] = len(by_narr.get(n["id"], []))
        a = narrative_assessment(by_narr.get(n["id"], []), checked_of(n["id"]), n.get("title") or "")
        n["assessment"] = {k: a[k] for k in ("bucket", "label", "tone", "counts", "summary")}
    return ns


def narrative_detail(conn, inv_id: int, nid: int) -> dict | None:
    n = one(conn, "SELECT * FROM narratives WHERE investigation_id=? AND id=?", (inv_id, nid))
    if not n:
        return None
    its = rows(conn, f"SELECT {ITEM_COLS}, ni.similarity FROM narrative_items ni JOIN items i ON i.id=ni.item_id "
                     "LEFT JOIN accounts a ON a.id=i.account_id LEFT JOIN accounts c ON c.id=i.container_id "
                     "WHERE ni.narrative_id=? ORDER BY i.published_at", (nid,))
    hourly = Counter((i["published_at"][:13] + ":00:00Z", i["platform"]) for i in its)
    timeline = defaultdict(dict)
    for (h, p), v in sorted(hourly.items()):
        timeline[h][p] = v
    accounts = Counter((i["account_id"], i["account_name"], i["account_is_reference"]) for i in its if i["account_id"])
    rep = set(n["representative_ids"])
    n["representatives"] = [i for i in its if i["id"] in rep]
    n["items"] = its[:400]
    n["timeline_hourly"] = [{"t": h, **v} for h, v in timeline.items()]
    n["top_accounts"] = [{"id": a, "name": nm, "is_reference": ref, "items": c} for (a, nm, ref), c in accounts.most_common(15)]
    n["account_count"] = len(accounts)
    full = rows(conn, "SELECT * FROM claims WHERE narrative_id=?", (nid,))
    n["claims"] = [{k: c[k] for k in ("id", "text", "verdict", "confidence", "confidence_label")} for c in full]
    n["assessment"] = narrative_assessment(full, fact_check_selection(conn, inv_id)(nid), n.get("title") or "")
    n["origin"] = origin_summary(conn, inv_id, nid)
    n["spikes"] = rows(conn, "SELECT bucket_start, count, baseline, score FROM spikes WHERE narrative_id=? ORDER BY bucket_start",
                       (nid,))
    return n


def claims_list(conn, inv_id: int, verdict: str | None = None) -> list[dict]:
    sql = ("SELECT c.*, n.title AS narrative_title FROM claims c LEFT JOIN narratives n ON n.id=c.narrative_id "
           "WHERE c.investigation_id=?")
    params: list = [inv_id]
    if verdict:
        sql += " AND c.verdict=?"; params.append(verdict)
    out = rows(conn, sql + " ORDER BY CASE c.verdict WHEN 'Contradicted' THEN 0 WHEN 'Potentially Misleading' THEN 1 "
                           "WHEN 'Unverified' THEN 2 WHEN 'Supported' THEN 3 WHEN 'Insufficient Information' THEN 4 ELSE 5 END, json_array_length(c.item_ids) DESC",
               params)
    for c in out:
        c["spread"] = len(c["item_ids"])
    return out


def claim_detail(conn, inv_id: int, cid: int) -> dict | None:
    c = one(conn, "SELECT c.*, n.title AS narrative_title FROM claims c LEFT JOIN narratives n ON n.id=c.narrative_id "
                  "WHERE c.investigation_id=? AND c.id=?", (inv_id, cid))
    if not c:
        return None
    c["items"] = search_items(conn, inv_id, ids=c["item_ids"][:200], sort="time_asc", page_size=200)["items"]
    return c


def coordination(conn, inv_id: int) -> dict:
    clusters = rows(conn, "SELECT * FROM coord_clusters WHERE investigation_id=? ORDER BY score DESC", (inv_id,))
    pairs = rows(conn, "SELECT * FROM coord_pairs WHERE investigation_id=? ORDER BY score DESC", (inv_id,))
    acc_ids = {p["account_a"] for p in pairs} | {p["account_b"] for p in pairs}
    for c in clusters:
        acc_ids |= set(c["members"])
    accs = {}
    if acc_ids:
        ids = sorted(acc_ids)
        for a in rows(conn, f"""SELECT a.id, a.platform, a.kind, a.display_name, a.handle, a.url, a.created_at,
                                       a.created_at_source, a.followers, a.avatar_url, a.avatar_hash, a.is_reference,
                                       a.is_synthetic, (SELECT count(*) FROM items i WHERE i.account_id=a.id) AS items
                                FROM accounts a WHERE a.id IN ({','.join('?' * len(ids))})""", ids):
            accs[a["id"]] = a
    member_cluster = {m: c["id"] for c in clusters for m in c["members"]}
    for c in clusters:
        c["accounts"] = [accs[m] for m in c["members"] if m in accs]
        c["pairs"] = [p for p in pairs if p["account_a"] in c["members"] and p["account_b"] in c["members"]]
    nodes = [{**a, "cluster_id": member_cluster.get(a["id"])} for a in accs.values()]
    edges = [{"source": p["account_a"], "target": p["account_b"], "score": p["score"],
              "flagged": p["indicators"]["flagged"], "strong": p["indicators"]["strong_indicators"],
              "scores": p["indicators"]["scores"]} for p in pairs if p["score"] >= 0.15]
    return {"clusters": clusters, "pairs": pairs[:500], "graph": {"nodes": nodes, "edges": edges}}


def pair_detail(conn, inv_id: int, a: int, b: int) -> dict | None:
    a, b = min(a, b), max(a, b)
    p = one(conn, "SELECT * FROM coord_pairs WHERE investigation_id=? AND account_a=? AND account_b=?", (inv_id, a, b))
    if not p:
        return None
    ind = p["indicators"]
    ids = sorted({x for pr in ind["dup_pairs"] for x in pr} | {x for pr in ind["sync_examples"] for x in pr} |
                 {x["item_id"] for x in ind["amplification"]} |
                 {x["target_item_id"] for x in ind["amplification"] if x.get("target_item_id")})
    p["items"] = {i["id"]: i for i in search_items(conn, inv_id, ids=ids, page_size=500)["items"]}
    p["accounts"] = [one(conn, "SELECT * FROM accounts WHERE id=?", (x,)) for x in (a, b)]
    return p


def propagation(conn, inv_id: int, nid: int | None) -> dict:
    ns = rows(conn, "SELECT id, title, size, first_seen, platforms FROM narratives WHERE investigation_id=? ORDER BY first_seen",
              (inv_id,))
    cross = []
    for n in ns:
        o = origin_summary(conn, inv_id, n["id"])
        fp = {p: {"id": v["id"], "published_at": v["published_at"], "account": v["display_name"]}
              for p, v in o["first_by_platform"].items()}
        cross.append({"narrative_id": n["id"], "title": n["title"], "size": n["size"], "first_by_platform": fp,
                      "earliest": o["earliest_observed"][0] if o["earliest_observed"] else None,
                      "started_before_window": o["started_before_window"]})
    out = {"narratives": cross}
    if nid and not any(n["id"] == nid for n in ns):
        return None  # narrative belongs to another investigation (or does not exist)
    if nid:
        edges = rows(conn, "SELECT * FROM propagation_edges WHERE investigation_id=? AND narrative_id=? ORDER BY lag_seconds",
                     (inv_id, nid))
        ids = sorted({e["from_item_id"] for e in edges} | {e["to_item_id"] for e in edges})
        out["edges"] = edges
        out["items"] = {i["id"]: i for i in search_items(conn, inv_id, ids=ids, page_size=500)["items"]}
        out["origin"] = origin_summary(conn, inv_id, nid)
        out["spikes"] = rows(conn, "SELECT * FROM spikes WHERE investigation_id=? AND narrative_id=?", (inv_id, nid))
        d = narrative_detail(conn, inv_id, nid)
        out["timeline_hourly"] = d["timeline_hourly"] if d else []
    else:
        out["edge_counts"] = rows(conn, "SELECT relation, evidence_level, count(*) AS n FROM propagation_edges "
                                        "WHERE investigation_id=? GROUP BY relation, evidence_level", (inv_id,))
        out["spikes"] = rows(conn, "SELECT * FROM spikes WHERE investigation_id=? AND narrative_id IS NULL", (inv_id,))
    return out


def accounts_list(conn, inv_id: int, q: str | None = None, platform: str | None = None, limit: int = 200) -> list[dict]:
    sql = """SELECT a.*, (SELECT count(*) FROM items i WHERE i.account_id=a.id) AS items FROM accounts a
             WHERE a.investigation_id=?"""
    params: list = [inv_id]
    if platform:
        sql += " AND a.platform=?"; params.append(platform)
    if q:
        sql += " AND (a.display_name LIKE ? OR a.handle LIKE ?)"; params += [f"%{q}%", f"%{q}%"]
    return rows(conn, sql + " ORDER BY items DESC LIMIT ?", params + [limit])


def llm_calls(conn, inv_id: int | None = None, limit: int = 200) -> list[dict]:
    if inv_id:
        return rows(conn, "SELECT * FROM llm_calls WHERE investigation_id=? ORDER BY id DESC LIMIT ?", (inv_id, limit))
    return rows(conn, "SELECT * FROM llm_calls ORDER BY id DESC LIMIT ?", (limit,))


def run_log(conn, inv_id: int, limit: int = 3000, earlier_limit: int = 500) -> list[dict]:
    """Messages of the latest run (newest first), then those of earlier runs (collection, previous analyses) marked
    earlier=1, so a Re-analyse does not hide how the data was collected."""
    r = conn.execute("SELECT json_extract(stats, '$.run.log_from') FROM investigations WHERE id=?", (inv_id,)).fetchone()
    start = (r[0] if r and r[0] is not None else 0)
    cur = rows(conn, "SELECT ts, platform, level, message FROM collection_log WHERE investigation_id=? AND id>? "
                     "AND level!='debug' ORDER BY id DESC LIMIT ?", (inv_id, start, limit))
    old = rows(conn, "SELECT ts, platform, level, message, 1 AS earlier FROM collection_log WHERE investigation_id=? "
                     "AND id<=? AND level!='debug' ORDER BY id DESC LIMIT ?", (inv_id, start, earlier_limit))
    return cur + old
