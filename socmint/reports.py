"""JSON / CSV exports and the HTML intelligence report.

Exports preserve source links, timestamps, evidence and confidence, and carry the data provenance
(live vs SYNTHETIC) and method notes. They never contain credentials or session data.
"""
from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import __version__, queries
from .db import rows, utcnow

TEMPLATES = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))

ITEM_EXPORT = ["id", "platform", "item_type", "external_id", "published_at", "url", "account_name", "account_handle",
               "account_url", "container_name", "title", "text", "lang", "views", "likes", "comment_count", "forwards",
               "reply_count", "media_type", "media_thumbnail", "media_duration", "narrative_id", "narrative_title",
               "is_synthetic"]


class ScopeError(ValueError):
    pass


def _provenance(inv: dict) -> dict:
    synthetic = inv["mode"] == "demo"
    return {
        "data_mode": "SYNTHETIC DEMONSTRATION DATA (fictional)" if synthetic else "LIVE COLLECTED DATA",
        "is_synthetic": synthetic,
        "generated_at": utcnow(),
        "generator": f"Threadline v{__version__}",
        "notes": [
            "Earliest observed = earliest item in the collected data; not necessarily the original creator.",
            "Coordination findings are inferences from observed indicators, not proof of common control.",
            "Verdicts rely on retrieved evidence documents; 'Insufficient Information' does not mean false.",
            "YouTube analysis covers metadata and comments only; video/audio content and transcripts were not analysed.",
        ] + (["All accounts, posts, metrics and fact-checks in this dataset are fictional."] if synthetic else []),
    }


def export_json(conn, inv_id: int, scope: str = "full", include_raw: bool = False) -> dict:
    inv = queries.investigation(conn, inv_id)
    if not inv:
        raise ScopeError("Investigation not found")
    base = {"provenance": _provenance(inv),
            "investigation": {k: inv[k] for k in ("id", "name", "topic", "start_date", "end_date", "platforms", "mode",
                                                   "status", "created_at", "stats", "analysis_meta")}}
    kind, _, ref = scope.partition(":")
    if kind == "full":
        cols = ITEM_EXPORT + (["raw", "media", "fwd_from", "links"] if include_raw else ["media", "fwd_from", "links"])
        items = queries.search_items(conn, inv_id, page_size=500, sort="time_asc")
        all_items, page = list(items["items"]), 1
        while len(all_items) < items["total"]:
            page += 1
            all_items += queries.search_items(conn, inv_id, page=page, page_size=500, sort="time_asc")["items"]
        if include_raw:
            raw = {r["id"]: r["raw"] for r in rows(conn, "SELECT id, raw FROM items WHERE investigation_id=?", (inv_id,))}
            for i in all_items:
                i["raw"] = raw.get(i["id"])
        base.update(
            items=[{k: i.get(k) for k in cols} for i in all_items],
            accounts=queries.accounts_list(conn, inv_id, limit=100000),
            narratives=[{**n, "item_ids": [r[0] for r in conn.execute(
                "SELECT item_id FROM narrative_items WHERE narrative_id=?", (n["id"],))]}
                for n in queries.narratives_list(conn, inv_id)],
            claims=queries.claims_list(conn, inv_id),
            coordination={k: v for k, v in queries.coordination(conn, inv_id).items() if k != "graph"},
            propagation_edges=rows(conn, "SELECT * FROM propagation_edges WHERE investigation_id=?", (inv_id,)),
            spikes=rows(conn, "SELECT * FROM spikes WHERE investigation_id=?", (inv_id,)),
        )
    elif kind == "narrative":
        d = queries.narrative_detail(conn, inv_id, int(ref))
        if not d:
            raise ScopeError("Narrative not found")
        base["narrative"] = d
        base["propagation"] = queries.propagation(conn, inv_id, int(ref))
    elif kind == "claim":
        d = queries.claim_detail(conn, inv_id, int(ref))
        if not d:
            raise ScopeError("Claim not found")
        base["claim"] = d
    elif kind == "cluster":
        co = queries.coordination(conn, inv_id)
        c = next((c for c in co["clusters"] if c["id"] == int(ref)), None)
        if not c:
            raise ScopeError("Cluster not found")
        base["cluster"] = c
    else:
        raise ScopeError("scope must be full, narrative:<id>, claim:<id> or cluster:<id>")
    return base


