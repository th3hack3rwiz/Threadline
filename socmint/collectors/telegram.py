"""Telegram collector over the MTProto Client API (Telethon), public content only.

Discovery strategies (each logged; failures don't stop the others):
  1. Seed channels the analyst lists (usernames or t.me links).
  2. contacts.search for each term -> public channels / supergroups whose name matches.
  3. channels.searchPosts for hashtags (free) and, only while Telegram reports free quota
     remaining, for keywords. Paid (Stars) searches are never authorised.
Then for every discovered public channel/group: messages.search per term within the date range.

Collected: text/captions, timestamps, channel/group metadata, sender ids (groups), views,
forwards, reply counts, reactions total, media METADATA (type/mime/size/duration; no download),
forward headers (origin channel, original message id/date), t.me source links.
Account creation dates are not exposed by Telegram for users. For channels the collector is NOT
a member of, Channel.date is the creation date and is recorded as such.
"""
from __future__ import annotations

import asyncio
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Callable

from telethon import errors, functions, types, utils

from .. import media, textutil
from ..db import log
from ..store import upsert_account, upsert_item
from . import inv_window, iso_z, search_terms
from ..analysis.quality import template_key
from .tg_session import make_client


def _channel_url(ch) -> str | None:
    un = getattr(ch, "username", None) or next(
        (u.username for u in (getattr(ch, "usernames", None) or []) if getattr(u, "active", False)), None)
    return f"https://t.me/{un}" if un else None


def _reactions_total(msg) -> int | None:
    r = getattr(msg, "reactions", None)
    if not r or not getattr(r, "results", None):
        return None
    return sum(x.count for x in r.results)


def _media_meta(msg) -> dict | None:
    m = msg.media
    if not m:
        return None
    meta: dict = {"type": type(m).__name__.replace("MessageMedia", "").lower()}
    doc = getattr(m, "document", None)
    if isinstance(doc, types.Document):
        meta.update(mime=doc.mime_type, size=doc.size)
        for a in doc.attributes:
            if isinstance(a, types.DocumentAttributeVideo):
                meta.update(kind="video", duration=a.duration, w=a.w, h=a.h)
            elif isinstance(a, types.DocumentAttributeAudio):
                meta.update(kind="audio", duration=a.duration)
            elif isinstance(a, types.DocumentAttributeFilename):
                meta["filename"] = a.file_name
    if isinstance(m, types.MessageMediaPhoto):
        meta["kind"] = "photo"
    if isinstance(m, types.MessageMediaWebPage) and isinstance(m.webpage, types.WebPage):
        meta.update(kind="link_preview", url=m.webpage.url, site=m.webpage.site_name, title=m.webpage.title)
    meta["analysis_scope"] = "metadata_only (media content not downloaded or analysed)"
    return meta


