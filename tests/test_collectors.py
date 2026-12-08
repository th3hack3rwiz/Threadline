"""Collectors against recorded-style API responses (no network)."""
from datetime import datetime, timezone

import pytest

from socmint import investigations
from socmint.collectors.http import ApiError
from socmint.db import connect, one, rows


def _inv(**opts):
    iid = investigations.create(name="t", topic={"keywords": ["saltmere"], "hashtags": ["water"]},
                                start_date="2026-10-12", end_date="2026-10-19", platforms=["youtube", "telegram"],
                                mode="live", options=opts)
    return one(connect(), "SELECT * FROM investigations WHERE id=?", (iid,))


def _video(vid, ch, when="2026-10-14T09:30:00Z"):
    return {"id": vid, "snippet": {"channelId": ch, "title": f"Video {vid}", "description": "Saltmere water story",
                                   "publishedAt": when, "thumbnails": {"high": {"url": "https://i.invalid/x.jpg"}}},
            "statistics": {"viewCount": "1000", "likeCount": "50", "commentCount": "3"},
            "contentDetails": {"duration": "PT5M"}}


def _comment(cid, author, text, replies=()):
    return {"snippet": {"topLevelComment": {"id": cid, "snippet": {
        "authorChannelId": {"value": author}, "authorDisplayName": author, "textDisplay": text,
        "publishedAt": "2026-10-14T10:00:00Z", "likeCount": 2}}, "totalReplyCount": len(replies)},
        "replies": {"comments": [{"id": f"{cid}.r{i}", "snippet": {"authorChannelId": {"value": a},
                                                                    "authorDisplayName": a, "textDisplay": t,
                                                                    "publishedAt": "2026-10-14T11:00:00Z"}}
                                 for i, (a, t) in enumerate(replies)]}}


class FakeHttp:
    def __init__(self, routes):
        self.routes, self.calls, self.cache_hits = routes, [], 0

    def get_json(self, url, params, use_cache=True):
        ep = url.rsplit("/", 1)[-1]
        self.calls.append((ep, {k: v for k, v in params.items() if k != "key"}))
        r = self.routes[ep]
        res = r(params) if callable(r) else r
        if isinstance(res, Exception):
            raise res
        return res, False

    def get_bytes(self, url):
        return None

    def close(self):
        pass


class Catalogue:
    """Fake YouTube search index: honours publishedAfter/Before, order=date|relevance and 50-result pages."""

    def __init__(self, videos):
        self.videos = sorted(videos, key=lambda v: v[1])          # (id, publishedAt)
        self.when = dict(videos)

    def search(self, p):
        hits = [v for v in self.videos if p["publishedAfter"] <= v[1] < p["publishedBefore"]]
        hits = sorted(hits, key=lambda v: v[1], reverse=True) if p["order"] == "date" else             sorted(hits, key=lambda v: sum(map(ord, v[0])) * 7919 % 997)
        off = int(p.get("pageToken") or 0)
        page = hits[off:off + 50]
        out = {"items": [{"id": {"videoId": v}, "snippet": {"publishedAt": t}} for v, t in page]}
        if off + 50 < len(hits):
            out["nextPageToken"] = str(off + 50)
        return out


def _yt_routes(cat=None):
    cat = cat or Catalogue([("v1", "2026-10-13T08:00:00Z"), ("v2", "2026-10-14T09:30:00Z"),
                            ("v3", "2026-10-18T10:00:00Z")])
    search = cat.search

    def videos(p):
        return {"items": [_video(v, "UCa" if v != "v3" else "UCb", cat.when.get(v, "2026-10-14T09:30:00Z"))
                          for v in p["id"].split(",")]}

    def channels(p):
        return {"items": [{"id": c, "snippet": {"title": f"Chan {c}", "publishedAt": "2026-09-01T00:00:00Z",
                                                 "thumbnails": {"default": {"url": "https://i.invalid/a.jpg"}}},
                           "statistics": {"subscriberCount": "10", "hiddenSubscriberCount": False}}
                          for c in p["id"].split(",")]}

    def threads(p):
        if p["videoId"] == "v2":
            return ApiError(403, "commentsDisabled", "disabled")
        return {"items": [_comment(f"{p['videoId']}c1", "UCx", "Fake news!", replies=[("UCy", "agreed")])]}

    return {"search": search, "videos": videos, "channels": channels, "commentThreads": threads, "comments": {"items": []}}


