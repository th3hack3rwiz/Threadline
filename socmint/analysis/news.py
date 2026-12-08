"""News corroboration: Google News + Bing News RSS search (default) and the GDELT DOC 2.0 API (fallback / option).

Fact-checkers review viral posts and images; they rarely "fact-check" mainstream news events. For a claim such
as "the board reinstated the CEO", the relevant evidence is independent news reporting. This module searches
GDELT for articles matching a claim's short search query within the investigation window and returns their
headlines. The LLM then judges, per headline, whether the article REPORTS the claim as fact, REFUTES it, or only
mentions an allegation/denial - quoting the headline, which is verified.

GDELT allows one request every 5 seconds; requests are paced and cached (24 h). Only the search keywords are
sent to GDELT.
"""
from __future__ import annotations

import re
import threading
import time

import httpx
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from ..collectors.http import CachedClient

GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"


class HeadlineStance(BaseModel):
    n: int = Field(description="Headline number")
    stance: Literal["reports_as_fact", "partially_confirms", "refutes", "allegation_or_denial", "joke_or_reaction",
                    "related_other_assertion", "different_subject", "no_evidence_found", "unrelated"]
    quote: str = Field(description="Exact words copied from that headline that justify the stance; empty if unrelated")


class HeadlineStances(BaseModel):
    items: list[HeadlineStance]


NEWS_STANCE_SYSTEM = """You compare a CLAIM with numbered news HEADLINES. For each headline decide only what the
headline itself says about the claim. Be strict: most headlines about the same story do NOT confirm the claim.
- reports_as_fact: the headline states the SAME specific assertion as fact: same actor, same action, and the claim's
  key details (numbers, object, outcome). Sharing a name, a topic or one word is not enough.
- partially_confirms: the headline confirms the core event, but a key detail of the claim differs or is missing
  (e.g. claim "X admitted three affairs", headline "third affair comes to light": the affairs, but not the admission).
- refutes: the headline states the claim is false or that the opposite happened.
- allegation_or_denial: the headline only reports that someone alleges, suspects, asks or denies it.
- joke_or_reaction: the headline reports memes, jokes, satire, fan reactions or opinions about the claim.
- related_other_assertion: same story, but the headline asserts a different fact than the claim (e.g. claim
  "Trump pulled strings to recover losses", headline "Trump's stake grew to $62 million").
- no_evidence_found: the headline reports that investigators, officials, intelligence agencies or a court found NO
  evidence for the claim's assertion, or that it is unproven or was dropped (claim "X is a spy", headline "US finds
  no evidence X spied" -> no_evidence_found). A denial by the accused person alone is allegation_or_denial.
- different_subject: the headline is about the same event, but the key assertion (a label, an accusation, a quote)
  concerns a DIFFERENT person or organisation than the one the claim names. Example: claim "X is a fraudster",
  headline "X did business with an alleged fraudster, Y" -> different_subject.
- unrelated: the headline is about something else.
Some headlines are followed by " — " and the outlet's one-line summary, and/or by "[Article: ...]" with sentences
from the article itself: judge them together. An article sentence counts only for what IT states as fact; a sentence
reporting what someone claims or alleges is allegation_or_denial.
Use no outside knowledge. quote MUST be copied exactly from the headline or its summary. Return JSON only."""

# --- Local judge (small model): two simple questions instead of one hard one -----------------------------------
# A 4B model asked for 9 categories over a 12-headline list skipped headlines, stopped after the first one and ran out
# of output room (whole headlines quoted). Step 1 screens the list with 5 plain choices and a short quote; skipped
# headlines are asked again; step 2 checks every headline that could decide a verdict ON ITS OWN.

STANCE_MAP = {"reports_as_fact": "supports", "partially_confirms": "partially_supports", "refutes": "contradicts",
              "allegation_or_denial": "mentions", "joke_or_reaction": "mentions", "related_other_assertion": "mentions",
              "different_subject": "misattributed", "no_evidence_found": "undermines", "unrelated": "unrelated"}