class TelegramCollector:
    def __init__(self, conn: sqlite3.Connection, investigation: dict, progress: Callable[[float, str], None]):
        self.conn, self.inv, self.progress = conn, investigation, progress
        opts = investigation.get("options") or {}
        self.seeds = [s.strip() for s in opts.get("telegram_channels", []) if s and s.strip()]
        self.max_channels = int(opts.get("telegram_max_channels", 25))
        self.per_query_limit = int(opts.get("telegram_messages_per_query", 300))
        self.max_post_pages = int(opts.get("telegram_post_search_pages", 20))
        self.max_snowball = int(opts.get("telegram_snowball_channels", 10))
        self.max_context_channels = int(opts.get("telegram_context_channels", 40))
        self.max_similar_channels = int(opts.get("telegram_similar_channels", 30))
        self.use_llm = bool(opts.get("use_llm", True))
        self.premium = False
        self.keyword_searches = 0          # free daily global keyword searches used
        self.quota_exhausted = False
        self.keyword_refused = False
        self.channel_hits: dict[int, int] = {}   # channel -> posts matched by in-channel search
        # hashtag floods (bot farms posting one template): page deep, keep only the first copies of a template
        self.max_hashtag_pages = int(opts.get("telegram_hashtag_pages", 100))
        self.template_seen: Counter = Counter()
        self.flood_skipped = 0
        self._post_channels: dict[int, tuple[object, str, set]] = {}   # channel -> (entity, how, template keys)
        self.channels: dict[int, object] = {}
        self.discovered_by: dict[int, str] = {}
        self._snowball_queue: list[tuple[str, object]] = []
        self._snowball_seen: set = set()
        self.stats = {"channels": 0, "messages": 0, "forward_sources": 0, "strategies": {}, "errors": 0}
        self._account_cache: dict[int, int] = {}

    def _log(self, msg: str, level: str = "info") -> None:
        log(self.conn, self.inv["id"], msg, level, "telegram")

    def _queue_snowball(self, kind: str, key, ref) -> None:
        if key in self._snowball_seen or (isinstance(key, int) and key in self.channels):
            return
        self._snowball_seen.add(key)
        self._snowball_queue.append((kind, ref))

    def run(self) -> dict:
        asyncio.run(self._run())
        return self.stats

    async def _run(self) -> None:
        client = make_client()
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise RuntimeError("Telegram session is not logged in. Run: uv run socmint telegram-login")
            me = await client.get_me()
            self.premium = bool(getattr(me, "premium", False))
            start, end = inv_window(self.inv)
            terms = search_terms(self.inv["topic"])
            # inside each channel: the terms plus distinctive words of names ('Artex AI' -> also 'Artex')
            channel_terms = list(dict.fromkeys(terms + _distinctive_words(terms)))
            S = self.stats["strategies"]

            # 1. Seeds supplied by the analyst
            for s in self.seeds:
                ref = s.split("t.me/")[-1].strip("/@ ").split("/")[0]
                try:
                    ent = await client.get_entity(ref)
                    if isinstance(ent, types.Channel):
                        self._add_channel(ent, "seed")
                except (ValueError, errors.RPCError) as e:
                    self._log(f"seed {s!r} not resolvable: {e}", "warning")
            S["seed_channels"] = len(self.channels)

            # 2. Global public-post search: hashtags (free for every account) plus hashtags derived from the
            #    keywords (e.g. "Dubai Metro" -> #DubaiMetro). Global KEYWORD search requires Telegram Premium.
            tags = [t for t in terms if t.startswith("#")]
            derived = [h for h in _derived_hashtags(terms) if h.lower() not in {t.lower() for t in tags}]
            if derived:
                self._log(f"Hashtags derived from keywords for global post search: {', '.join(derived)}")
            hits = 0
            for t in tags + derived:
                try:
                    hits += await self._search_posts(client, t, start, end)
                except errors.RPCError as e:
                    self._log(f"hashtag search {t!r}: {type(e).__name__}: {e}", "warning")
            S["global_hashtag_search_hits"] = hits
            # Global KEYWORD search: unlimited with Premium; without it Telegram grants a small FREE daily quota
            # (10 searches). _search_posts checks the quota before every request and never uses paid (Stars)
            # searches. Short names first (most specific), then the distinctive single words, then long phrases.
            kw_hits, kw_terms = 0, _keyword_search_order(terms)
            for t in kw_terms:
                try:
                    kw_hits += await self._search_posts(client, t, start, end)
                except errors.RPCError as e:
                    self._log(f"keyword post search {t!r}: {type(e).__name__}: {e}", "warning")
                if self.quota_exhausted:
                    break
            S["global_keyword_search_hits"] = "requires Premium" if self.keyword_refused and not kw_hits else kw_hits
            S["keyword_searches"] = self.keyword_searches
            if not self.premium and not self.keyword_refused:
                self._log(f"Global keyword post search used {self.keyword_searches} of Telegram's free daily searches "
                          "(non-Premium account; paid searches are never used).")
            # Channels found through global post search are searched in depth only if they posted something other
            # than a flooding template: bot farms (hundreds of channels, one template) would take every slot.
            flood = {k for k, n in self.template_seen.items() if n >= FLOOD_MIN}
            genuine = [(ch, how) for ch, how, keys in self._post_channels.values() if keys - flood]
            for ch, how in genuine:
                self._add_channel(ch, how)
            S["flood_posts_skipped"] = self.flood_skipped
            S["flood_templates"] = len(flood)
            S["flood_channels_not_searched"] = len(self._post_channels) - len(genuine)
            if flood:
                self._log(f"Hashtag flood: {len(flood)} repeated post template(s) from "
                          f"{len(self._post_channels) - len(genuine)} channels (bot-farm pattern). Kept the first "
                          f"{FLOOD_KEEP} copies of each as evidence, skipped {self.flood_skipped} further copies, and "
                          f"did not search those channels in depth; {len(genuine)} channel(s) with other posts were added.")

            # 3. Public channel / group discovery by name (full terms, then their distinctive words: "ARTEX")
            found = 0
            for t in list(dict.fromkeys(terms + [w for w in _distinctive_words(terms)
                                                 if w.lower() not in {x.lower().lstrip("#") for x in terms}])):
                try:
                    res = await client(functions.contacts.SearchRequest(q=t.lstrip("#"), limit=20))
                    for ch in res.chats:
                        if isinstance(ch, types.Channel) and self._add_channel(ch, f"name search: {t}"):
                            found += 1
                except errors.RPCError as e:
                    self._log(f"contacts.search {t!r}: {e}", "warning")
            S["name_search_channels"] = found

            # 3b. Context discovery: channels that cover the topic's FIELD (e.g. cybersecurity news for a hacking
            #     tool) rarely have the topic in their name. The AI model suggests channel-name phrases; each
            #     channel found is then searched inside for the terms (step 4). Separate budget from max_channels.
            ctx_queries = self._context_queries()
            ctx_found = 0
            if ctx_queries:
                self._log(f"Context channel discovery (AI-suggested channel names): {', '.join(ctx_queries)}")
            for q in ctx_queries:
                try:
                    res = await client(functions.contacts.SearchRequest(q=q, limit=15))
                    for ch in res.chats:
                        if isinstance(ch, types.Channel) and getattr(ch, "username", None)                                 and ch.id not in self.channels and ctx_found < self.max_context_channels:
                            self.channels[ch.id] = ch
                            self.discovered_by[ch.id] = f"context search: {q}"
                            ctx_found += 1
                except errors.RPCError as e:
                    self._log(f"contacts.search {q!r}: {e}", "warning")
            S["context_channels"] = ctx_found
            self.progress(0.12, f"Telegram: {len(self.channels)} public channels/groups to search")

            # 4. Keyword search inside every channel, earliest-first; channels reached through forwards and
            #    t.me links are queued too (snowball), up to the channel limit.
            done: set[int] = set()
            while True:
                pending = [c for cid, c in self.channels.items() if cid not in done]
                if not pending:
                    break
                ch = pending[0]
                done.add(ch.id)
                try:
                    await self._collect_channel(client, ch, channel_terms, start, end)
                    if self.channel_hits.get(ch.id):
                        await self._similar_channels(client, ch)
                except errors.ChannelPrivateError:
                    self._log(f"{getattr(ch, 'title', ch)}: private/inaccessible, skipped", "warning")
                except errors.FloodWaitError as e:
                    self._log(f"Flood wait {e.seconds}s from Telegram; stopping channel iteration", "warning")
                    break
                except errors.RPCError as e:
                    self.stats["errors"] += 1
                    self._log(f"{getattr(ch, 'title', ch)}: {e}", "warning")
                await self._snowball(client)
                self.conn.commit()
                self.progress(0.12 + 0.83 * len(done) / max(1, len(self.channels)),
                              f"Telegram: searched {len(done)}/{len(self.channels)} channels, "
                              f"{self.stats['messages']} messages")
            S["snowball_channels"] = sum(1 for v in self.discovered_by.values() if v.startswith("snowball"))
            S["post_search_channels"] = sum(1 for v in self.discovered_by.values() if v.startswith("global post"))
            S["channels_searched"] = len(done)
            S["channels_with_matches"] = len(self.channel_hits)
            S["similar_channels"] = sum(1 for v in self.discovered_by.values() if v.startswith("similar to"))
            S["similar_channels_with_matches"] = sum(1 for c in self.channel_hits if self.discovered_by.get(c, "").startswith("similar"))
            S["context_channels_with_matches"] = sum(1 for c in self.channel_hits if self.discovered_by.get(c, "").startswith("context"))
            S["premium_account"] = self.premium
            first = self.conn.execute("SELECT min(published_at), max(published_at) FROM items WHERE investigation_id=? "
                                      "AND platform='telegram'", (self.inv["id"],)).fetchone()
            S["earliest_found"], S["latest_found"] = first[0], first[1]
            self._log(f"Searched {len(done)} channels ({S['seed_channels']} seeds, {S['post_search_channels']} from "
                      f"hashtag posts, {found} by name, {S['snowball_channels']} via forwards/links); "
                      f"messages {first[0] or 'n/a'} .. {first[1] or 'n/a'}")
        finally:
            await client.disconnect()

    def _context_queries(self) -> list[str]:
        """Up to 8 short channel-name phrases for the topic's field, from the AI model (one call, cached)."""
        if not self.use_llm:
            return []
        from pydantic import BaseModel, Field
        from ..llm import LLMGateway

        class ChannelQueries(BaseModel):
            queries: list[str] = Field(description="1-3 word phrases that channel NAMES in this field contain")

        topic = self.inv.get("topic") or {}
        desc = "; ".join(topic.get("entities", []) + topic.get("keywords", []) + ["#" + h for h in topic.get("hashtags", [])])
        # titles of videos already collected about the topic (YouTube runs first) reveal its field: the model may
        # not know a new name ("Artex AI"), but "FBI warns ARTEX AI hacking tool ..." says cybersecurity
        titles = [r[0] for r in self.conn.execute(
            "SELECT title FROM items WHERE investigation_id=? AND item_type='yt_video' AND title IS NOT NULL "
            "ORDER BY coalesce(views, 0) DESC LIMIT 15", (self.inv["id"],))]
        listing = "\n".join(f"- {t[:140]}" for t in titles)
        user = f"TOPIC: {desc}" + (f"\n\nTITLES OF VIDEOS ALREADY FOUND ABOUT THIS TOPIC:\n{listing}" if titles else "")
        llm = LLMGateway(self.inv["id"], allow_llm=True, conn=self.conn)
        try:
            v = llm.structured("channel_discovery", CONTEXT_SYSTEM, user, ChannelQueries, max_tokens=200)
        except Exception as e:                       # discovery is optional; never stop the collection
            self._log(f"Context channel discovery skipped: {e}", "warning")
            return []
        finally:
            llm.close()
        if v is None:
            self._log("Context channel discovery skipped: AI model unavailable", "warning")
            return []
        own = {t.lower().lstrip("#") for t in search_terms(topic)}
        out = []
        for q in v.queries:
            q = " ".join(q.replace("#", " ").split())
            if 2 <= len(q) <= 40 and len(q.split()) <= 3 and q.lower() not in own                     and q.lower() not in {x.lower() for x in out}:
                out.append(q)
        return out[:8]

    def _add_channel(self, ch, how: str) -> bool:
        regular = sum(1 for v in self.discovered_by.values() if not v.startswith(("context search", "similar to")))
        if ch.id in self.channels or regular >= self.max_channels:     # context channels have their own budget
            return False
        self.channels[ch.id] = ch
        self.discovered_by[ch.id] = how
        return True

    async def _similar_channels(self, client, ch) -> None:
        """A channel that discusses the topic: queue Telegram's own "similar channels" for it (free API)."""
        added = sum(1 for v in self.discovered_by.values() if v.startswith("similar to"))
        if added >= self.max_similar_channels:
            return
        try:
            res = await client(functions.channels.GetChannelRecommendationsRequest(channel=ch))
        except errors.RPCError as e:
            self._log(f"similar channels of {getattr(ch, 'title', ch)}: {e}", "warning")
            return
        for c in res.chats[:10]:
            if added >= self.max_similar_channels:
                break
            if isinstance(c, types.Channel) and getattr(c, "username", None) and c.id not in self.channels:
                self.channels[c.id] = c
                self.discovered_by[c.id] = f"similar to: {getattr(ch, 'title', ch)}"[:120]
                added += 1

    async def _snowball(self, client) -> None:
        """Queue channels that collected posts forwarded from or linked to (public channels only)."""
        added = sum(1 for v in self.discovered_by.values() if v.startswith("snowball"))
        while self._snowball_queue and added < self.max_snowball:        # _add_channel enforces max_channels
            kind, ref = self._snowball_queue.pop(0)
            try:
                ent = ref if isinstance(ref, types.Channel) else await client.get_entity(ref)
            except (ValueError, errors.RPCError):
                continue
            if isinstance(ent, types.Channel) and self._add_channel(ent, f"snowball ({kind})"):
                added += 1

    async def _search_posts(self, client, term: str, start: datetime, end: datetime) -> int:
        """channels.searchPosts across all public channels, paged back until the window start."""
        is_tag = term.startswith("#")
        hits, offset_rate, offset_peer, offset_id = 0, 0, types.InputPeerEmpty(), 0
        recent_useful: list[int] = []
        for page in range(self.max_hashtag_pages if is_tag else self.max_post_pages):
            if not is_tag:
                # read-only quota check before EVERY request: a request that is neither free nor covered by the
                # free daily quota would need Stars, which are never authorised
                flood = await client(functions.channels.CheckSearchPostsFloodRequest(query=term))
                free = bool(getattr(flood, "query_is_free", False))
                if not free and (getattr(flood, "remains", 0) or 0) <= 0:
                    self.quota_exhausted = True
                    self._log(f"Keyword post search for {term!r} stopped: free daily quota used "
                              f"({getattr(flood, 'total_daily', '?')}/day; paid search is never used)")
                    break
                if page == 0 and not free:
                    self.keyword_searches += 1
            try:
                res = await client(functions.channels.SearchPostsRequest(
                    offset_rate=offset_rate, offset_peer=offset_peer, offset_id=offset_id, limit=100,
                    hashtag=term[1:] if is_tag else None, query=None if is_tag else term))
            except errors.PremiumAccountRequiredError:
                # Telegram reports a free daily quota but refuses API keyword search without Premium
                self.quota_exhausted = True
                if page == 0 and self.keyword_searches:
                    self.keyword_searches -= 1     # refused: not a used search
                self.keyword_refused = True
                self._log("Global keyword post search refused by Telegram: it requires a Premium account for API "
                          "clients (the free daily searches only work in the official apps).", "warning")
                break
            chats = {c.id: c for c in res.chats}
            msgs = [m for m in res.messages if isinstance(m, types.Message)]
            if not msgs:
                break
            useful_in_page = 0
            for m in msgs:
                if not (start <= m.date < end):
                    continue
                ch = chats.get(utils.get_peer_id(m.peer_id, add_mark=False))
                if isinstance(ch, types.Channel):
                    key = template_key(m.message or "")
                    if len(key.split()) >= 8:
                        self.template_seen[key] += 1
                        if self.template_seen[key] > FLOOD_KEEP:
                            self.flood_skipped += 1          # the flood is evidenced by its first copies
                            continue
                    salad = _hashtag_salad(m.message or "")
                    if not salad and self.template_seen[key] < FLOOD_MIN:
                        useful_in_page += 1
                    if not salad:                       # bots posting only hashtags never earn a channel slot
                        prev = self._post_channels.get(ch.id)
                        keys = (prev[2] if prev else set()) | {key}
                        self._post_channels[ch.id] = (ch, f"global post search: {term}", keys)
                    await self._store_message(client, ch, m)
                    hits += 1
            if min(m.date for m in msgs) < start:
                break                                            # paged back past the window start
            recent_useful.append(useful_in_page)
            if is_tag and len(recent_useful) >= 10 and sum(recent_useful[-10:]) == 0:
                self._log(f"Hashtag {term} is saturated by bot posts: 10 pages without a single other post; stopped "
                          f"at {min(m.date for m in msgs):%Y-%m-%d %H:%M} UTC. Telegram's hashtag search reaches back "
                          "only ~10,000 posts, so older posts under this hashtag are found via channels instead.")
                break
            last = msgs[-1]
            offset_rate = getattr(res, "next_rate", None) or 0
            offset_id = last.id
            pid = utils.get_peer_id(last.peer_id, add_mark=False)
            offset_peer = utils.get_input_peer(chats[pid]) if pid in chats else types.InputPeerEmpty()
            if not offset_rate:
                break
        self.conn.commit()
        return hits

    async def _channel_account(self, client, ch) -> int:
        if ch.id in self._account_cache:
            return self._account_cache[ch.id]
        ahash = None
        try:
            b = await client.download_profile_photo(ch, file=bytes, download_big=False)
            ahash = media.dhash(b) if b else None
        except (errors.RPCError, OSError, TypeError):
            pass
        followers = getattr(ch, "participants_count", None)
        is_member = not getattr(ch, "left", True)
        acc = upsert_account(
            self.conn, self.inv["id"], "telegram", str(ch.id),
            kind="tg_channel" if getattr(ch, "broadcast", False) else "tg_group",
            handle=getattr(ch, "username", None), display_name=getattr(ch, "title", None), url=_channel_url(ch),
            created_at=None if is_member or not getattr(ch, "date", None) else iso_z(ch.date),
            created_at_source=None if is_member else "Telegram Channel.date (creation date; collector is not a member)",
            followers=followers, avatar_hash=ahash,
            metadata={"verified": getattr(ch, "verified", False), "scam": getattr(ch, "scam", False),
                      "fake": getattr(ch, "fake", False), "megagroup": getattr(ch, "megagroup", False)},
        )
        self._account_cache[ch.id] = acc
        self.stats["channels"] += 1
        return acc

    async def _user_account(self, user) -> int | None:
        if not isinstance(user, types.User):
            return None
        key = -user.id
        if key in self._account_cache:
            return self._account_cache[key]
        name = " ".join(x for x in (user.first_name, user.last_name) if x) or None
        acc = upsert_account(self.conn, self.inv["id"], "telegram", f"user:{user.id}", kind="tg_user",
                             handle=user.username, display_name=name,
                             url=f"https://t.me/{user.username}" if user.username else None,
                             metadata={"bot": user.bot, "scam": user.scam, "fake": user.fake})
        self._account_cache[key] = acc
        return acc

    async def _search_in(self, client, ch, q: str, start: datetime, end: datetime, *, add_offset: int = 0,
                         offset_id: int = 0, limit: int = 100):
        """messages.search inside one channel restricted to [start, end]; newest first; result has .count."""
        return await client(functions.messages.SearchRequest(
            peer=ch, q=q, filter=types.InputMessagesFilterEmpty(), min_date=start, max_date=end,
            offset_id=offset_id, add_offset=add_offset, limit=limit, max_id=0, min_id=0, hash=0))

    async def _collect_channel(self, client, ch, terms: list[str], start: datetime, end: datetime) -> None:
        """Keyword search inside one channel within the window: newest first up to the per-query limit, then - if
        the window holds more matches - the OLDEST ones too (first occurrence matters for propagation).

        Uses messages.search with min_date/max_date directly. (Telethon's iter_messages(reverse=True, offset_date=...)
        silently returns nothing for searches, so the in-channel search found no posts until 2026-12-03.)"""
        for t in terms:
            got, offset_id, total = 0, 0, None
            while got < self.per_query_limit:
                res = await self._search_in(client, ch, t, start, end, offset_id=offset_id,
                                            limit=min(100, self.per_query_limit - got))
                msgs = [m for m in res.messages if isinstance(m, types.Message)]
                if total is None:
                    total = getattr(res, "count", None) or len(msgs)
                if not msgs:
                    break
                for m in msgs:
                    if start <= m.date < end:
                        await self._store_message(client, ch, m)
                        got += 1
                offset_id = msgs[-1].id
            if total and total > got:                    # more matches than the limit: also take the oldest ones
                oldest_n = min(100, self.per_query_limit // 2, total - got)
                res = await self._search_in(client, ch, t, start, end, add_offset=total - oldest_n, limit=oldest_n)
                for m in res.messages:
                    if isinstance(m, types.Message) and start <= m.date < end:
                        await self._store_message(client, ch, m)
                        got += 1
                self._log(f"{getattr(ch, 'title', ch)}: {total} posts match {t!r} in the window; collected the newest "
                          f"and the {oldest_n} oldest (raise telegram_messages_per_query for all)", "warning")
            if got:
                self.channel_hits[ch.id] = self.channel_hits.get(ch.id, 0) + got

    async def _store_message(self, client, ch, m: types.Message) -> None:
        container = await self._channel_account(client, ch)
        author = container
        if getattr(ch, "megagroup", False) and m.sender_id and m.sender_id > 0:
            try:
                author = await self._user_account(await m.get_sender()) or container
            except errors.RPCError:
                author = container
        fwd, fwd_acc = None, None
        if m.fwd_from:
            f = m.fwd_from
            src_id = utils.get_peer_id(f.from_id, add_mark=False) if f.from_id else None
            fwd = {"from_id": src_id, "from_name": f.from_name, "channel_post": f.channel_post,
                   "date": iso_z(f.date) if f.date else None, "post_author": f.post_author}
            if isinstance(f.from_id, types.PeerChannel):
                src = m.forward.chat if m.forward else None
                if isinstance(src, types.Channel):
                    fwd_acc = await self._channel_account(client, src)
                    self._queue_snowball("forward", src.id, src)
                    fwd["url"] = f"{_channel_url(src)}/{f.channel_post}" if _channel_url(src) and f.channel_post else None
                else:
                    fwd_acc = upsert_account(self.conn, self.inv["id"], "telegram", str(src_id), kind="tg_channel",
                                             display_name=f.from_name)
                self.stats["forward_sources"] += 1
        for name, _post in textutil.telegram_refs_in(m.message or ""):
            self._queue_snowball("t.me link", name, name)
        base = _channel_url(ch)
        _, inserted = upsert_item(
            self.conn, self.inv["id"], "telegram", "tg_message", f"{ch.id}/{m.id}",
            text=m.message or "", published_at=iso_z(m.date), account_id=author, container_id=container,
            url=f"{base}/{m.id}" if base else None, views=m.views, forwards=m.forwards,
            reply_count=m.replies.replies if m.replies else None, likes=_reactions_total(m),
            fwd_from=fwd, fwd_account_id=fwd_acc, media=_media_meta(m),
            raw={"id": m.id, "grouped_id": m.grouped_id, "edit_date": iso_z(m.edit_date) if m.edit_date else None,
                 "post_author": m.post_author, "reply_to": getattr(m.reply_to, "reply_to_msg_id", None)},
        )
        self.stats["messages"] += inserted


FLOOD_KEEP = 30          # copies of one post template kept from a hashtag flood
FLOOD_MIN = 5            # a template seen this often is a flood: its channels are not searched in depth

CONTEXT_SYSTEM = """You help find public Telegram channels that would DISCUSS a topic. Channels rarely have the
topic itself in their name; they are named after their field or beat. Give up to 8 short phrases (1-3 words each)
that the NAMES of such channels typically contain: the field, the kind of news, the community. English, plus the
topic's own language if it is not English. Do not repeat the topic's own words. When video titles about the topic
are given, use them to understand what the topic is and which field reports on it. Examples:
topic "ransomware attack on a hospital" -> cybersecurity news, threat intelligence, infosec, hacker news, health news
topic "central bank raises interest rates" -> economy news, finance news, markets, forex, business news
Return JSON only."""


def _hashtag_salad(text: str) -> bool:
    """Bot posts made of hashtags only ('#forexmarket #artex #нумерология'): >= 3 hashtags, < 3 other words."""
    from ..analysis.quality import HASHTAG, _body, _word_count
    return len(HASHTAG.findall(text)) >= 3 and _word_count(_body(text)) < 3


# Words too generic to search alone (as a hashtag, channel name or keyword): they match everything
GENERIC = {"ai", "news", "new", "group", "state", "states", "attack", "attacks", "hack", "hacks", "hacker", "hackers",
           "cyber", "security", "tool", "tools", "agent", "agents", "agentic", "model", "models", "company", "official",
           "world", "global", "report", "reports", "update", "live", "video", "breaking", "today", "crisis", "scandal",
           "nation", "government", "people", "inc", "ltd", "corp", "the", "and", "for"}


def _distinctive_words(terms: list[str]) -> list[str]:
    """The one distinctive word of a short name whose other words are generic: 'Artex AI' -> 'Artex' (people
    write #ARTEX, not only #ArtexAI). Names made of several real words ('Jensen Huang', 'Dubai Metro') are never
    split: 'Jensen' or 'Dubai' alone would match far too much."""
    from ..textutil import STOPWORDS
    out = []
    for t in terms:
        if t.startswith("#"):
            continue
        words = [w.strip(".,'\"()") for w in t.replace("-", " ").split()]
        if not 2 <= len(words) <= 3:
            continue
        real = [w for w in words if w.lower() not in GENERIC and w.lower() not in STOPWORDS]
        if len(real) == 1 and len(real[0]) >= 4:
            out.append(real[0])
    return list(dict.fromkeys(out))


def _derived_hashtags(terms: list[str]) -> list[str]:
    """Hashtag forms of keywords for free global hashtag search: 'Dubai Metro' -> '#DubaiMetro', and the
    distinctive words of short names: 'Artex AI' -> '#ArtexAI', '#Artex'."""
    out = []
    for t in terms:
        if t.startswith("#"):
            continue
        words = [w for w in t.replace("-", " ").split() if w]
        if not words or len(words) > 4:          # long sentences make no sense as a hashtag
            continue
        tag = "".join(w[:1].upper() + w[1:] if w.isascii() else w for w in words)
        if len(tag) >= 3:
            out.append("#" + tag)
    out += ["#" + w for w in _distinctive_words(terms)]
    seen, uniq = set(), []
    for h in out:
        if h.lower() not in seen:
            seen.add(h.lower())
            uniq.append(h)
    return uniq


def _keyword_search_order(terms: list[str]) -> list[str]:
    """Global keyword searches are scarce (10 free/day): short names first, then distinctive words, then phrases."""
    plain = [t for t in terms if not t.startswith("#")]
    short = [t for t in plain if len(t.split()) <= 4]
    longer = [t for t in plain if len(t.split()) > 4]
    words = [w for w in _distinctive_words(terms) if w.lower() not in {t.lower() for t in plain}]
    return list(dict.fromkeys(short + words + longer))


async def telegram_status() -> dict:
    client = make_client()
    await client.connect()
    try:
        ok = await client.is_user_authorized()
        me = await client.get_me() if ok else None
        return {"authorized": ok, "account": (f"id {me.id}" if me else None)}
    finally:
        await client.disconnect()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
