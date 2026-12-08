"""End-to-end: synthetic demo -> full deterministic analysis -> scored against ground truth.

These thresholds guard against regressions on the SYNTHETIC dataset; they are not real-world accuracy.
"""
from socmint import evaluation
from socmint.db import connect, rows


def test_demo_is_deterministic_and_labelled(demo_investigation):
    conn = connect()
    n_items, n_synth = conn.execute("SELECT count(*), sum(is_synthetic) FROM items WHERE investigation_id=?",
                                    (demo_investigation,)).fetchone()
    assert n_items > 200 and n_items == n_synth
    assert all(a["is_synthetic"] for a in rows(conn, "SELECT is_synthetic FROM accounts WHERE investigation_id=?",
                                                 (demo_investigation,)))
    urls = [r["url"] for r in rows(conn, "SELECT url FROM items WHERE investigation_id=?", (demo_investigation,))]
    assert all(u.startswith("https://demo.invalid/") for u in urls)  # nothing resolves to a real page


def test_demo_scores_against_ground_truth(demo_investigation):
    e = evaluation.evaluate(connect(), demo_investigation)
    co = e["coordination"]
    assert co["precision"] == 1.0 and co["recall"] == 1.0, co
    assert co["must_not_flag_violations"] == []          # press-release republication is not "coordination"
    assert e["origin"]["correct"] == e["origin"]["total"] == 4
    assert e["propagation"]["forward_edges_recovered"] == e["propagation"]["forward_edges_expected"] > 0
    assert e["propagation"]["link_edges"] > 0             # Telegram <-> YouTube links confirmed
    assert e["claims"]["verdict_accuracy_overall"] >= 5 / 6, e["claims"]["details"]
    assert e["narratives"]["purity"] >= 0.9


def test_every_narrative_and_claim_is_traceable(demo_investigation):
    conn = connect()
    item_ids = {r["id"] for r in rows(conn, "SELECT id FROM items WHERE investigation_id=?", (demo_investigation,))}
    for n in rows(conn, "SELECT * FROM narratives WHERE investigation_id=?", (demo_investigation,)):
        members = {r["item_id"] for r in rows(conn, "SELECT item_id FROM narrative_items WHERE narrative_id=?", (n["id"],))}
        assert members and members <= item_ids
        assert set(n["representative_ids"]) <= members
        for kc in n["key_claims"]:
            assert kc["source_item_ids"] and set(kc["source_item_ids"]) <= members
    for c in rows(conn, "SELECT * FROM claims WHERE investigation_id=?", (demo_investigation,)):
        assert c["item_ids"] and set(c["item_ids"]) <= item_ids
        if c["verdict"] in ("Supported", "Contradicted", "Potentially Misleading"):
            assert any(e["kind"] in ("fact_check", "reference_source") for e in c["evidence"])


def test_propagation_distinguishes_confirmed_and_inferred(demo_investigation):
    conn = connect()
    edges = rows(conn, "SELECT relation, evidence_level FROM propagation_edges WHERE investigation_id=?",
                 (demo_investigation,))
    for e in edges:
        assert (e["relation"] in ("forward", "link")) == (e["evidence_level"] == "confirmed")