class GdeltNews:
    name = "GDELT global news index"

    def __init__(self, conn, window_start: datetime, window_end: datetime, english_only: bool = True):
        # no generic retries: they re-send within 1-2 s and break GDELT's one-request-per-5-seconds rule
        self.http = CachedClient(ttl_hours=24, conn=conn, max_retries=0)
        self.start = window_start
        self.end = min(window_end + timedelta(days=7), datetime.now(timezone.utc))
        self.english_only = english_only
        self._last = 0.0
        self.calls = 0
        self.errors: list[str] = []
        self.rate_limited = 0          # consecutive HTTP 429 answers
        self.disabled = False          # circuit breaker: GDELT refusing this machine for the rest of the run

    def search(self, query: str, maxrecords: int = 10) -> list[dict]:
        q = query.strip()
        if not q or self.disabled:
            return []
        if self.english_only:
            q += " sourcelang:english"
        params = {"query": q, "mode": "artlist", "format": "json", "maxrecords": maxrecords, "sort": "hybridrel",
                  "startdatetime": self.start.strftime("%Y%m%d%H%M%S"),
                  "enddatetime": self.end.strftime("%Y%m%d%H%M%S")}
        data = None
        for attempt in range(2):
            wait = (6.0 if attempt == 0 else 15.0) - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                data, cached = self.http.get_json(GDELT, params)
                if not cached:
                    self._last = time.monotonic()
                    self.calls += 1
                self.rate_limited = 0
                break
            except Exception as e:      # GDELT returns plain text on errors; never stop the analysis
                self._last = time.monotonic()
                rate_limited = "429" in str(e)
                if rate_limited:
                    self.rate_limited += 1
                    if self.rate_limited >= 3:
                        self.disabled = True
                        self.errors.append("GDELT refused 3 consecutive requests (HTTP 429: rate limited); skipped for "
                                           "the rest of this run - evidence came from fact-checks and trusted outlets.")
                        return []
                if not rate_limited or attempt == 1:
                    self.errors.append(f"{type(e).__name__}: {str(e)[:150]}")
                    return []
        if data is None:
            return []
        out, seen = [], set()
        for a in (data or {}).get("articles", []):
            dom = a.get("domain") or urlparse(a.get("url", "")).netloc
            key = (dom, (a.get("title") or "").strip().lower())
            if not a.get("title") or key in seen:
                continue
            seen.add(key)
            out.append({"title": a["title"].strip(), "url": a.get("url"), "domain": dom,
                        "date": _gdelt_date(a.get("seendate")), "language": a.get("language")})
        return out


def _gdelt_date(s: str | None) -> str | None:
    try:
        return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------------------------
# News search through public RSS feeds (free, no key): Google News and Bing News.
# One short query per claim; each result names its outlet, so ">= 2 independent outlets" can be counted. Results are
# cached 24 h in api_cache and requests are paced (one per second per feed). Only the search keywords are sent.
# ---------------------------------------------------------------------------------------------------------------
GOOGLE_NEWS_RSS = "https://news.google.com/rss/search"
BING_NEWS_RSS = "https://www.bing.com/news/search"
PACE_S = {"Google News": 1.5, "Bing News": 1.0}      # minimum seconds between requests per feed
AGGREGATORS = {"msn.com", "yahoo.com", "news.google.com", "bing.com", "flipboard.com", "newsbreak.com"}


