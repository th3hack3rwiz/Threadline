"""Telegram earliest-first channel search, derived hashtags, adaptive narratives and LLM grouping validation."""
import asyncio
from datetime import datetime, timedelta, timezone

from telethon import types

from socmint import investigations
from socmint.collectors.telegram import TelegramCollector, _derived_hashtags
from socmint.db import connect, one, rows


def test_derived_hashtags():
    assert _derived_hashtags(["Dubai Metro", "#Already", "port strike", "x"]) == ["#DubaiMetro", "#PortStrike"]


class FakeTgClient:
    """messages.search with Telegram semantics: matches in [min_date, max_date], newest first, offset_id paging,
    add_offset skipping, total count."""

    def __init__(self, messages):
        self.messages = messages

    async def download_profile_photo(self, *a, **k):
        return None

    async def __call__(self, req):
        ms = sorted((m for m in self.messages if req.q.lower() in m.message.lower()
                     and req.min_date <= m.date <= req.max_date), key=lambda m: m.date, reverse=True)
        count = len(ms)
        if req.offset_id:
            ms = [m for m in ms if m.id < req.offset_id]
        ms = ms[req.add_offset:req.add_offset + req.limit]
        return types.messages.ChannelMessages(pts=0, count=count, messages=ms, chats=[], users=[], topics=[])


def test_telegram_channel_search_is_earliest_first():
    iid = investigations.create(name="t", topic={"keywords": ["metro"]}, start_date="2026-10-12",
                                end_date="2026-10-19", platforms=["telegram"], mode="live",
                                options={"telegram_messages_per_query": 20})
    inv = one(connect(), "SELECT * FROM investigations WHERE id=?", (iid,))
    t0 = datetime(2026, 10, 11, 20, 0, tzinfo=timezone.utc)
    when = t0 - timedelta(days=30)
    ch = types.Channel(id=999, title="Busy", photo=types.ChatPhotoEmpty(), date=when, broadcast=True, username="busy")
    # 200 matching messages across the week + some before the window
    msgs = [types.Message(id=i, peer_id=types.PeerChannel(999), date=t0 + timedelta(minutes=50 * i - 600),
                          message=f"metro update {i}") for i in range(200)]
    col = TelegramCollector(connect(), inv, lambda p, m: None)
    asyncio.run(col._collect_channel(FakeTgClient(msgs), ch, ["metro"], t0, t0 + timedelta(days=8)))
    col.conn.commit()
    got = sorted(r["published_at"] for r in rows(col.conn, "SELECT published_at FROM items WHERE investigation_id=?", (iid,)))
    first_in_window = min(m.date for m in msgs if m.date >= t0).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert got[0] == first_in_window                    # first occurrence captured despite the 20-message limit
    assert got[-1] > "2026-10-17"                       # newest pass covers the end of the window too


def test_small_collections_form_single_item_narratives():
    from socmint.analysis.narratives import adaptive_min_size
    assert adaptive_min_size(11) == 1 and adaptive_min_size(100) == 2 and adaptive_min_size(1000) == 3 and adaptive_min_size(3766) == 8


class FakeLLM:
    provider = "fake"
    model_name = "fake"

    def __init__(self, grouping):
        self.grouping = grouping

    def structured(self, task, system, user, schema, max_tokens=0):
        if task == "narrative_grouping":
            return schema.model_validate(self.grouping)
        return None

    def embed(self, texts, **k):
        return None


def _corpus_with(texts):
    from socmint.analysis.corpus import Corpus
    from socmint.store import upsert_item
    iid = investigations.create(name="g", topic={"keywords": ["x"]}, start_date="2026-10-12", end_date="2026-10-19",
                                platforms=["youtube"], mode="live")
    conn = connect()
    for k, t in enumerate(texts):
        upsert_item(conn, iid, "youtube", "yt_video", f"v{k}", text=t, published_at=f"2026-10-1{k % 7 + 2}T10:00:00Z")
    conn.commit()
    return Corpus.load(conn, one(conn, "SELECT * FROM investigations WHERE id=?", (iid,)), None)


def test_llm_grouping_is_validated():
    from socmint.analysis.narratives import llm_group
    c = _corpus_with(["Metro line closed for repairs this weekend", "Weekend metro closure for repairs announced",
                      "Beautiful sunset from the train window tonight", "Random unrelated cooking recipe video"])
    g = {"storylines": [{"title": "Closure", "post_numbers": [1, 2, 2, 99]},      # duplicate + out of range
                        {"title": "Sunset", "post_numbers": [3]},                 # single-post storyline
                        {"title": "Dup", "post_numbers": [1]}]}                   # already used -> dropped
    assign = llm_group(c, FakeLLM(g), "metro")
    by_text = {c.texts[i][:10]: k for i, k in assign.items()}
    assert len(set(assign.values())) == 2
    assert by_text["Metro line"] == by_text["Weekend me"] != by_text["Beautiful "]
    assert "Random unr" not in by_text                                            # left unassigned
    assert llm_group(c, FakeLLM({"storylines": [{"title": "x", "post_numbers": [42]}]}), "metro") is None
