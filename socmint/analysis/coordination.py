"""Coordinated activity detection (deterministic, explainable).

For every pair of accounts we measure observable indicators:
  dup       near-identical content (SimHash Hamming <= 10 or word-shingle Jaccard >= 0.5), excluding text that
            copies a designated reference source (e.g. outlets republishing an official press release)
  sync      posting in the same narrative within a time window (default 10 min), corrected for the number of
            co-occurrences expected by chance given each account's activity
  amplify   forwards / links of the other account's posts (reciprocal amplification weighted higher)
  avatar    re-used profile image (perceptual dHash Hamming <= 6; blank/default avatars ignored)
  created   account creation dates close together AND recent (only where the platform exposes them)
  narrative overlap of narratives the two accounts participate in (supporting signal only)

Pair score = weighted sum. A pair is FLAGGED only if score >= threshold AND at least two independent
strong indicators (dup, sync, amplify, avatar, created) are present, at least one of them BEHAVIOURAL
(dup, sync, amplify) - one signal alone, or account metadata alone, never suffices.
Clusters = Louvain communities over flagged pairs. Indicators are observed facts; "coordination" is an
inference from them, and the UI says so.
"""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from datetime import timedelta
from itertools import combinations

import networkx as nx
import numpy as np

from .. import media, textutil
from ..db import dumps
from .corpus import Corpus, parse_ts

DEFAULTS = {"sync_window_minutes": 10, "pair_threshold": 0.35, "min_strong_indicators": 2,
            "creation_window_days": 14, "recent_account_days": 180}
WEIGHTS = {"dup": 0.25, "sync": 0.25, "amplify": 0.15, "avatar": 0.15, "created": 0.1, "narrative": 0.1}
STRONG = ("dup", "sync", "amplify", "avatar", "created")
BEHAVIOURAL = ("dup", "sync", "amplify")
# Similarity above which a post published within 72h after a reference-source post is treated as
# republishing that statement (measured on the demo: press copies 0.63-0.73 TF-IDF; topical
# discussion of the same subject <= 0.25).
REF_COPY_THRESHOLD = {"tfidf": 0.55, "embeddings": 0.86}


def _near_dup(a: dict, b: dict, ta: str, tb: str) -> bool:
    if a.get("content_hash") and a["content_hash"] == b.get("content_hash"):
        return True
    if textutil.hamming_hex(a.get("simhash"), b.get("simhash")) <= 10:
        return True
    return textutil.jaccard_shingles(ta, tb) >= 0.5