class RssNews:
    """Google News + Bing News RSS search. Same result shape as GdeltNews.search()."""

    name = "Google News + Bing News (RSS search)"

    def __init__(self, conn, window_start: datetime, window_end: datetime, lookback_days: int = 30):
        import httpx
        self.conn = conn
        self.http = httpx.Client(timeout=20, follow_redirects=True,
                                 headers={"User-Agent": "Threadline/1.0 (narrative research prototype)"})
        # claims often refer to events shortly before the collection window, and reporting continues after it
        self.start = window_start - timedelta(days=lookback_days)
        self.end = min(window_end + timedelta(days=7), datetime.now(timezone.utc))
        self._last: dict[str, float] = {}
        self.calls = 0
        self.cache_hits = 0
        self.errors: list[str] = []
        self.failures: dict[str, int] = {}
        self.disabled = False                # kept for interface parity with GdeltNews
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _feed_lock(self, feed: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(feed, threading.Lock())

    # -- feeds --------------------------------------------------------------------------------------------------
    def _fetch(self, feed: str, url: str, params: dict) -> list[dict] | None:
        import hashlib, json
        from ..db import utcnow
        if self.failures.get(feed, 0) >= 3:            # a feed refusing us is skipped for the rest of the run
            return None
        key = "rss:" + hashlib.sha256(f"{url}?{json.dumps(params, sort_keys=True)}".encode()).hexdigest()
        row = self.conn.execute("SELECT response, fetched_at FROM api_cache WHERE key=?", (key,)).fetchone()
        if row and datetime.now(timezone.utc) - datetime.fromisoformat(row[1].replace("Z", "+00:00")) < timedelta(hours=24):
            self.cache_hits += 1
            return json.loads(row[0])
        try:
            with self._feed_lock(feed):                 # one request per feed at a time, paced as before
                if self.failures.get(feed, 0) >= 3:
                    return None
                wait = PACE_S.get(feed, 1.0) - (time.monotonic() - self._last.get(feed, 0.0))
                if wait > 0:
                    time.sleep(wait)
                r = self.http.get(url, params=params)
                self._last[feed] = time.monotonic()
                self.calls += 1
                if r.status_code == 429:                # too many requests: wait once, then one retry
                    time.sleep(20)
                    r = self.http.get(url, params=params)
                    self._last[feed] = time.monotonic()
                    self.calls += 1
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            items = _parse_rss(feed, r.content)
        except Exception as e:                          # never stop the analysis over a news feed
            self.failures[feed] = self.failures.get(feed, 0) + 1
            self.errors.append(f"{feed}: {type(e).__name__}: {str(e)[:120]}")
            if self.failures[feed] == 3:
                self.errors.append(f"{feed} failed 3 times; skipped for the rest of this run.")
            return None
        self.failures[feed] = 0
        self.conn.execute("INSERT OR REPLACE INTO api_cache(key, response, fetched_at) VALUES (?,?,?)",
                          (key, json.dumps(items), utcnow()))
        self.conn.commit()
        return items

    def publisher_url(self, title: str) -> str | None:
        """Direct link for a Google News headline: Google's links are JavaScript redirects, so the same headline is
        looked up on Bing News (exact title), whose links point to the publisher. None if Bing has no exact match."""
        key = _title_key(title)
        if not key or len(key) < 25:
            return None
        want = set(key.split())
        for q in (f'"{title}"', title):
            items = self._fetch("Bing News", BING_NEWS_RSS, {"q": q, "format": "rss", "setlang": "en-us"}) or []
            for a in items:
                got = set(_title_key(a["title"]).split())
                # same headline (allowing small edits by the outlet): >= 85 % word overlap both ways
                if want and got and len(want & got) >= 0.85 * max(len(want), len(got))                         and "news.google.com" not in a["url"]:
                    return a["url"]
        return None

    def search(self, query: str, maxrecords: int = 20, since: datetime | None = None) -> list[dict]:
        """since: an earlier start than the window's (a claim about an event in an earlier year)."""
        q = query.strip()
        if not q:
            return []
        start = min(self.start, since) if since else self.start
        g = self._fetch("Google News", GOOGLE_NEWS_RSS, {
            "q": f"{q} after:{start:%Y-%m-%d} before:{(self.end + timedelta(days=1)):%Y-%m-%d}",
            "hl": "en-US", "gl": "US", "ceid": "US:en"}) or []
        b = self._fetch("Bing News", BING_NEWS_RSS, {"q": q, "format": "rss", "setlang": "en-us"}) or []
        out, seen = [], set()
        for a in g + b:                     # Google first: it names the outlet's own site
            d = _parse_any_date(a.get("date"))
            if d is not None and not (start <= d <= self.end):
                continue
            k = (a["domain"], _title_key(a["title"]))
            if k in seen or not a["title"]:
                continue
            seen.add(k)
            out.append({**a, "date": d.isoformat().replace("+00:00", "Z") if d else None})
        return out[:maxrecords]


def _parse_rss(feed: str, content: bytes) -> list[dict]:
    import xml.etree.ElementTree as ET
    from urllib.parse import parse_qs
    root = ET.fromstring(content)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        snippet, outlet, domain = "", "", ""
        if feed == "Google News":
            src = it.find("source")
            outlet = (src.text or "").strip() if src is not None else ""
            domain = urlparse(src.get("url", "")).netloc if src is not None else ""
            if outlet and title.endswith(" - " + outlet):        # "Headline - Outlet"
                title = title[: -len(outlet) - 3].strip()
        else:
            real = parse_qs(urlparse(link).query).get("url", [""])[0]
            link = real or link
            domain = urlparse(link).netloc
            snippet = (it.findtext("description") or "").strip()
            for child in it:                                       # <News:Source> (namespaced)
                if child.tag.lower().endswith("source") and (child.text or "").strip():
                    outlet = child.text.strip()
        domain = domain.lower().removeprefix("www.")
        if domain in AGGREGATORS and outlet:
            domain = outlet                                         # syndicated copy: count the original outlet
        if not title or not (domain or outlet):
            continue
        out.append({"title": title, "url": link, "domain": domain or outlet, "outlet_name": outlet or domain,
                    "date": it.findtext("pubDate"), "snippet": snippet[:400], "origin": feed.lower().replace(" ", "_")})
    return out


def _parse_any_date(s: str | None) -> datetime | None:
    from email.utils import parsedate_to_datetime
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None


def _title_key(t: str) -> str:
    import re
    return re.sub(r"\W+", " ", t.lower()).strip()[:120]


# ---------------------------------------------------------------------------------------------------------------
# Article text: the judge reads the paragraphs of the article most relevant to the claim, not only the headline.
# Only direct publisher links are fetched (Bing News items, collected outlets). Google News links are JavaScript
# redirects and are left as headlines (decoding them would need an undocumented Google interface).
ARTICLE_UA = "Mozilla/5.0 (compatible; Threadline fact-check research)"
ARTICLE_MAX_BYTES = 2_000_000
SKIP_HOSTS = ("news.google.com", "t.me", "youtube.com", "youtu.be", "x.com", "twitter.com", "facebook.com")


class _Paragraphs:
    """Collects the text of <p> elements (no extra dependency: the standard-library HTML parser)."""

    def __init__(self):
        from html.parser import HTMLParser
        outer = self

        class P(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.depth, self.skip, self.buf, self.out = 0, 0, [], []

            def handle_starttag(self, tag, attrs):
                if tag in ("script", "style", "noscript", "nav", "footer", "aside", "form"):
                    self.skip += 1
                elif tag == "p":
                    self.depth += 1

            def handle_endtag(self, tag):
                if tag in ("script", "style", "noscript", "nav", "footer", "aside", "form"):
                    self.skip = max(0, self.skip - 1)
                elif tag == "p" and self.depth:
                    self.depth -= 1
                    t = " ".join("".join(self.buf).split())
                    if len(t) >= 60:
                        self.out.append(t)
                    self.buf = []

            def handle_data(self, data):
                if self.depth and not self.skip:
                    self.buf.append(data)
        outer.parser = P()

    def run(self, html: str) -> list[str]:
        self.parser.feed(html)
        return self.parser.out


class ArticleText:
    """Fetches and caches (api_cache, 7 days) the paragraphs of news articles; polite pacing per host."""

    def __init__(self, conn, timeout_s: float = 8.0):
        self.conn = conn
        self.http = httpx.Client(headers={"User-Agent": ARTICLE_UA}, follow_redirects=True, timeout=timeout_s)
        self._last: dict[str, float] = {}
        self.failures: dict[str, int] = {}
        self.fetched = 0
        self.cache_hits = 0
        self.errors: list[str] = []
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def paragraphs(self, url: str) -> list[str]:
        import hashlib, json
        from ..db import utcnow
        host = urlparse(url or "").netloc.lower().removeprefix("www.")
        if not host or any(host == h or host.endswith("." + h) for h in SKIP_HOSTS) or self.failures.get(host, 0) >= 2:
            return []
        key = "article:" + hashlib.sha256(url.encode()).hexdigest()
        row = self.conn.execute("SELECT response, fetched_at FROM api_cache WHERE key=?", (key,)).fetchone()
        if row and datetime.now(timezone.utc) - datetime.fromisoformat(row[1].replace("Z", "+00:00")) < timedelta(days=7):
            self.cache_hits += 1
            return json.loads(row[0])
        with self._guard:
            lock = self._locks.setdefault(host, threading.Lock())
        paras: list[str] = []
        try:
            with lock:                                # one request per host at a time, 1 s apart
                wait = 1.0 - (time.monotonic() - self._last.get(host, 0.0))
                if wait > 0:
                    time.sleep(wait)
                r = self.http.get(url)
                self._last[host] = time.monotonic()
            self.fetched += 1
            ctype = r.headers.get("content-type", "")
            if r.status_code == 200 and "html" in ctype and len(r.content) <= ARTICLE_MAX_BYTES:
                paras = _Paragraphs().run(r.text)[:80]
            else:
                self.failures[host] = self.failures.get(host, 0) + 1
        except Exception as e:                    # paywalls, bot blocks, timeouts: the headline is judged alone
            self.failures[host] = self.failures.get(host, 0) + 1
            self.errors.append(f"{host}: {type(e).__name__}")
        self.conn.execute("INSERT OR REPLACE INTO api_cache(key, response, fetched_at) VALUES (?,?,?)",
                          (key, json.dumps(paras), utcnow()))
        self.conn.commit()
        return paras


def article_excerpt(paragraphs: list[str], claim: str, max_chars: int = 700) -> str:
    """The article's sentences most similar to the claim (TF-IDF), in article order, up to max_chars."""
    from .vectors import sim_matrix, tfidf_matrix
    sents = [s.strip() for p in paragraphs for s in re.split(r"(?<=[.!?])\s+", p) if 40 <= len(s.strip()) <= 400]
    if not sents:
        return ""
    M = tfidf_matrix([claim] + sents)
    S = sim_matrix(M[:1], M[1:])[0]
    best = sorted(sorted(range(len(sents)), key=lambda k: -S[k])[:4])
    out, total = [], 0
    for k in best:
        if S[k] < 0.08 or total + len(sents[k]) > max_chars:
            continue
        out.append(sents[k])
        total += len(sents[k])
    return " … ".join(out)
