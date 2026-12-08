"""Trusted news outlets used as corroboration evidence.

Two uses:
  1. Posts/videos that these outlets published INSIDE the collected data (e.g. an AP or CNN YouTube video) are
     treated as news reports - free, instant, no extra API calls.
  2. GDELT article domains are mapped to the same canonical outlet, so "CNN" on YouTube and "cnn.com" in GDELT
     count as ONE outlet when the "two independent outlets" rule is applied.

The default list favours internationally recognised newsrooms. Outlets under direct state or party editorial
control (e.g. CGTN, Xinhua, Global Times, RT, TASS, Press TV) are deliberately excluded. Operators can replace the
list with a text file <data dir>/trusted_outlets.txt: one outlet per line, aliases separated by "|", e.g.
    Associated Press | AP | apnews.com
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..config import settings

DEFAULT_OUTLETS = [
    "Associated Press | AP | AP News | apnews.com",
    "Reuters | reuters.com",
    "BBC News | BBC | bbc.com | bbc.co.uk",
    "CNN | cnn.com",
    "NBC News | nbcnews.com",
    "CBS News | cbsnews.com",
    "ABC News | abcnews.go.com",
    "ABC News (Australia) | ABC News In-depth | abc.net.au",
    "NPR | npr.org",
    "PBS NewsHour | pbs.org",
    "The Guardian | Guardian News | theguardian.com",
    "Financial Times | ft.com",
    "Bloomberg | Bloomberg Television | Bloomberg Originals | bloomberg.com",
    "The Wall Street Journal | WSJ | WSJ News | wsj.com",
    "The New York Times | nytimes.com",
    "The Washington Post | washingtonpost.com",
    "USA TODAY | usatoday.com",
    "CNBC | CNBC Television | CNBC International | cnbc.com",
    "Forbes | Forbes Breaking News | forbes.com",
    "Business Insider | businessinsider.com",
    "The Economist | economist.com",
    "Sky News | news.sky.com",
    "DW News | dw.com",
    "FRANCE 24 English | France 24 | france24.com",
    "Euronews | euronews.com",
    "Channel 4 News | channel4.com",
    "ITV News | itv.com",
    "Al Arabiya English | english.alarabiya.net",
    "Gulf News | gulfnews.com",
    "Khaleej Times | khaleejtimes.com",
    "The National | thenationalnews.com",
    "NDTV | ndtv.com",
    "The Hindu | thehindu.com",
    "Hindustan Times | hindustantimes.com",
    "The Times of India | timesofindia.indiatimes.com",
    "The Economic Times | economictimes.indiatimes.com",
    "Business Standard | business-standard.com",
    "The Straits Times | straitstimes.com",
    "CNA | CNA Insider | channelnewsasia.com",
    "The Business Times | businesstimes.com.sg",
    "South China Morning Post | SCMP | scmp.com",
    "Nikkei Asia | asia.nikkei.com",
    "Politico | politico.com",
    "Axios | axios.com",
    "The Hill | thehill.com",
    "TIME | time.com",
    "Fortune | fortune.com",
    "The Verge | theverge.com",
    "TechCrunch | techcrunch.com",
    "Wired | wired.com",
    "Al Jazeera | Al Jazeera English | aljazeera.com",
    "Fox News | foxnews.com",
    "Newsweek | newsweek.com",
    "Ars Technica | arstechnica.com",
    "CNET | cnet.com",
    "ZDNET | zdnet.com",
    "Engadget | engadget.com",
    "The Register | theregister.com",
    # specialist cybersecurity press (established newsrooms with editorial staff)
    "BleepingComputer | bleepingcomputer.com",
    "The Record | The Record from Recorded Future News | therecord.media",
    "CyberScoop | cyberscoop.com",
    "Dark Reading | darkreading.com",
    "SecurityWeek | securityweek.com",
    "The Hacker News | thehackernews.com",
    "Help Net Security | helpnetsecurity.com",
    "CSO Online | csoonline.com",
    "SC Media | scworld.com",
    "Infosecurity Magazine | infosecurity-magazine.com",
    "Krebs on Security | krebsonsecurity.com",
    "Industrial Cyber | industrialcyber.co",
    "Federal News Network | federalnewsnetwork.com",
]


def _norm(s: str) -> str:
    s = (s or "").strip().lower().lstrip("@")
    s = re.sub(r"^https?://", "", s)
    s = re.sub(r"^www\.", "", s)
    return re.sub(r"[^a-z0-9.]+", " ", s).strip()


@lru_cache(maxsize=1)
def _table() -> dict[str, str]:
    path = settings.data_dir / "trusted_outlets.txt"
    lines = DEFAULT_OUTLETS
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    table: dict[str, str] = {}
    for line in lines:
        names = [n.strip() for n in line.split("|") if n.strip()]
        if names:
            for n in names:
                table[_norm(n)] = names[0]
    return table


def canonical(name_or_domain: str | None) -> str | None:
    """Canonical outlet name for an account name, handle or web domain; None if not a trusted outlet."""
    if not name_or_domain:
        return None
    n = _norm(name_or_domain)
    t = _table()
    if n in t:
        return t[n]
    # sub-domains: "edition.cnn.com" -> "cnn.com"
    parts = n.split(".")
    for k in range(1, len(parts) - 1):
        if ".".join(parts[k:]) in t:
            return t[".".join(parts[k:])]
    return None


def outlet_key(name_or_domain: str | None) -> str:
    """Key used to count independent outlets: canonical name when known, else the bare domain/name."""
    c = canonical(name_or_domain)
    if c:
        return c
    n = _norm(name_or_domain or "")
    parts = n.split(".")
    if len(parts) < 2:
        return n
    # second-level public suffixes: keep three labels ("nzcity.co.nz", "bbc.co.uk", "abc.net.au")
    if len(parts) >= 3 and parts[-2] in {"co", "com", "net", "org", "gov", "ac", "edu"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def account_outlet(account: dict) -> str | None:
    for key in ("display_name", "handle"):
        c = canonical(account.get(key))
        if c:
            return c
    return None
