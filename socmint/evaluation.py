"""Evaluation of analytical output against the SYNTHETIC ground truth.

These numbers describe performance on the fictional demo dataset only. They are NOT a measure of
real-world accuracy, which requires a labelled evaluation set drawn from real collected data.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score

from . import textutil
from .analysis.vectors import sim_matrix, tfidf_matrix
from .db import rows
from .pipeline import ground_truth_path


def _prf(pred: set, gold: set) -> dict:
    tp = len(pred & gold)
    p = tp / len(pred) if pred else 0.0
    r = tp / len(gold) if gold else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3), "tp": tp,
            "false_positives": sorted(pred - gold), "false_negatives": sorted(gold - pred)}


def evaluate(conn, inv_id: int) -> dict | None:
    path = ground_truth_path(inv_id)
    if not path.exists():
        return None
    gt = json.loads(path.read_text(encoding="utf-8"))
    items = rows(conn, "SELECT id, external_id, published_at, account_id FROM items WHERE investigation_id=?", (inv_id,))
    ext_of = {i["id"]: i["external_id"] for i in items}
    id_of = {i["external_id"]: i["id"] for i in items}
    acc_ext = {a["id"]: a["external_id"] for a in rows(conn, "SELECT id, external_id FROM accounts WHERE investigation_id=?",
                                                         (inv_id,))}
    assign = {r["item_id"]: r["narrative_id"] for r in rows(
        conn, "SELECT ni.item_id, ni.narrative_id FROM narrative_items ni JOIN narratives n ON n.id=ni.narrative_id "
              "WHERE n.investigation_id=?", (inv_id,))}
    labels = gt["narrative_labels"]

    # ---- narratives ----
    signal = [i for i in items if labels.get(i["external_id"], "N0") != "N0"]
    clustered = [i for i in signal if i["id"] in assign]
    y_true = [labels[i["external_id"]] for i in clustered]
    y_pred = [assign[i["id"]] for i in clustered]
    by_cluster = defaultdict(Counter)
    for t, p in zip(y_true, y_pred):
        by_cluster[p][t] += 1
    purity = sum(c.most_common(1)[0][1] for c in by_cluster.values()) / max(1, len(clustered))
    majority = {p: c.most_common(1)[0][0] for p, c in by_cluster.items()}
    noise_items = [i for i in items if labels.get(i["external_id"]) == "N0"]
    narr = {
        "items_with_signal_labels": len(signal),
        "coverage": round(len(clustered) / max(1, len(signal)), 3),
        "purity": round(purity, 3),
        "adjusted_rand_index": round(adjusted_rand_score(y_true, y_pred), 3) if clustered else None,
        "nmi": round(normalized_mutual_info_score(y_true, y_pred), 3) if clustered else None,
        "clusters": len(by_cluster),
        "clusters_per_true_narrative": dict(Counter(majority.values())),
        "noise_items_left_unclustered": round(sum(1 for i in noise_items if i["id"] not in assign) / max(1, len(noise_items)), 3),
    }

    # ---- coordination ----
    flagged = set()
    for c in rows(conn, "SELECT members FROM coord_clusters WHERE investigation_id=?", (inv_id,)):
        flagged |= {acc_ext[m] for m in c["members"]}
    gold = set(gt["coordinated_accounts"])
    coord = _prf(flagged, gold)
    coord["must_not_flag_violations"] = sorted(flagged & set(gt["must_not_flag"]))

    # ---- claims ----
    claims = rows(conn, "SELECT id, text, verdict, confidence FROM claims WHERE investigation_id=?", (inv_id,))
    claim_res = []
    if claims:
        M = tfidf_matrix([c["claim"] for c in gt["claims"]] + [c["text"] for c in claims])
        S = sim_matrix(M[: len(gt["claims"])], M[len(gt["claims"]):])
        for k, g in enumerate(gt["claims"]):
            cands = []
            for j, c in enumerate(claims):
                norm = textutil.normalize(c["text"])
                kw = sum(1 for w in g["keywords"] if w in norm)
                if kw >= 1 and S[k, j] >= 0.2:
                    cands.append((kw, S[k, j], c))
            if cands:
                best = max(cands, key=lambda x: (x[0], x[1]))[2]
                claim_res.append({"claim": g["claim"], "expected": g["expected"], "matched": best["text"],
                                  "verdict": best["verdict"], "correct": best["verdict"] == g["expected"]})
            else:
                claim_res.append({"claim": g["claim"], "expected": g["expected"], "matched": None, "verdict": None,
                                  "correct": False})
    found = [c for c in claim_res if c["matched"]]
    claims_eval = {"ground_truth_claims": len(gt["claims"]), "extracted": len(found),
                   "verdict_accuracy_on_extracted": round(sum(c["correct"] for c in found) / max(1, len(found)), 3),
                   "verdict_accuracy_overall": round(sum(c["correct"] for c in claim_res) / max(1, len(claim_res)), 3),
                   "details": claim_res}

    # ---- origin ----
    narratives = {n["id"]: n for n in rows(conn, "SELECT id FROM narratives WHERE investigation_id=?", (inv_id,))}
    members = defaultdict(list)
    for iid, nid in assign.items():
        members[nid].append(iid)
    pub = {i["id"]: (i["published_at"], i["id"]) for i in items}
    origin = []
    for lab, ext in gt["earliest_observed"].items():
        # the system narrative(s) whose majority label is `lab`; take the earliest observed item across them
        nids = [n for n, m in majority.items() if m == lab and n in narratives]
        cand = [i for n in nids for i in members[n]]
        if not cand:
            origin.append({"narrative": lab, "expected": ext, "found": None, "correct": False})
            continue
        earliest = min(cand, key=lambda i: pub[i])
        origin.append({"narrative": lab, "expected": ext, "found": ext_of[earliest], "correct": ext_of[earliest] == ext})

    # ---- propagation (confirmed edges) ----
    edges = rows(conn, "SELECT from_item_id, to_item_id, relation FROM propagation_edges WHERE investigation_id=? AND "
                       "evidence_level='confirmed'", (inv_id,))
    fwd_items = rows(conn, "SELECT id, fwd_from FROM items WHERE investigation_id=? AND fwd_from IS NOT NULL", (inv_id,))
    expected_fwd = {(id_of.get((f["fwd_from"] or {}).get("source_external_id")), f["id"]) for f in fwd_items}
    expected_fwd = {e for e in expected_fwd if e[0]}
    got_fwd = {(e["from_item_id"], e["to_item_id"]) for e in edges if e["relation"] == "forward"}
    prop = {"forward_edges_expected": len(expected_fwd), "forward_edges_recovered": len(expected_fwd & got_fwd),
            "link_edges": sum(1 for e in edges if e["relation"] == "link")}

    return {"dataset": gt["dataset"],
            "disclaimer": "Measured on the fictional synthetic dataset only. Not an estimate of real-world accuracy.",
            "narratives": narr, "coordination": coord, "claims": claims_eval,
            "origin": {"correct": sum(o["correct"] for o in origin), "total": len(origin), "details": origin},
            "propagation": prop}