def test_youtube_collects_paginates_dedupes_and_handles_disabled_comments():
    from socmint.collectors.youtube import YouTubeCollector
    conn = connect()
    inv = _inv()
    col = YouTubeCollector(conn, inv, lambda p, m: None)
    col.http = FakeHttp(_yt_routes())
    stats = col.run()
    assert stats["videos"] == 3 and stats["comments"] == 2 and stats["replies"] == 2
    assert stats["comments_disabled"] == 1
    assert stats["discovery"]["earliest_found"] == "2026-10-13T08:00:00Z"
    assert stats["quota_units_used"] <= 2500
    items = rows(conn, "SELECT item_type, url, parent_item_id FROM items WHERE investigation_id=?", (inv["id"],))
    assert sum(i["item_type"] == "yt_video" for i in items) == 3
    assert all(i["url"] for i in items)
    assert all(i["parent_item_id"] for i in items if i["item_type"] != "yt_video")
    ch = one(conn, "SELECT created_at, created_at_source FROM accounts WHERE investigation_id=? AND external_id='UCa'", (inv["id"],))
    assert ch["created_at"] == "2026-09-01T00:00:00Z" and "publishedAt" in ch["created_at_source"]
    media = one(conn, "SELECT media FROM items WHERE investigation_id=? AND external_id='v1'", (inv["id"],))["media"]
    assert "metadata_only" in media["analysis_scope"]

    # re-collection: no duplicates, metrics refreshed, original text untouched
    col2 = YouTubeCollector(conn, inv, lambda p, m: None)
    col2.http = FakeHttp(_yt_routes())
    stats2 = col2.run()
    assert stats2["videos"] == 0 and stats2["comments"] == 0
    assert conn.execute("SELECT count(*) FROM items WHERE investigation_id=?", (inv["id"],)).fetchone()[0] == len(items)


def test_youtube_finds_first_occurrence_in_a_busy_window():
    """400 uploads spread over the week: earliest-first search must find the true first upload and cover
    the whole window, not only the most recent videos - within the default quota budget."""
    import random
    from datetime import datetime, timedelta, timezone

    from socmint.collectors.youtube import YouTubeCollector
    rng = random.Random(3)
    t0 = datetime(2026, 10, 11, 20, 0, tzinfo=timezone.utc)            # window start (Asia/Dubai midnight)
    vids = [(f"x{i:03d}", (t0 + timedelta(minutes=rng.randint(30, 8 * 24 * 60 - 30))).strftime("%Y-%m-%dT%H:%M:%SZ"))
            for i in range(400)]
    true_first = min(v[1] for v in vids)
    conn = connect()
    inv = _inv(youtube_max_videos=150)
    col = YouTubeCollector(conn, inv, lambda p, m: None)
    col.http = FakeHttp(_yt_routes(Catalogue(vids)))
    stats = col.run()
    d = stats["discovery"]
    assert d["earliest_found"] == true_first
    assert d["earliest_first"] > 0 and d["time_slices"] > 0
    got = sorted(r["published_at"] for r in rows(conn, "SELECT published_at FROM items WHERE investigation_id=? "
                                                       "AND item_type='yt_video'", (inv["id"],)))
    assert got[0] == true_first
    days = {g[:10] for g in got}
    assert len(days) >= 7                                   # spread across the window, not just the last day
    assert stats["quota_units_used"] <= 2500


def test_youtube_quota_budget_stops_gracefully():
    from socmint.collectors.youtube import YouTubeCollector
    conn = connect()
    inv = _inv(youtube_quota_budget=150)
    col = YouTubeCollector(conn, inv, lambda p, m: None)
    col.http = FakeHttp(_yt_routes())
    stats = col.run()
    assert stats["quota_units_used"] <= 150


