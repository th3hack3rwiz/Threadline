"""Changing an investigation's date range, and the per-run log."""
import pytest

from socmint import investigations
from socmint.db import connect, log, set_progress
from socmint.queries import run_log
from socmint.store import upsert_account, upsert_item


@pytest.fixture()
def live_inv():
    inv = investigations.create(name="dates test", topic={"terms": ["Example Corp"]}, start_date="2026-11-20",
                                end_date="2026-11-30", platforms=["youtube"], mode="live")
    conn = connect()
    acc = upsert_account(conn, inv, "youtube", "chan1", display_name="Channel")
    other = upsert_account(conn, inv, "youtube", "viewer", display_name="Viewer")
    # video inside the narrowed range, with a comment published AFTER the range (it belongs to the video)
    v_in, _ = upsert_item(conn, inv, "youtube", "yt_video", "v1", text="Example Corp news", published_at="2026-11-27T10:00:00Z",
                          account_id=acc)
    upsert_item(conn, inv, "youtube", "yt_comment", "c1", text="comment", published_at="2026-12-05T10:00:00Z",
                account_id=other, parent_item_id=v_in)
    # video outside the narrowed range, with a comment and a reply to that comment
    v_out, _ = upsert_item(conn, inv, "youtube", "yt_video", "v2", text="Example Corp older", published_at="2026-11-21T10:00:00Z",
                           account_id=acc)
    c2, _ = upsert_item(conn, inv, "youtube", "yt_comment", "c2", text="comment", published_at="2026-11-26T10:00:00Z",
                        account_id=other, parent_item_id=v_out)
    upsert_item(conn, inv, "youtube", "yt_reply", "r2", text="reply", published_at="2026-11-27T10:00:00Z",
                account_id=other, parent_item_id=c2)
    conn.commit()
    conn.close()
    return inv


def test_preview_and_narrow(live_inv):
    p = investigations.change_dates(live_inv, "2026-11-25", "2026-11-30")
    assert p["changed"] and not p["widens"]
    assert p["outside"] == 3 and p["outside_top"] == 1          # video v2 + its comment + reply; c1 stays with v1
    conn = connect()
    assert conn.execute("SELECT count(*) FROM items WHERE investigation_id=?", (live_inv,)).fetchone()[0] == 5
    investigations.change_dates(live_inv, "2026-11-25", "2026-11-30", apply=True)
    ids = {r[0] for r in conn.execute("SELECT external_id FROM items WHERE investigation_id=?", (live_inv,))}
    assert ids == {"v1", "c1"}
    assert conn.execute("SELECT start_date FROM investigations WHERE id=?", (live_inv,)).fetchone()[0] == "2026-11-25"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_widen_needs_recollect(live_inv):
    p = investigations.change_dates(live_inv, "2026-11-10", "2026-11-30")
    assert p["widens"] and p["outside"] == 0


def test_invalid_dates(live_inv):
    with pytest.raises(investigations.InvalidInput):
        investigations.change_dates(live_inv, "2026-11-30", "2026-11-01")


def test_run_log_starts_fresh_and_records_steps(live_inv):
    conn = connect()
    log(conn, live_inv, "old run message")
    start = conn.execute("SELECT max(id) FROM collection_log").fetchone()[0]
    conn.execute("UPDATE investigations SET stats=json_set(coalesce(stats,'{}'), '$.run', json(?)) WHERE id=?",
                 ('{"log_from": %d}' % start, live_inv))
    conn.commit()
    set_progress(conn, live_inv, stage="Building narratives")
    set_progress(conn, live_inv, stage="Building narratives")             # same text: logged once
    set_progress(conn, live_inv, stage="Checking claim 1/60")
    set_progress(conn, live_inv, stage="Checking claim 2/60")             # same kind within 4 s: skipped
    log_rows = run_log(conn, live_inv)
    msgs = [r["message"] for r in log_rows if not r.get("earlier")]
    assert msgs == ["Checking claim 1/60", "Building narratives"]
    assert "old run message" in [r["message"] for r in log_rows if r.get("earlier")]   # kept, below a divider
    assert not any(r.get("earlier") for r in log_rows[:2])
    set_progress(conn, live_inv, stage="Detecting coordination")         # new kind: the skipped final count first
    msgs = [r["message"] for r in run_log(conn, live_inv)]
    assert msgs[:3] == ["Detecting coordination", "Checking claim 2/60", "Checking claim 1/60"]


def test_log_keeps_history_until_a_clean_run(live_inv):
    from socmint.pipeline import log_start
    conn = connect()
    log(conn, live_inv, "collection started")
    first = conn.execute("SELECT max(id) FROM collection_log").fetchone()[0] - 1
    conn.execute("UPDATE investigations SET status='failed', stats=json_set(coalesce(stats,'{}'), '$.run', json(?)) "
                 "WHERE id=?", ('{"log_from": %d}' % first, live_inv))
    log(conn, live_inv, "Failed: out of memory", "error")
    conn.commit()
    assert log_start(conn, live_inv) == first                  # failed run: next run keeps its whole log
    conn.execute("UPDATE investigations SET status='completed' WHERE id=?", (live_inv,))
    conn.commit()
    assert log_start(conn, live_inv) == first                  # completed, but an error was logged: keep
    conn.execute("UPDATE investigations SET stats=json_set(stats, '$.run.log_from', ?) WHERE id=?",
                 (conn.execute("SELECT max(id) FROM collection_log").fetchone()[0], live_inv))
    conn.commit()
    newest = conn.execute("SELECT max(id) FROM collection_log").fetchone()[0]
    assert log_start(conn, live_inv) == newest                 # clean completed run: start afresh
