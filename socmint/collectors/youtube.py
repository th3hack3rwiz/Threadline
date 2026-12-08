"""YouTube Data API v3 collector (API key; public data only).

Collected: videos (title, description, timestamps, thumbnails, statistics), channel metadata
(including channel creation date from snippet.publishedAt), comments and replies.
NOT collected: video/audio content or transcripts. captions.download requires OAuth by the
video owner, so this platform analyses metadata and comments only and says so in the UI.

Quota (default 10,000 units/day per project): search.list = 100 units/page; videos.list,
channels.list, commentThreads.list, comments.list = 1 unit each. A per-investigation budget
stops collection before the daily quota is exhausted.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Callable

from .. import media
from ..config import settings
from ..db import log
from ..store import upsert_account, upsert_item
from . import inv_window, iso_z, search_terms
from .http import ApiError, CachedClient, QuotaExceeded

API = "https://www.googleapis.com/youtube/v3"
COST = {"search": 100, "videos": 1, "channels": 1, "commentThreads": 1, "comments": 1}


class Budget:
    def __init__(self, units: int):
        self.limit, self.used = units, 0

    def spend(self, endpoint: str, cached: bool) -> None:
        if not cached:
            self.used += COST[endpoint]

    def can(self, endpoint: str) -> bool:
        return self.used + COST[endpoint] <= self.limit


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


class YouTubeCollector:
    def __init__(self, conn: sqlite3.Connection, investigation: dict, progress: Callable[[float, str], None]):
        self.conn, self.inv, self.progress = conn, investigation, progress
        opts = investigation.get("options") or {}
        self.max_videos = int(opts.get("youtube_max_videos", 150))
        self.found: dict[str, dict] = {}
        self._phase = "relevance"
        self.max_comment_pages = int(opts.get("youtube_comment_pages", 1))
        self.budget = Budget(int(opts.get("youtube_quota_budget", 2500)))
        self.http = CachedClient(ttl_hours=6, conn=conn)
        self.stats = {"videos": 0, "comments": 0, "replies": 0, "channels": 0, "quota_units_used": 0,
                      "cache_hits": 0, "comments_disabled": 0, "errors": 0}

    def _log(self, msg: str, level: str = "info") -> None:
        log(self.conn, self.inv["id"], msg, level, "youtube")

    def _get(self, endpoint: str, params: dict) -> dict | None:
        if not self.budget.can(endpoint):
            raise QuotaExceeded(f"investigation quota budget of {self.budget.limit} units reached")
        data, cached = self.http.get_json(f"{API}/{endpoint}", {**params, "key": settings.youtube_api_key})
        self.budget.spend(endpoint, cached)
        return data

    def run(self) -> dict:
        try:
            self._run()
        except QuotaExceeded as e:
            self._log(f"Stopped early: {e}. Data collected so far is kept.", "warning")
            self.stats["stopped_reason"] = str(e)
        finally:
            self.stats["quota_units_used"] = self.budget.used
            self.stats["cache_hits"] = self.http.cache_hits
            self.http.close()
        return self.stats

    def _run(self) -> None:
        inv_id = self.inv["id"]
        start, end = inv_window(self.inv)
        terms = search_terms(self.inv["topic"])
        if not terms:
            self._log("No search terms configured.", "warning")
            return
        # YouTube search supports OR with '|'; quote multi-word phrases.
        q = " | ".join(f'"{t}"' if " " in t else t for t in terms)
        self._log(f"search.list q={q!r} {iso_z(start)} .. {iso_z(end)}")
        video_ids = self._discover(q, start, end)
        self._log(f"{len(video_ids)} candidate videos")

        # Video details (1 unit per 50 ids)
        videos: list[dict] = []
        for i in range(0, len(video_ids), 50):
            data = self._get("videos", {"part": "snippet,statistics,contentDetails,status",
                                        "id": ",".join(video_ids[i:i + 50]), "maxResults": 50})
            videos += data.get("items", [])

        channel_ids = sorted({v["snippet"]["channelId"] for v in videos})
        channel_rows = self._channels(channel_ids, kind="yt_channel")
        self.progress(0.3, f"YouTube: {len(videos)} videos, {len(channel_ids)} channels")

        video_item: dict[str, int] = {}
        for v in videos:
            sn, st = v["snippet"], v.get("statistics", {})
            acc = channel_rows.get(sn["channelId"])
            thumbs = sn.get("thumbnails", {})
            thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
            item_id, inserted = upsert_item(
                self.conn, inv_id, "youtube", "yt_video", v["id"],
                title=sn.get("title"), text=sn.get("description", ""), published_at=sn["publishedAt"],
                account_id=acc, container_id=acc, url=f"https://www.youtube.com/watch?v={v['id']}",
                views=_int(st.get("viewCount")), likes=_int(st.get("likeCount")),
                comment_count=_int(st.get("commentCount")),
                media={"type": "video", "duration": v.get("contentDetails", {}).get("duration"),
                       "thumbnail": thumb, "tags": sn.get("tags", [])[:30],
                       "default_language": sn.get("defaultLanguage") or sn.get("defaultAudioLanguage"),
                       "analysis_scope": "metadata_only (title, description, statistics, comments; no transcript or video content)"},
                raw={"snippet": {k: sn.get(k) for k in ("channelTitle", "categoryId", "liveBroadcastContent")},
                     "statistics": st, "discovered_by": self.found.get(v["id"], {}).get("phase")},
            )
            video_item[v["id"]] = item_id
            self.stats["videos"] += inserted
        self.conn.commit()

        # Comments + replies
        commenter_ids: set[str] = set()
        for n, (vid, item_id) in enumerate(video_item.items()):
            try:
                self._comments(vid, item_id, channel_rows, commenter_ids)
            except ApiError as e:
                if e.reason == "commentsDisabled":
                    self.stats["comments_disabled"] += 1
                else:
                    self.stats["errors"] += 1
                    self._log(f"comments for {vid}: {e}", "warning")
            self.conn.commit()
            self.progress(0.3 + 0.6 * (n + 1) / max(1, len(video_item)),
                          f"YouTube: comments for {n + 1}/{len(video_item)} videos")

        # Commenter channel metadata (creation dates + avatars for coordination analysis), 1 unit / 50
        self._channels(sorted(commenter_ids)[:1000], kind="yt_commenter")
        self.conn.commit()

    # ------------------------------------------------------------------ discovery
    def _search(self, q: str, s: datetime, e: datetime, order: str, page_token: str | None = None) -> dict:
        params = {"part": "snippet", "type": "video", "q": q, "maxResults": 50, "order": order,
                  "publishedAfter": iso_z(s), "publishedBefore": iso_z(e)}
        if page_token:
            params["pageToken"] = page_token
        data = self._get("search", params)
        for it in data.get("items", []):
            vid = it.get("id", {}).get("videoId")
            if vid and vid not in self.found:
                self.found[vid] = {"published": (it.get("snippet") or {}).get("publishedAt"), "phase": self._phase}
        return data

    def _earliest(self, q: str, s: datetime, e: datetime, depth: int = 0) -> bool:
        """Earliest-first discovery: search [s, e) newest-first; if the slice has more than one page of results,
        split it and search the EARLIER half first. A slice that fits in one page is complete, so its oldest
        result is the earliest upload the search index returns for that slice. Returns True if anything was found."""
        if not self.budget.can("search") or self.budget.used >= self.discovery_budget:
            return False
        data = self._search(q, s, e, "date")
        n = len(data.get("items", []))
        if n == 0:
            return False
        if not data.get("nextPageToken"):
            return True                                   # complete slice
        if e - s <= timedelta(hours=1) or depth >= 12:     # dense hour: page back towards the oldest
            tok = data.get("nextPageToken")
            for _ in range(4):
                if not tok or not self.budget.can("search"):
                    break
                tok = self._search(q, s, e, "date", tok).get("nextPageToken")
            return True
        mid = s + (e - s) / 2
        if self._earliest(q, s, mid, depth + 1):
            return True
        return self._earliest(q, mid, e, depth + 1)

    def _discover(self, q: str, start: datetime, end: datetime) -> list[str]:
        self.found: dict[str, dict] = {}
        # Phase 1: first occurrence (earliest uploads in the window)
        self._phase = "earliest-first"
        self.discovery_budget = int(self.budget.limit * 0.45)
        self._earliest(q, start, end)
        # Phase 1b: verification walk-back. YouTube search is approximate (a slice can come back short with no
        # next page although more videos exist), so keep asking for anything published BEFORE our earliest
        # find until the search returns nothing.
        self._phase = "earliest-first"
        walk = 0
        while self.budget.can("search") and self.budget.used + 100 <= self.budget.limit * 0.6 and walk < 8:
            dated = [v["published"] for v in self.found.values() if v["published"]]
            if not dated:
                break
            first = datetime.fromisoformat(min(dated).replace("Z", "+00:00"))
            before = len(self.found)
            data = self._search(q, start, first, "date")
            walk += 1
            if not data.get("items") or len(self.found) == before:
                self.stats["first_occurrence_verified"] = True
                break
        else:
            self.stats["first_occurrence_verified"] = False
        n1 = len(self.found)
        # Phase 2: coverage across the window (one relevance search per time slice)
        self._phase = "time-slice"
        days = max(1, (end - start).days)
        slices = min(10, days, max(0, (self.budget.limit * 3 // 4 - self.budget.used) // 100))
        for k in range(slices):
            s = start + (end - start) * k / slices
            e = start + (end - start) * (k + 1) / slices
            if not self.budget.can("search"):
                break
            self._search(q, s, e, "relevance")
            self.progress(0.05 + 0.1 * (k + 1) / max(1, slices), f"YouTube: {len(self.found)} videos found")
        n2 = len(self.found) - n1
        # Phase 3: most relevant across the whole window, until max_videos
        self._phase = "relevance"
        tok = None
        while len(self.found) < self.max_videos and self.budget.can("search") and \
                self.budget.used + 100 <= self.budget.limit * 0.9:
            data = self._search(q, start, end, "relevance", tok)
            tok = data.get("nextPageToken")
            if not tok:
                break
        n3 = len(self.found) - n1 - n2
        dated = sorted((v["published"], k) for k, v in self.found.items() if v["published"])
        self.stats["discovery"] = {"earliest_first": n1, "time_slices": n2, "relevance": n3,
                                   "first_occurrence_verified": self.stats.pop("first_occurrence_verified", False),
                                   "earliest_found": dated[0][0] if dated else None,
                                   "latest_found": dated[-1][0] if dated else None}
        self._log(f"Discovery: {n1} via earliest-first search, {n2} via {slices} time slices, {n3} via relevance; "
                  f"earliest upload found {dated[0][0] if dated else 'n/a'}")
        return self._select(start, end, max(1, slices))

    def _select(self, start: datetime, end: datetime, slices: int) -> list[str]:
        """Keep the earliest uploads (first occurrence), then fill round-robin across time slices so the
        whole window is represented; within a slice, discovery order (search ranking) is kept."""
        if len(self.found) <= self.max_videos:
            return list(self.found)
        dated = sorted((v["published"] or "9999", k) for k, v in self.found.items())
        keep = [k for _, k in dated[: max(5, self.max_videos // 5)]]
        span = (end - start) / slices
        buckets: list[list[str]] = [[] for _ in range(slices)]
        for k, v in self.found.items():
            if k in keep or not v["published"]:
                continue
            ts = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
            buckets[min(slices - 1, max(0, int((ts - start) / span)))].append(k)
        while len(keep) < self.max_videos and any(buckets):
            for b in buckets:
                if b and len(keep) < self.max_videos:
                    keep.append(b.pop(0))
        return keep

    def _channels(self, ids: list[str], kind: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for i in range(0, len(ids), 50):
            if not self.budget.can("channels"):
                break
            data = self._get("channels", {"part": "snippet,statistics", "id": ",".join(ids[i:i + 50]),
                                          "maxResults": 50})
            for c in data.get("items", []):
                sn, st = c["snippet"], c.get("statistics", {})
                avatar = (sn.get("thumbnails", {}).get("default") or {}).get("url")
                ahash = None
                if avatar:
                    b = self.http.get_bytes(avatar)
                    ahash = media.dhash(b) if b else None
                existing_kind = self.conn.execute(
                    "SELECT kind FROM accounts WHERE investigation_id=? AND platform='youtube' AND external_id=?",
                    (self.inv["id"], c["id"])).fetchone()
                out[c["id"]] = upsert_account(
                    self.conn, self.inv["id"], "youtube", c["id"],
                    kind="yt_channel" if (existing_kind and existing_kind["kind"] == "yt_channel") else kind,
                    handle=sn.get("customUrl"), display_name=sn.get("title"),
                    url=f"https://www.youtube.com/channel/{c['id']}", description=(sn.get("description") or "")[:2000],
                    created_at=sn.get("publishedAt"), created_at_source="YouTube channels.list snippet.publishedAt",
                    followers=None if st.get("hiddenSubscriberCount") else _int(st.get("subscriberCount")),
                    avatar_url=avatar, avatar_hash=ahash,
                    metadata={"country": sn.get("country"), "video_count": _int(st.get("videoCount")),
                              "view_count": _int(st.get("viewCount"))},
                )
                self.stats["channels"] += 1
        return out

    def _commenter(self, sn: dict) -> int | None:
        cid = (sn.get("authorChannelId") or {}).get("value")
        if not cid:
            return None
        return upsert_account(self.conn, self.inv["id"], "youtube", cid, kind="yt_commenter",
                              display_name=sn.get("authorDisplayName"), url=sn.get("authorChannelUrl"),
                              avatar_url=sn.get("authorProfileImageUrl"))

    def _comments(self, vid: str, video_item_id: int, channel_rows: dict, commenter_ids: set[str]) -> None:
        inv_id = self.inv["id"]
        video_acc = self.conn.execute("SELECT container_id FROM items WHERE id=?", (video_item_id,)).fetchone()[0]
        page_token = None
        for _ in range(self.max_comment_pages):
            params = {"part": "snippet,replies", "videoId": vid, "maxResults": 100, "textFormat": "plainText",
                      "order": "time"}
            if page_token:
                params["pageToken"] = page_token
            data = self._get("commentThreads", params)
            for th in data.get("items", []):
                top = th["snippet"]["topLevelComment"]
                sn = top["snippet"]
                acc = self._commenter(sn)
                if (sn.get("authorChannelId") or {}).get("value"):
                    commenter_ids.add(sn["authorChannelId"]["value"])
                cid, ins = upsert_item(
                    self.conn, inv_id, "youtube", "yt_comment", top["id"], text=sn.get("textDisplay", ""),
                    published_at=sn["publishedAt"], account_id=acc, container_id=video_acc,
                    parent_item_id=video_item_id, url=f"https://www.youtube.com/watch?v={vid}&lc={top['id']}",
                    likes=_int(sn.get("likeCount")), reply_count=_int(th["snippet"].get("totalReplyCount")),
                )
                self.stats["comments"] += ins
                replies = th.get("replies", {}).get("comments", [])
                total = th["snippet"].get("totalReplyCount", 0)
                if total > len(replies) and self.budget.can("comments"):
                    try:
                        replies = self._get("comments", {"part": "snippet", "parentId": top["id"], "maxResults": 100,
                                                         "textFormat": "plainText"}).get("items", replies)
                    except ApiError:
                        pass
                for rp in replies:
                    rs = rp["snippet"]
                    racc = self._commenter(rs)
                    if (rs.get("authorChannelId") or {}).get("value"):
                        commenter_ids.add(rs["authorChannelId"]["value"])
                    _, rins = upsert_item(
                        self.conn, inv_id, "youtube", "yt_reply", rp["id"], text=rs.get("textDisplay", ""),
                        published_at=rs["publishedAt"], account_id=racc, container_id=video_acc,
                        parent_item_id=cid, url=f"https://www.youtube.com/watch?v={vid}&lc={rp['id']}",
                        likes=_int(rs.get("likeCount")),
                    )
                    self.stats["replies"] += rins
            page_token = data.get("nextPageToken")
            if not page_token:
                break