# ------------------------------------------------------------------ Telegram
def test_telegram_message_storage_with_forward_header():
    from telethon import types

    from socmint.collectors.telegram import TelegramCollector

    class FakeClient:
        async def download_profile_photo(self, *a, **k):
            return None

    conn = connect()
    inv = _inv()
    col = TelegramCollector(conn, inv, lambda p, m: None)
    when = datetime(2026, 10, 14, 5, 12, tzinfo=timezone.utc)
    ch = types.Channel(id=111, title="Saltmere Truth", photo=types.ChatPhotoEmpty(), date=when, broadcast=True,
                       username="saltmere_truth", left=True, participants_count=4100)
    src = types.Channel(id=222, title="Origin", photo=types.ChatPhotoEmpty(), date=when, broadcast=True, username="origin")
    msg = types.Message(id=5, peer_id=types.PeerChannel(111), date=when, message="Do not drink the water #water",
                        views=900, forwards=12, replies=types.MessageReplies(replies=3, replies_pts=1),
                        fwd_from=types.MessageFwdHeader(date=when, from_id=types.PeerChannel(222), channel_post=77))
    import asyncio
    asyncio.run(col._store_message(FakeClient(), ch, msg))
    asyncio.run(col._store_message(FakeClient(), ch, msg))  # duplicate is ignored
    conn.commit()
    its = rows(conn, "SELECT * FROM items WHERE investigation_id=? AND platform='telegram'", (inv["id"],))
    assert len(its) == 1
    it = its[0]
    assert it["external_id"] == "111/5" and it["url"] == "https://t.me/saltmere_truth/5"
    assert it["views"] == 900 and it["forwards"] == 12 and it["reply_count"] == 3
    assert it["fwd_from"]["from_id"] == 222 and it["fwd_from"]["channel_post"] == 77
    acc = one(conn, "SELECT * FROM accounts WHERE id=?", (it["account_id"],))
    assert acc["kind"] == "tg_channel" and acc["created_at"].startswith("2026-10-14")  # non-member -> creation date
    assert src.id == 222


def test_session_encryption_roundtrip(tmp_path, monkeypatch):
    from telethon.crypto import AuthKey
    from telethon.sessions import SQLiteSession, StringSession

    from socmint.collectors import tg_session
    from socmint.config import Settings

    plain = tmp_path / "collector.session"
    s = SQLiteSession(str(plain)[:-8])
    s.set_dc(2, "149.154.167.51", 443)
    s.auth_key = AuthKey(b"\x01" * 256)
    s.save()
    s.close()
    fake = Settings(telegram_session_path=str(plain), session_encryption_key="unit-test-key",
                    telegram_api_id="1", telegram_api_hash="x" * 32)
    monkeypatch.setattr(tg_session, "settings", fake)
    enc = tg_session.encrypt_existing_session(delete_plain=True)
    assert enc.exists() and not plain.exists()
    assert b"149.154" not in enc.read_bytes()  # ciphertext, not plain session data
    client = tg_session.make_client()
    assert isinstance(client.session, StringSession) and client.session.dc_id == 2


def test_invalid_investigation_input():
    with pytest.raises(investigations.InvalidInput):
        investigations.create(name="x", topic={}, start_date="2026-01-01", end_date="2026-01-02",
                              platforms=["youtube"], mode="live")
    with pytest.raises(investigations.InvalidInput):
        investigations.create(name="x", topic={"keywords": ["a"]}, start_date="2026-02-01", end_date="2026-01-02",
                              platforms=["youtube"], mode="live")


def test_youtube_real_cache_client_does_not_lock_the_database():
    """Regression: 120 channels -> several channels.list batches while the collector holds uncommitted
    writes. The response cache must share the collector's connection (previously: 'database is locked')."""
    import json as _json

    import httpx

    from socmint.collectors.http import CachedClient
    from socmint.collectors.youtube import YouTubeCollector
    vids = [(f"z{i:03d}", f"2026-10-{12 + i % 7:02d}T{i % 24:02d}:00:00Z") for i in range(120)]
    cat = Catalogue(vids)
    chan = {v: f"UC{i:03d}" for i, (v, _) in enumerate(vids)}

    def handler(req: httpx.Request) -> httpx.Response:
        p = dict(req.url.params)
        ep = req.url.path.rsplit("/", 1)[-1]
        if ep == "search":
            body = cat.search(p)
        elif ep == "videos":
            body = {"items": [_video(v, chan[v], cat.when[v]) for v in p["id"].split(",")]}
        elif ep == "channels":
            body = {"items": [{"id": c, "snippet": {"title": c, "publishedAt": "2020-01-01T00:00:00Z"},
                               "statistics": {}} for c in p["id"].split(",")]}
        else:
            body = {"items": []}
        return httpx.Response(200, content=_json.dumps(body))

    conn = connect()
    inv = _inv(youtube_max_videos=120)
    col = YouTubeCollector(conn, inv, lambda p, m: None)
    col.http = CachedClient(conn=conn)
    col.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    stats = col.run()
    assert "error" not in stats and stats["videos"] == 120 and stats["channels"] >= 120