def run(conn: sqlite3.Connection, corpus: Corpus, options: dict | None = None) -> dict:
    opt = {**DEFAULTS, **(options or {})}
    inv_id = corpus.inv["id"]
    narr_of = {r[0]: r[1] for r in conn.execute(
        "SELECT ni.item_id, ni.narrative_id FROM narrative_items ni JOIN narratives n ON n.id=ni.narrative_id "
        "WHERE n.investigation_id=?", (inv_id,))}
    ref = corpus.reference_accounts
    by_acc: dict[int, list[dict]] = defaultdict(list)
    for it in corpus.items:
        if it["account_id"]:
            by_acc[it["account_id"]].append(it)
    candidates = [a for a in by_acc if a not in ref]
    span_min = max(60.0, (max(i["ts"] for i in corpus.items) - min(i["ts"] for i in corpus.items)).total_seconds() / 60) \
        if corpus.items else 60.0

    # texts that copy a reference source are excluded from duplicate/sync evidence
    ref_items = [it for it in corpus.items if it["account_id"] in ref and it["id"] in corpus.texts]
    copy_thr = REF_COPY_THRESHOLD["embeddings" if corpus.vector_method.startswith("embeddings") else "tfidf"]
    copies_ref = set()
    for it in corpus.items:
        if it["id"] in corpus.texts and it["account_id"] not in ref:
            for r in ref_items:
                if r["ts"] <= it["ts"] <= r["ts"] + timedelta(hours=72) and (
                        _near_dup(it, r, corpus.texts[it["id"]], corpus.texts[r["id"]])
                        or corpus.sim(it["id"], r["id"]) >= copy_thr):
                    copies_ref.add(it["id"])
                    break

    ind: dict[tuple[int, int], dict] = defaultdict(lambda: defaultdict(list))

    def key(a, b):
        return (a, b) if a < b else (b, a)

    texts = corpus.all_texts or corpus.texts
    dup_n: Counter = Counter()

    def add_dup(x: dict, y: dict) -> None:
        k = key(x["account_id"], y["account_id"])
        dup_n[k] += 1
        if len(ind[k]["dup"]) < 20:
            ind[k]["dup"].append([x["id"], y["id"]])

    # dup: candidates instead of all pairs - (1) exact copies grouped by content hash and compared per account
    # (each copy paired once), (2) SimHash band buckets, (3) embedding-similar texts. Spam is included here.
    textual = [it for it in corpus.items if it["id"] in texts and it["account_id"] in candidates
               and it["id"] not in copies_ref and len(textutil.normalize(texts[it["id"]])) >= 30]
    by_hash: dict[str, dict[int, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for it in textual:
        if it.get("content_hash"):
            by_hash[it["content_hash"]][it["account_id"]].append(it)
    for accs in by_hash.values():
        al = sorted(accs)
        for x in range(len(al)):
            for y in range(x + 1, len(al)):
                for ia, ib in zip(accs[al[x]], accs[al[y]]):
                    add_dup(ia, ib)
    cand: set[tuple[int, int]] = set()
    buckets: dict[tuple, list[dict]] = defaultdict(list)
    for it in textual:
        sh = it.get("simhash")
        if sh:
            for band in range(8):
                buckets[(band, sh[band * 2:(band + 1) * 2])].append(it)
    for bucket in buckets.values():
        if len(bucket) > 300:            # very common band value: uninformative, skip
            continue
        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                cand.add((min(bucket[i]["id"], bucket[j]["id"]), max(bucket[i]["id"], bucket[j]["id"])))
    if corpus.S is not None and len(corpus.uniq_texts) > 1:
        # row blocks instead of np.triu(S): a copy of the full matrix needs N x N x 4 bytes more memory
        # (528 MB for 11,761 texts) and failed a month-long run on a laptop short of memory
        S, n_u, found, block = corpus.S, corpus.S.shape[0], 0, 512
        for r0 in range(0, n_u, block):
            rows_ = np.asarray(S[r0:r0 + block])
            for du, v in np.argwhere(rows_ >= 0.9):
                u = r0 + int(du)
                if v <= u:
                    continue
                for x in corpus.members_of_uniq[u][:5]:
                    for y in corpus.members_of_uniq[int(v)][:5]:
                        cand.add((min(x, y), max(x, y)))
                found += 1
                if found >= 20000:
                    break
            if found >= 20000:
                break
    textual_ids = {it["id"] for it in textual}
    for x_id, y_id in cand:
        if x_id not in textual_ids or y_id not in textual_ids:
            continue
        x, y = corpus.by_id[x_id], corpus.by_id[y_id]
        if x["account_id"] == y["account_id"] or (x.get("content_hash") and x["content_hash"] == y.get("content_hash")):
            continue
        if _near_dup(x, y, texts[x_id], texts[y_id]):
            add_dup(x, y)

    # sync: same narrative (or, for content outside narratives such as spam, the same text) within the window
    win = timedelta(minutes=opt["sync_window_minutes"])
    by_narr: dict[object, list[dict]] = defaultdict(list)
    for it in corpus.items:
        n = narr_of.get(it["id"])
        if n is None and it["id"] in texts and it.get("content_hash"):
            n = ("text", it["content_hash"])
        if n is not None and it["account_id"] in candidates and it["id"] not in copies_ref:
            by_narr[n].append(it)
    for n, its in by_narr.items():
        its.sort(key=lambda x: x["ts"])
        for i, a in enumerate(its):
            for b in its[i + 1:]:
                if b["ts"] - a["ts"] > win:
                    break
                if a["account_id"] != b["account_id"]:
                    k = key(a["account_id"], b["account_id"])
                    if len(ind[k]["sync"]) < 400:
                        ind[k]["sync"].append([a["id"], b["id"]])

    # amplification: forwards and links to the other account's posts
    url_owner = {}
    for it in corpus.items:
        if it.get("url"):
            url_owner[it["url"].rstrip("/")] = it
    for it in corpus.items:
        a = it["account_id"]
        if a not in candidates:
            continue
        targets = []
        src = corpus.forward_source(it)
        if src:
            targets.append(("forward", src))
        elif it.get("fwd_account_id") and it["fwd_account_id"] != a:
            targets.append(("forward", {"account_id": it["fwd_account_id"], "id": None}))
        for link in it.get("links") or []:
            o = url_owner.get(link.rstrip("/"))
            if o:
                targets.append(("link", o))
        for kind, tgt in targets:
            b = tgt["account_id"]
            if b and b != a and b not in ref:
                ind[key(a, b)]["amplify"].append({"kind": kind, "from_account": a, "to_account": b,
                                                  "item_id": it["id"], "target_item_id": tgt.get("id")})

    # avatar + creation date: pairwise over candidate accounts that have them
    accs = {a: corpus.accounts[a] for a in candidates if a in corpus.accounts}
    with_avatar = [a for a, v in accs.items() if not media.is_blank_hash(v.get("avatar_hash"))]
    for a, b in combinations(with_avatar, 2):
        d = textutil.hamming_hex(accs[a]["avatar_hash"], accs[b]["avatar_hash"])
        if d <= 6:
            ind[key(a, b)]["avatar"].append({"hamming": d, "hash_a": accs[a]["avatar_hash"], "hash_b": accs[b]["avatar_hash"]})
    start = parse_ts(corpus.inv["start_date"] + "T00:00:00Z")
    with_created = [a for a, v in accs.items() if v.get("created_at")]
    for a, b in combinations(with_created, 2):
        ca, cb = parse_ts(accs[a]["created_at"]), parse_ts(accs[b]["created_at"])
        gap = abs((ca - cb).days)
        if gap <= opt["creation_window_days"]:
            recent = (start - ca).days <= opt["recent_account_days"] and (start - cb).days <= opt["recent_account_days"]
            ind[key(a, b)]["created"].append({"gap_days": gap, "a": accs[a]["created_at"][:10],
                                              "b": accs[b]["created_at"][:10], "both_recent": recent})

    narrs_of_acc: dict[int, set] = defaultdict(set)
    for it in corpus.items:
        if it["id"] in narr_of:
            narrs_of_acc[it["account_id"]].add(narr_of[it["id"]])

    # ---------- scoring ----------
    pairs = []
    for (a, b), d in ind.items():
        n_a, n_b = len(by_acc.get(a, [])), len(by_acc.get(b, []))
        sync_events = len({tuple(sorted(x)) for x in d.get("sync", [])})
        expected = n_a * n_b * (2 * opt["sync_window_minutes"]) / span_min
        sync_excess = max(0.0, sync_events - expected)
        amp = d.get("amplify", [])
        dirs = {(x["from_account"], x["to_account"]) for x in amp}
        reciprocal = (a, b) in dirs and (b, a) in dirs
        created = d.get("created", [])
        sa, sb = narrs_of_acc.get(a, set()), narrs_of_acc.get(b, set())
        narr_j = len(sa & sb) / len(sa | sb) if (sa | sb) else 0
        s = {
            "dup": min(1.0, dup_n[(a, b)] / 3),
            "sync": min(1.0, sync_excess / 3),
            "amplify": min(1.0, len(amp) / 3 + (0.3 if reciprocal else 0)),
            "avatar": (1.0 if d["avatar"][0]["hamming"] <= 2 else 0.8) if d.get("avatar") else 0.0,
            "created": ((1.0 if created[0]["gap_days"] <= 7 else 0.6) * (1.0 if created[0]["both_recent"] else 0.3))
            if created else 0.0,
            "narrative": narr_j if len(sa & sb) >= 1 else 0.0,
        }
        score = round(sum(WEIGHTS[k] * v for k, v in s.items()), 3)
        strong = [k for k in STRONG if s[k] >= 0.3]
        # at least two independent indicators, and at least one must be BEHAVIOURAL (what the accounts did):
        # account metadata alone (shared stock avatar + similar creation date) is a lead, not coordination
        flagged = (score >= opt["pair_threshold"] and len(strong) >= opt["min_strong_indicators"]
                   and any(k in BEHAVIOURAL for k in strong))
        detail = {
            "scores": {k: round(v, 3) for k, v in s.items()}, "strong_indicators": strong, "flagged": flagged,
            "dup_pairs": d.get("dup", [])[:20], "dup_count": dup_n[(a, b)],
            "sync_events": sync_events, "sync_expected_by_chance": round(expected, 2),
            "sync_examples": d.get("sync", [])[:10], "amplification": amp[:20], "amplification_count": len(amp),
            "reciprocal_amplification": reciprocal, "avatar": d.get("avatar", [])[:1], "creation": created[:1],
            "shared_narratives": sorted(sa & sb),
        }
        if score > 0.1:
            pairs.append((a, b, score, detail))
            conn.execute("INSERT INTO coord_pairs(investigation_id, account_a, account_b, score, indicators) VALUES (?,?,?,?,?)",
                         (inv_id, a, b, score, dumps(detail)))

    # ---------- clusters ----------
    G = nx.Graph()
    detail_of = {(a, b): det for a, b, _, det in pairs}   # O(1) lookup (a linear scan per edge took 45 min on 318k pairs)
    for a, b, score, det in pairs:
        if det["flagged"]:
            G.add_edge(a, b, weight=score)
    clusters = []
    if G.number_of_edges():
        comms = nx.community.louvain_communities(G, weight="weight", seed=42, resolution=0.8)
        for com in sorted(comms, key=lambda c: -len(c)):
            if len(com) < 2:
                continue
            sub = G.subgraph(com)
            edge_scores = [d["weight"] for _, _, d in sub.edges(data=True)]
            mean = sum(edge_scores) / len(edge_scores) if edge_scores else 0
            density = nx.density(sub)
            cscore = round(mean * (0.7 + 0.3 * density), 3)
            level = "High" if cscore >= 0.55 else "Medium" if cscore >= 0.42 else "Low"
            members = sorted(com)
            counts = Counter()
            for a, b in sub.edges():
                det = detail_of.get((a, b)) or detail_of[(b, a)]
                for k in det["strong_indicators"]:
                    counts[k] += 1
            plats = Counter(corpus.accounts[m]["platform"] for m in members if m in corpus.accounts)
            summary = {"flagged_pairs": sub.number_of_edges(), "density": round(density, 3),
                       "indicator_pairs": dict(counts), "platforms": dict(plats),
                       "items": sum(len(by_acc.get(m, [])) for m in members)}
            expl = (f"{len(members)} accounts across {', '.join(f'{k} ({v})' for k, v in plats.items())}; "
                    f"{sub.number_of_edges()} account pairs each show at least {opt['min_strong_indicators']} independent "
                    "indicators: " + ", ".join(f"{_LABEL[k]} in {v} pairs" for k, v in counts.most_common()) +
                    ". These are observed patterns; common control of the accounts is inferred, not proven.")
            cur = conn.execute("INSERT INTO coord_clusters(investigation_id, members, score, level, indicator_summary, "
                               "explanation) VALUES (?,?,?,?,?,?)", (inv_id, dumps(members), cscore, level,
                                                                      dumps(summary), expl))
            clusters.append(cur.lastrowid)
    conn.commit()
    return {"pairs_scored": len(pairs), "pairs_flagged": sum(1 for p in pairs if p[3]["flagged"]),
            "clusters": len(clusters), "reference_copies_excluded": len(copies_ref), "options": opt}


_LABEL = {"dup": "near-identical content", "sync": "synchronised posting", "amplify": "forwarding/linking",
          "avatar": "re-used profile image", "created": "close creation dates", "narrative": "shared narratives"}
