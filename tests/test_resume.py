"""A failed analysis resumes from the failed step, keeping narratives and claims."""
from socmint import pipeline
from socmint.db import connect, set_progress


def test_resume_after_failure_keeps_narratives_and_claims(demo_investigation):
    inv = demo_investigation
    conn = connect()
    ids = lambda t: [r[0] for r in conn.execute(f"SELECT id FROM {t} WHERE investigation_id=? ORDER BY id", (inv,))]
    narr, cl = ids("narratives"), ids("claims")
    n_clusters = len(ids("coord_clusters"))
    assert narr and cl and n_clusters
    # simulate a run that died in coordination (stored run state without the step, like runs before this feature)
    conn.execute("DELETE FROM coord_clusters WHERE investigation_id=?", (inv,))
    conn.execute("UPDATE investigations SET stats=json_remove(stats, '$.run.live') WHERE id=?", (inv,))
    set_progress(conn, inv, status="failed", stage="failed", error="Unable to allocate 528. MiB")
    conn.commit()
    rp = pipeline.resume_point(conn, inv)
    assert rp["from"] == "coordination" and rp["skip"] == ["narratives", "claims"]
    pipeline._run(inv, False, None, True)
    conn = connect()
    status = conn.execute("SELECT status FROM investigations WHERE id=?", (inv,)).fetchone()[0]
    assert status == "completed"
    assert ids("narratives") == narr and ids("claims") == cl          # kept, not recomputed
    assert len(ids("coord_clusters")) == n_clusters
    assert pipeline.resume_point(conn, inv) is None                  # completed -> nothing to resume
