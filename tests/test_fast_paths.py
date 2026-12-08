"""Fast paths: on-disk text vectors, Re-check keeping coordination/spread, Re-decide verdicts."""
import numpy as np


class _FakeEmbedder:
    def __init__(self):
        self.calls = []

    def status(self, refresh=False):
        return {"embedding_model": "fake-embed"}

    def embed(self, texts, batch=32, release=True):
        self.calls.append(list(texts))
        X = np.array([[len(t), 1.0, t.count("a")] for t in texts], dtype=np.float32)
        return X / np.linalg.norm(X, axis=1, keepdims=True)


def test_vectors_are_cached_and_only_new_texts_are_embedded():
    from socmint.analysis.vectors import text_vectors
    llm = _FakeEmbedder()
    X1, m1 = text_vectors(["alpha text", "beta words"], llm, cache_key="test_cache_1")
    X2, m2 = text_vectors(["alpha text", "beta words", "gamma new"], llm, cache_key="test_cache_1")
    assert m1 == m2 == "embeddings:fake-embed"
    assert llm.calls == [["alpha text", "beta words"], ["gamma new"]]
    assert np.allclose(X1, X2[:2])
    X3, _ = text_vectors(["beta words", "alpha text"], llm, cache_key="test_cache_1")
    assert len(llm.calls) == 2 and np.allclose(X3[0], X1[1])


def test_recheck_keeps_coordination_and_propagation_when_finished():
    """End to end on a fresh synthetic demo: Re-check redoes claims only; coordination/spread rows are kept."""
    from socmint import investigations, pipeline
    from socmint.db import connect, one
    inv = investigations.create_demo(use_llm=False)
    pipeline._run(inv, True)
    conn = connect()
    n_coord = conn.execute("SELECT count(*) FROM coord_clusters WHERE investigation_id=?", (inv,)).fetchone()[0]
    n_prop = conn.execute("SELECT count(*) FROM propagation_edges WHERE investigation_id=?", (inv,)).fetchone()[0]
    rp = pipeline.recheck_point(conn, inv)
    assert rp["skip"] == ["narratives", "coordination", "propagation"]
    pipeline._run(inv, False, recheck=True)
    row = one(conn, "SELECT status, error, analysis_meta FROM investigations WHERE id=?", (inv,))
    assert row["status"] == "completed", row["error"]
    assert conn.execute("SELECT count(*) FROM coord_clusters WHERE investigation_id=?", (inv,)).fetchone()[0] == n_coord
    assert conn.execute("SELECT count(*) FROM propagation_edges WHERE investigation_id=?", (inv,)).fetchone()[0] == n_prop
    assert conn.execute("SELECT count(*) FROM claims WHERE investigation_id=?", (inv,)).fetchone()[0] > 0
    meta = row["analysis_meta"] if isinstance(row["analysis_meta"], dict) else __import__("json").loads(row["analysis_meta"])
    assert meta["coordination"]["kept_from_previous_run"] and meta["propagation"]["kept_from_previous_run"]


def test_redecide_runs_without_ai(demo_investigation):
    from socmint.analysis.redecide import redecide
    from socmint.db import connect
    res = redecide(connect(), demo_investigation, write=False)
    assert res["claims"] > 0 and isinstance(res["changed"], list)