CSV_TABLES = ("items", "accounts", "narratives", "claims", "coordination_pairs", "coordination_clusters", "propagation")


def export_csv(conn, inv_id: int, table: str) -> str:
    inv = queries.investigation(conn, inv_id)
    if not inv:
        raise ScopeError("Investigation not found")
    synthetic = inv["mode"] == "demo"
    if table == "items":
        data = export_json(conn, inv_id)["items"]
        cols = ITEM_EXPORT
        for r in data:                      # flatten the media metadata into plain columns
            m = r.get("media") or {}
            if isinstance(m, str):
                try:
                    m = json.loads(m)
                except ValueError:
                    m = {}
            r["media_type"] = m.get("kind") or m.get("type")
            r["media_thumbnail"] = m.get("thumbnail")
            r["media_duration"] = m.get("duration")
    elif table == "accounts":
        data = queries.accounts_list(conn, inv_id, limit=100000)
        cols = ["id", "platform", "kind", "external_id", "handle", "display_name", "url", "created_at",
                "created_at_source", "followers", "avatar_hash", "is_reference", "items", "is_synthetic"]
    elif table == "narratives":
        data = queries.narratives_list(conn, inv_id)
        for n in data:
            n["key_claims"] = " | ".join(c["text"] for c in n["key_claims"])
            n["platforms"] = "; ".join(f"{k}:{v}" for k, v in n["platforms"].items())
        cols = ["id", "title", "category", "summary", "key_claims", "size", "accounts", "first_seen", "last_seen",
                "platforms", "engagement", "method", "model"]
    elif table == "claims":
        data = queries.claims_list(conn, inv_id)
        for c in data:
            c["evidence_sources"] = " | ".join(f"{e['kind']}:{e.get('source_name')}:{e['stance']}:{e.get('url') or ''}"
                                               for e in c["evidence"])
            c["framing_flags"] = "; ".join(f["flag"] for f in c["framing_flags"])
            c["item_ids"] = " ".join(map(str, c["item_ids"]))
        cols = ["id", "narrative_id", "narrative_title", "text", "verdict", "confidence", "confidence_label",
                "explanation", "framing_flags", "evidence_sources", "spread", "item_ids", "extraction_method",
                "assessment_method"]
    elif table == "coordination_pairs":
        co = queries.coordination(conn, inv_id)
        names = {n["id"]: n["display_name"] for n in co["graph"]["nodes"]}
        data = [{"account_a": p["account_a"], "account_a_name": names.get(p["account_a"]), "account_b": p["account_b"],
                 "account_b_name": names.get(p["account_b"]), "score": p["score"], "flagged": p["indicators"]["flagged"],
                 "strong_indicators": "; ".join(p["indicators"]["strong_indicators"]),
                 **{f"score_{k}": v for k, v in p["indicators"]["scores"].items()},
                 "near_duplicate_pairs": p["indicators"]["dup_count"], "sync_events": p["indicators"]["sync_events"],
                 "sync_expected_by_chance": p["indicators"]["sync_expected_by_chance"],
                 "amplifications": p["indicators"]["amplification_count"]} for p in co["pairs"]]
        cols = list(data[0].keys()) if data else ["account_a", "account_b", "score"]
    elif table == "coordination_clusters":
        co = queries.coordination(conn, inv_id)
        data = [{"id": c["id"], "level": c["level"], "score": c["score"], "size": len(c["members"]),
                 "members": "; ".join(f"{a['display_name']} ({a['platform']})" for a in c["accounts"]),
                 "explanation": c["explanation"]} for c in co["clusters"]]
        cols = ["id", "level", "score", "size", "members", "explanation"]
    elif table == "propagation":
        data = rows(conn, """SELECT e.narrative_id, e.relation, e.evidence_level, e.basis, e.lag_seconds,
                                    e.from_item_id, fi.platform AS from_platform, fi.published_at AS from_time, fi.url AS from_url,
                                    e.to_item_id, ti.platform AS to_platform, ti.published_at AS to_time, ti.url AS to_url
                             FROM propagation_edges e JOIN items fi ON fi.id=e.from_item_id JOIN items ti ON ti.id=e.to_item_id
                             WHERE e.investigation_id=?""", (inv_id,))
        cols = list(data[0].keys()) if data else ["narrative_id"]
    else:
        raise ScopeError(f"table must be one of {CSV_TABLES}")
    buf = io.StringIO()
    buf.write("﻿")  # BOM so Excel opens Arabic text correctly
    if synthetic:
        buf.write("# SYNTHETIC DEMONSTRATION DATA - fictional accounts and content\n")
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in data:
        w.writerow({k: r.get(k) for k in cols})
    return buf.getvalue()


