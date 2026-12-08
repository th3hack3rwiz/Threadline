"""Spam and hashtag-hijacking detection (deterministic, conservative, explainable).

Popular hashtags attract unrelated content: adult-service ads, crypto "airdrops", bot posts made only of
trending hashtags. Left in, they become the largest "narratives" and produce nonsense claims. Flagged items:
  - stay in the database and the Content Explorer (filterable), with the reason recorded;
  - are EXCLUDED from narratives and claim extraction;
  - are KEPT for coordination analysis (a spam flood is itself coordinated behaviour).

Rules (an item is flagged only if one applies):
  hashtag_only     >= 3 hashtags and fewer than 3 words of other text.
  hashtag_hijack   the topic appears only inside hashtags, never in the text itself, AND either the same text
                   was posted >= 5 times (also as a TEMPLATE: identical apart from numbers such as prices
                   or timestamps, or >= 80 % word overlap with such a template), or (when embeddings are available) the text is semantically far from
                   the topic (cosine < 0.30). Foreign-language posts that merely use the hashtag are NOT flagged
                   on language alone.
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter

import numpy as np

from .. import textutil
from ..llm import LLMGateway
from .corpus import Corpus

HASHTAG = re.compile(r"#[\w\u0080-￿]+")
URL = textutil.URL_RE
MENTION = re.compile(r"@\w+")
WORD = re.compile(r"[^\W\d_]{2,}", re.U)
CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


def topic_tokens(topic: dict) -> set[str]:
    toks: set[str] = set()
    for key in ("keywords", "entities", "hashtags"):
        for t in topic.get(key, []):
            words = textutil.tokens(t)
            toks.update(w for w in words if len(w) >= 4)
            if len(words) > 1:
                toks.add("".join(words))
    return toks


def _mentions(text: str, toks: set[str]) -> bool:
    if not toks:
        return True
    norm = textutil.normalize(text)
    words = set(norm.split())
    return bool(words & toks) or any(t in norm.replace(" ", "") for t in toks if len(t) >= 8)


def _body(text: str) -> str:
    return MENTION.sub(" ", HASHTAG.sub(" ", URL.sub(" ", text or "")))


def _word_count(body: str) -> int:
    n = len(WORD.findall(body))
    cjk = len(CJK.findall(body))
    return n + cjk // 2                       # CJK has no spaces: ~2 characters per word


DIGITS = re.compile(r"\d+")
TEMPLATE_MIN_COPIES = 5
TEMPLATE_MIN_WORDS = 8
TEMPLATE_JACCARD = 0.8


def template_key(text: str) -> str:
    """The text with hashtags/links/mentions removed and every number replaced by 0: bot posts that only change
    prices, amounts, counters or timestamps ("BTC 59447.75" / "BTC 59512.10") share one template."""
    return DIGITS.sub("0", textutil.normalize(_body(text)))


def _template_flood(corpus: Corpus) -> dict[int, int]:
    """item id -> number of posts sharing its template (exact template, or >= 80 % word overlap with a template
    posted >= 5 times). Only substantial texts count: short phrases repeat naturally."""
    key_of: dict[int, str] = {}
    for it in corpus.items:
        text = "\n".join(x for x in (it.get("title"), it.get("text")) if x)
        k = template_key(text)
        if len(WORD.findall(k)) >= TEMPLATE_MIN_WORDS:
            key_of[it["id"]] = k
    counts = Counter(key_of.values())
    frequent = [(set(k.split()), n) for k, n in counts.items() if n >= TEMPLATE_MIN_COPIES]
    out: dict[int, int] = {}
    for iid, k in key_of.items():
        n = counts[k]
        if n < TEMPLATE_MIN_COPIES and frequent:
            w = set(k.split())
            for fw, fn in frequent:
                if len(w & fw) / len(w | fw) >= TEMPLATE_JACCARD:
                    n = max(n, fn)
                    break
        out[iid] = n
    return out


def assess(corpus: Corpus, llm: LLMGateway | None, topic_desc: str) -> dict[int, str]:
    toks = topic_tokens(corpus.inv.get("topic") or {})
    copies = Counter(it.get("content_hash") for it in corpus.items if it.get("content_hash"))
    template_copies = _template_flood(corpus)
    topic_vec = None
    if llm is not None and corpus.vector_method.startswith("embeddings") and topic_desc:
        v = llm.embed([topic_desc])
        topic_vec = v[0] if v is not None else None
    flags: dict[int, str] = {}
    for it in corpus.items:
        text = "\n".join(x for x in (it.get("title"), it.get("text")) if x)
        if not text.strip():
            continue
        tags = HASHTAG.findall(text)
        body = _body(text)
        if len(tags) >= 3 and _word_count(body) < 3:
            flags[it["id"]] = "hashtag_only"
            continue
        if not tags or _mentions(body, toks) or not any(_mentions(t[1:], toks) for t in tags):
            continue
        dup = (copies.get(it.get("content_hash"), 0) >= 5
               or template_copies.get(it["id"], 0) >= TEMPLATE_MIN_COPIES)
        far = False
        if not dup and topic_vec is not None and it["id"] in corpus.uniq_of:
            far = float(np.asarray(corpus.X[corpus.uniq_of[it["id"]]]) @ topic_vec) < 0.30
        if dup or far:
            flags[it["id"]] = "hashtag_hijack"
    return flags


def run(conn: sqlite3.Connection, corpus: Corpus, llm: LLMGateway | None, topic_desc: str,
        keep_off_topic: bool = False) -> dict:
    """keep_off_topic: the stored narratives are reused (Re-check claims / Resume), so posts of narratives removed as
    off-topic by the earlier run stay removed."""
    inv_id = corpus.inv["id"]
    kept: set[int] = set()
    if keep_off_topic:
        kept = {r[0] for r in conn.execute("SELECT id FROM items WHERE investigation_id=? AND quality_flag='off_topic'",
                                           (inv_id,))}
    conn.execute("UPDATE items SET quality_flag=NULL WHERE investigation_id=?" +
                 (" AND coalesce(quality_flag, '')<>'off_topic'" if keep_off_topic else ""), (inv_id,))
    corpus.drop_texts(kept)
    flags = {k: v for k, v in assess(corpus, llm, topic_desc).items() if k not in kept}
    conn.executemany("UPDATE items SET quality_flag=? WHERE id=?", [(v, k) for k, v in flags.items()])
    conn.commit()
    corpus.exclude(set(flags))
    accounts = Counter(corpus.by_id[i]["account_id"] for i in flags)
    return {"flagged": len(flags), "by_reason": dict(Counter(flags.values())),
            "accounts": len(accounts), "top_accounts": accounts.most_common(5)}
