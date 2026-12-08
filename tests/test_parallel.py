"""Parallel claims step helpers and removal of off-topic narratives."""
import threading
import time

from socmint.db import connect, one
from socmint.parallel import LockedConn, pmap


def test_pmap_keeps_input_order_and_reports_progress():
    seen = []

    def slow(x):
        time.sleep(0.05 * (5 - x))          # later inputs finish first
        return x * 10
    assert pmap(slow, range(5), n_workers=4, on_done=seen.append) == [0, 10, 20, 30, 40]
    assert seen == [1, 2, 3, 4, 5]


def test_locked_conn_from_threads():
    conn = LockedConn(connect())
    conn.execute("CREATE TEMP TABLE t(x INTEGER)")

    def write(k):
        conn.execute("INSERT INTO t(x) VALUES (?)", (k,))
        return conn.execute("SELECT count(*) FROM t").fetchone()[0]
    pmap(write, range(40), n_workers=8)
    conn.commit()
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 40
    assert [r[0] for r in conn.execute("SELECT x FROM t ORDER BY x")][:3] == [0, 1, 2]


def test_off_topic_narrative_is_removed_from_results():
    from socmint import investigations, pipeline
    from socmint.analysis.claims import remove_off_topic
    from socmint.analysis.corpus import Corpus

    inv_id = investigations.create_demo(use_llm=False)
    pipeline._run(inv_id, True)
    conn = connect()
    inv = one(conn, "SELECT * FROM investigations WHERE id=?", (inv_id,))
    nar = one(conn, "SELECT id, title, representative_ids, size FROM narratives WHERE investigation_id=? "
                    "ORDER BY size LIMIT 1", (inv_id,))
    members = [r[0] for r in conn.execute("SELECT item_id FROM narrative_items WHERE narrative_id=?", (nar["id"],))]
    corpus = Corpus.load(conn, inv, None)
    out = remove_off_topic(conn, corpus, {nar["id"]: "crypto price list"}, [nar])
    assert out[nar["id"]]["posts"] == len(members) and out[nar["id"]]["reason"] == "crypto price list"
    assert conn.execute("SELECT count(*) FROM narratives WHERE id=?", (nar["id"],)).fetchone()[0] == 0
    flags = {r[0] for r in conn.execute(f"SELECT quality_flag FROM items WHERE id IN ({','.join('?' * len(members))})",
                                        members)}
    assert flags == {"off_topic"}
    assert not any(m in corpus.texts for m in members) and set(members) <= corpus.dropped


def test_hashtag_carried_share_separates_hijack_from_discussion():
    from socmint.analysis.claims import hashtag_carried_share
    from socmint.analysis.corpus import Corpus
    conn = connect()
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS narrative_items_t(x)")
    c = Corpus.__new__(Corpus)
    c.inv = {"topic": {"entities": ["Artex"], "hashtags": ["Artex"], "keywords": []}}
    c.texts = {}
    c.all_texts = {1: "BTC 97,120 USD ETH 3,100 USD #PUNDIX #ARTEX", 2: "DOGE 0.04 USD #ARTEX #NEROXAI",
                   3: "governments hack everyone anyway", 4: "Artex AI is noisy and easy to detect"}

    class FakeConn:
        def __init__(self, ids):
            self.ids = ids

        def execute(self, *a):
            return [(i,) for i in self.ids]
    assert hashtag_carried_share(FakeConn([1, 2]), 1, c) == 1.0
    assert hashtag_carried_share(FakeConn([3, 4]), 2, c) == 0.0