def _exec_summary(ov: dict, claims: list[dict], co: dict) -> list[str]:
    inv = ov["investigation"]
    accounts = sum(a["n"] for a in ov["accounts"])
    plats = Counter()
    for b in ov["items_by_type"]:
        plats[b["platform"]] += b["n"]
    out = [f"{ov['total_items']} items from {accounts} accounts were collected "
           f"({', '.join(f'{p.title()}: {n}' for p, n in plats.items())}) for {inv['start_date']} to {inv['end_date']}."]
    if ov.get("spam", {}).get("total"):
        out.append(f"{ov['spam']['total']} items from {ov['spam']['accounts']} accounts were classified as spam or "
                   "hashtag hijacking and excluded from narrative and claim analysis.")
    if ov["narratives"]:
        top = ov["narratives"][0]
        out.append(f"{len(ov['narratives'])} narratives were identified. The largest is “{top['title']}” "
                   f"({top['size']} items).")
    if claims:
        v = Counter(c["verdict"] for c in claims)
        out.append(f"{len(claims)} claims were assessed: " + ", ".join(f"{n} {k}" for k, n in v.most_common()) + ".")
    if co["clusters"]:
        c = co["clusters"][0]
        out.append(f"{len(co['clusters'])} coordinated account cluster(s) were inferred; the strongest ({c['level']}, "
                   f"score {c['score']}) contains {len(c['members'])} accounts.")
    else:
        out.append("No account cluster met the coordination criteria (two or more independent indicators).")
    return out


def html_report(conn, inv_id: int, scope: str = "full") -> str:
    inv = queries.investigation(conn, inv_id)
    if not inv:
        raise ScopeError("Investigation not found")
    ov = queries.overview(conn, inv_id)
    claims = queries.claims_list(conn, inv_id)
    co = queries.coordination(conn, inv_id)
    narratives = queries.narratives_list(conn, inv_id)
    kind, _, ref = scope.partition(":")
    ctx = {"inv": inv, "prov": _provenance(inv), "ov": ov, "scope": kind, "meta": inv["analysis_meta"] or {}}
    item_ids: set[int] = set()
    if kind == "full":
        ctx["summary"] = _exec_summary(ov, claims, co)
        ordered = sorted(narratives, key=lambda n: ((n.get("trend") or {}).get("kind") == "audience", -n["size"]))
        ctx["narratives"] = [queries.narrative_detail(conn, inv_id, n["id"]) for n in ordered[:12]]
        ctx["top_table"] = ordered
        ctx["claims"] = claims
        ctx["clusters"] = co["clusters"]
        ctx["propagation"] = queries.propagation(conn, inv_id, None)
    elif kind == "narrative":
        d = queries.narrative_detail(conn, inv_id, int(ref))
        if not d:
            raise ScopeError("Narrative not found")
        ctx["narratives"] = [d]
        ctx["claims"] = [c for c in claims if c["narrative_id"] == d["id"]]
        ctx["title_suffix"] = f"Narrative: {d['title']}"
    elif kind == "claim":
        d = queries.claim_detail(conn, inv_id, int(ref))
        if not d:
            raise ScopeError("Claim not found")
        ctx["claims"] = [d]
        ctx["title_suffix"] = "Claim assessment"
    elif kind == "cluster":
        c = next((c for c in co["clusters"] if c["id"] == int(ref)), None)
        if not c:
            raise ScopeError("Cluster not found")
        ctx["clusters"] = [c]
        ctx["title_suffix"] = f"Coordination cluster #{c['id']}"
    else:
        raise ScopeError("scope must be full, narrative:<id>, claim:<id> or cluster:<id>")
    for c in ctx.get("claims", []):
        item_ids |= set(c["item_ids"][:5])
    for c in ctx.get("clusters", []):
        for p in c["pairs"][:10]:
            for pr in p["indicators"]["dup_pairs"][:2]:
                item_ids |= set(pr)
    ctx["items"] = {i["id"]: i for i in queries.search_items(conn, inv_id, ids=sorted(item_ids), page_size=500)["items"]}
    return _env.get_template("report.html.j2").render(**ctx)
