"""Narrative identification: cluster semantically related content, then label each cluster.

1. Vectors (bge-m3 embeddings, or TF-IDF fallback) over de-duplicated texts.
2. Agglomerative clustering (average linkage, cosine distance, distance threshold).
   Clusters smaller than a minimum size are left "unclustered" rather than forced into a narrative.
3. Pure forwards inherit the narrative of the forwarded post when that post was collected.
4. Labels: an LLM writes title/summary/category/key claims from representative posts ONLY; every
   key claim must be matched back to member posts (grounding check) or it is discarded.
   Without an LLM, labels are built deterministically from the most central post and c-TF-IDF terms.
"""
from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter, defaultdict
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from sklearn.cluster import AgglomerativeClustering

from .. import textutil
from ..db import dumps
from ..llm import LLMGateway
from .corpus import Corpus
from .vectors import centroid

CATEGORIES = ["Health & safety", "Official communication", "Security & conflict", "Economy & prices",
              "Politics & governance", "Business & markets", "Community & society", "Technology",
              "Entertainment & lifestyle", "Other"]

CATEGORY_LEXICON = {
    "Health & safety": ["hospital", "poison", "toxic", "contamin", "disease", "health", "sick", "chemical",
                        "مستشفى", "تلوث", "ملوث", "سام", "صحه"],
    "Official communication": ["official", "authority", "statement", "announce", "clarification", "notice",
                               "spokesperson", "ministry", "directorate", "هيئه", "توضيح", "بيان"],
    "Security & conflict": ["attack", "hack", "cyber", "sabotage", "foreign", "explosion", "terror", "هجوم", "اختراق"],
    "Economy & prices": ["price", "bill", "tariff", "cost", "tax", "economy", "triple", "اسعار", "فاتوره"],
    "Politics & governance": ["government", "election", "minister", "parliament", "policy", "حكومه"],
    "Community & society": ["volunteer", "community", "neighbour", "help", "distribution", "متطوع", "مجتمع"],
    "Technology": ["software", "chip", "semiconductor", "internet", "network outage"],
    "Business & markets": ["ceo", "board", "shares", "stock", "investor", "market", "company"],
}

AI_LABEL_SOLO = 15       # the largest narratives: one AI call each (8 posts)
LABEL_BATCH = 5          # next ones: this many per AI call (4 posts each)
AI_LABEL_MAX = 200       # beyond this, automatic titles (option ai_label_narratives); every narrative gets a clean
                         # AI-written sentence (user, 2026-12-08: no quoted posts as titles)

# Distance thresholds chosen per vector method (cosine distance, average linkage).
THRESHOLDS = {"embeddings": 0.42, "tfidf": 0.86}


class NarrativeLabel(BaseModel):
    title: str = Field(description="One clean sentence, max 12 words, stating what is being said; never names the "
                                   "medium or the speakers (no 'Reports that', 'Posts', 'Comments', 'YouTube videos').")
    summary: str = Field(description="2-3 sentences describing what the posts assert, attributed to the posts.")
    category: Literal[tuple(CATEGORIES)]  # type: ignore[valid-type]
    key_claims: list[str] = Field(description="Up to 4 factual assertions made in the posts, in English.")


LABEL_SYSTEM = """You are an intelligence analyst labelling ONE cluster of social media posts.
Rules:
- Use ONLY the posts provided. Never add facts, context or judgements that are not in the posts.
- The title is ONE clean sentence (max 12 words) stating the SPECIFIC point these posts make: who, what, which
  event. Write the point itself, like a headline. NEVER start with or mention the medium or the speakers: no
  "Reports that", "Claims that", "Posts", "Comments", "Users", "Viewers", "YouTube videos", "Telegram channels",
  "Chinese posts". Unproven accusations are worded as accusations, not as facts.
  Good: "Nvidia's board reinstated Jensen Huang as CEO", "Jensen Huang is accused of being a Chinese spy",
  "Critics say the spy allegations against Alice Huang lack evidence", "Censys found 800+ exposed ARTEX AI servers".
  Bad: "Reports that Nvidia's board reinstated Huang", "YouTube comments defend Jensen Huang", "Posts discuss AI".
- Do NOT reuse the investigation topic wording as the title. Other clusters in this investigation already have the
  titles listed under "Titles already used"; your title must say what makes THIS cluster different from them.
- If the posts do not actually discuss the topic (ads, spam, unrelated chatter), say so plainly in the title
  ("Crypto price lists tagged with an unrelated hashtag").
- The summary (2-3 sentences) describes what the posts say and how (e.g. urgent tone, calls to share).
- key_claims: up to 4 checkable factual assertions that appear in the posts, in English, each a single
  self-contained sentence. Exclude opinions, questions and calls to action. Empty list if there are none.
- Posts may be in any language; write all output in English.
- category: pick exactly one from the allowed list.
Return JSON only."""


class BatchLabel(NarrativeLabel):
    cluster: int = Field(description="Number of the cluster this label describes (1-based, as listed).")


class NarrativeLabelBatch(BaseModel):
    labels: list[BatchLabel]


LABEL_BATCH_SYSTEM = LABEL_SYSTEM.replace(
    "labelling ONE cluster of social media posts", "labelling SEVERAL separate clusters of social media posts"
).replace("Return JSON only.", """- Label EVERY cluster listed, each separately, in the order given; "cluster" is its number. Clusters are different
  groups: never mix their posts, and give each its own distinct title.
Return JSON only.""")


_MEDIUM = (r"(?:(?:youtube|telegram|chinese|russian|arabic|english|spanish|taiwanese|indian|american|japanese|"
           r"korean|german|french|ukrainian|many|some|several|most|online|social[- ]media|news)\s+)*"
           r"(?:videos?|comments?|posts?|users?|viewers?|commenters?|channels?|reports?|claims?|messages?|threads?|"
           r"discussions?|creators?|accounts?|people)")
_LEAD = re.compile(r"^(?:" + _MEDIUM + r")\s+(?:that\s+|claim(?:ing)?\s+(?:that\s+)?|say(?:ing)?\s+(?:that\s+)?|"
                   r"allege\s+(?:that\s+)?|alleging\s+(?:that\s+)?|report(?:ing)?\s+(?:that\s+)?|"
                   r"suggest(?:ing)?\s+(?:that\s+)?|argue\s+(?:that\s+)?|assert\s+(?:that\s+)?|insist\s+(?:that\s+)?)",
                   re.I)


_ACCUSE = re.compile(r"^(?:" + _MEDIUM + r")\s+accuse[sd]?\s+(.+?)\s+of\s+(.+)$", re.I)


_DESCRIBE = re.compile(r"^(?:" + _MEDIUM + r")\s+(describe|call|label|dismiss|condemn|brand|portray|denounce|"
                       r"hail|praise|critici[sz]e|mock|ridicule|frame|see|view|paint)(?:s|es|d|ed|led)?\s+(.+?)\s+as\s+(.+)$", re.I)
_PARTICIPLE = {"describe": "described", "call": "called", "label": "labelled", "dismiss": "dismissed",
               "condemn": "condemned", "brand": "branded", "portray": "portrayed", "denounce": "denounced",
               "hail": "hailed", "praise": "praised", "criticise": "criticised", "criticize": "criticized",
               "mock": "mocked", "ridicule": "ridiculed", "frame": "framed", "see": "seen",
               "view": "viewed", "paint": "painted"}
_NOUN = {"request": "Requests for", "ask": "Requests for", "discus": "Discussion of", "debat": "Debate over",
         "prais": "Praise for", "criticiz": "Criticism of", "criticis": "Criticism of", "mock": "Mockery of",
         "question": "Questions over", "celebrat": "Celebration of", "defend": "Defence of", "demand": "Demands for",
         "condemn": "Condemnation of", "predict": "Predictions of", "analy": "Analysis of", "detail": "Details of",
         "attack": "Attacks on", "joke about": "Jokes about", "joke": "Jokes that", "speculate about": "Speculation about",
         "speculate": "Speculation that", "make puns": "Puns", "make jokes": "Jokes", "trade accusations": "Accusations",
         "warn": "Warnings that", "express": "", "share": "", "state": "", "repeat": "", "clarify": "",
         "highlight": "", "note": "", "point out": "", "explain": "", "trace": "", "compare": "Comparisons of",
         "focu": "Focus on", "react to": "Reactions to", "react": "Reactions to", "suggest": "Suggestions that"}
_NOMINAL = re.compile(r"^(?:" + _MEDIUM + r")\s+(requests?|ask(?:s)?\s+for|discuss(?:es)?|debates?|praises?|"
                      r"criticizes?|criticises?|mocks?|questions?|celebrates?|defends?|demands?|condemns?|"
                      r"predicts?|analy[sz]es?|details?|attacks?|jokes?\s+about|jokes?|speculates?\s+about|"
                      r"speculates?|makes?\s+puns|makes?\s+jokes|trades?\s+accusations|warns?|express(?:es)?|"
                      r"shares?|states?|repeats?(?:\s+(?:the\s+)?claims?)?|clarif(?:y|ies)|highlights?|notes?|"
                      r"points?\s+out|explains?|traces?|compares?|focus(?:es)?\s+on|reacts?(?:\s+to)?|suggests?)\b(?:\s+that\b)?", re.I)


def _norm_verb(v: str) -> str:
    """'jokes about' -> 'joke about', 'clarifies' -> 'clarify', 'expresses' -> 'express' (first word only)."""
    words = v.lower().split()
    w = words[0]
    if w.endswith("ies"):
        w = w[:-3] + "y"
    elif w.endswith(("sses", "shes", "ches", "xes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return " ".join([w] + words[1:])


def _noun_for(verb: str):
    v = _norm_verb(verb)
    return next((n for k, n in _NOUN.items() if v.startswith(k)), None)


_AND_VERB = re.compile(r"\band (\w+)\b", re.I)


def _and_verbs(rest: str) -> str:
    """'... return and criticize Rep. Khanna' -> '... return and criticism of Rep. Khanna' (bare verbs only)."""
    def sub(m):
        w = m.group(1)
        if w.lower().endswith("s"):
            return m.group(0)
        n = _noun_for(w)
        ok = n and n.endswith((" of", " for", " on", " over", " about"))
        return f"and {n.lower()}" if ok else m.group(0)
    return _AND_VERB.sub(sub, rest)


def clean_title(title: str) -> str:
    """Safety net after the prompt: "Reports that X" / "YouTube comments claim X" / "Posts say that X" -> "X"."""
    t = (title or "").strip().strip('"').strip()
    m = _ACCUSE.match(t)                     # "Comments accuse X of being Y" -> "X is accused of being Y"
    if m:
        t = f"{m.group(1)} {'are' if m.group(1).lower().endswith(('s and', ' and')) else 'is'} accused of {m.group(2)}"
    m = _DESCRIBE.match(t)                   # "Commenters dismiss X as Y" -> "X dismissed as Y"
    if m:
        t = f"{m.group(2)} {_PARTICIPLE.get(m.group(1).lower(), 'described')} as {m.group(3)}"
    m = _NOMINAL.match(t)                    # "Viewers request X" -> "Requests for X"; "Posts state X" -> "X"
    if m:
        rest = t[m.end():].strip()
        noun = _noun_for(m.group(1))
        if noun is not None and len(rest) >= 8:
            rest = _and_verbs(rest)
            t = f"{noun} {rest}" if noun else rest[:1].upper() + rest[1:]
    m = _LEAD.match(t)
    if m and len(t) - m.end() >= 12:
        t = t[m.end():]
        t = t[:1].upper() + t[1:]
    return t.rstrip(".")


def _central_sentence(text: str) -> str:
    """Deterministic title: a QUOTATION of the most representative post (attributes, never asserts)."""
    sents = textutil.sentences(text) or [text.strip()]
    s = re.sub(r"^[^\w؀-ۿ]+", "", sents[0]).strip()
    s = (s[:86] + "...") if len(s) > 88 else s
    return f"“{s}”"


def _category_deterministic(terms: list[str], texts: list[str]) -> str:
    """Keyword lexicon, matched at word starts (so 'app' does not match 'appreciate')."""
    toks = Counter(textutil.tokens(" ".join(texts)))

    def hits(kw: str) -> int:
        k = textutil.normalize(kw)
        if " " in k:
            return textutil.normalize(" ".join(texts)).count(k)
        return sum(n for t, n in toks.items() if t == k or (len(k) >= 4 and t.startswith(k)))

    scores = {c: sum(hits(k) for k in kws) for c, kws in CATEGORY_LEXICON.items()}
    best = max(scores.items(), key=lambda kv: kv[1])
    return best[0] if best[1] > 0 else "Other"


def _ctfidf_terms(cluster_texts: dict[int, list[str]], top: int = 8) -> dict[int, list[str]]:
    tf = {k: Counter(t for txt in v for t in textutil.tokens(txt) if not t.isdigit() or len(t) > 2)
          for k, v in cluster_texts.items()}
    df = Counter()
    for c in tf.values():
        df.update(set(c))
    n = len(tf)
    out = {}
    for k, c in tf.items():
        total = sum(c.values()) or 1
        scored = {t: (cnt / total) * math.log(1 + n / df[t]) for t, cnt in c.items() if cnt >= 2 or len(c) < 15}
        out[k] = [t for t, _ in sorted(scored.items(), key=lambda kv: -kv[1])[:top]]
    return out


def _topic_tokens(topic: dict) -> set[str]:
    toks: set[str] = set()
    for key in ("keywords", "entities", "hashtags"):
        for t in topic.get(key, []):
            words = textutil.tokens(t)
            toks.update(w for w in words if len(w) >= 3)
            if len(words) > 1:
                toks.add("".join(words))          # "dubai metro" -> "dubaimetro" (hashtag form)
    return toks


def _mentions(text: str, toks: set[str]) -> bool:
    if not toks:
        return True
    words = set(textutil.tokens(text))
    return bool(words & toks) or any(t in w for w in words for t in toks if len(t) >= 6)


def _split_oversized(corpus: Corpus, labels: np.ndarray, thr: float, depth: int = 0) -> np.ndarray:
    """A single-topic investigation embeds everything close together, so one cluster can swallow several distinct
    storylines (e.g. resignation, affair allegation, congressional hearing). Re-cluster any cluster holding more
    than 15% of the content with a tighter threshold, up to two levels deep."""
    if depth >= 2 or len(labels) < 40:
        return labels
    sizes = Counter()
    for u, lab in enumerate(labels):
        sizes[lab] += len(corpus.members_of_uniq[u])
    total = sum(sizes.values())
    next_label = int(labels.max()) + 1
    out = labels.copy()
    for lab, size in sizes.items():
        idx = np.where(labels == lab)[0]
        if size <= max(60, 0.08 * total) or len(idx) < 8:
            continue
        D = np.clip(1.0 - corpus.S[np.ix_(idx, idx)], 0, 2)
        np.fill_diagonal(D, 0)
        sub = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average",
                                      distance_threshold=thr * 0.75).fit_predict(D)
        if len(set(sub)) <= 1:
            continue
        for k, u in enumerate(idx):
            out[u] = next_label + int(sub[k])
        next_label += int(sub.max()) + 1
    if (out != labels).any():
        return _split_oversized(corpus, out, thr * 0.75, depth + 1)
    return out


def adaptive_min_size(n_items: int) -> int:
    """Smallest group reported as a narrative. Small collections keep even single-post storylines;
    large ones require repetition so the narrative list is not flooded with one-off posts."""
    if n_items <= 60:
        return 1
    if n_items <= 150:
        return 2
    return max(3, min(8, math.ceil(0.002 * n_items)))


class Storyline(BaseModel):
    title: str
    post_numbers: list[int]


class Grouping(BaseModel):
    storylines: list[Storyline]


GROUP_SYSTEM = """You group social media posts into storylines (narratives) for an intelligence analyst.
- A storyline is a set of posts that tell the same story or make the same assertion. A storyline may contain ONE post.
- Put each post number in at most one storyline. Leave out posts that are pure chatter with no substance.
- Use only the post numbers given. Titles: neutral, max 10 words, attribute rather than endorse.
Return JSON only."""

LLM_GROUPING_MAX = 80


def llm_group(corpus: Corpus, llm: LLMGateway, topic_desc: str) -> dict[int, int] | None:
    """LLM-formed narratives for small collections. Output is validated: unknown or repeated post numbers are
    discarded; if nothing valid remains, returns None and the caller falls back to clustering."""
    n = len(corpus.uniq_texts)
    if n == 0 or n > LLM_GROUPING_MAX or llm is None or not llm.provider:
        return None
    posts = "\n".join(f"[{i + 1}] {t[:240]}" for i, t in enumerate(corpus.uniq_texts))
    g = llm.structured("narrative_grouping", GROUP_SYSTEM, f"Investigation topic: {topic_desc}\n\nPosts:\n{posts}",
                       Grouping, max_tokens=1500)
    if g is None:
        return None
    used: set[int] = set()
    groups: list[list[int]] = []
    for s in g.storylines:
        members = [k - 1 for k in dict.fromkeys(s.post_numbers) if 1 <= k <= n and (k - 1) not in used]
        if members:
            used.update(members)
            groups.append(members)
    if not groups:
        return None
    first = [min(corpus.by_id[i]["ts"] for u in grp for i in corpus.members_of_uniq[u]) for grp in groups]
    assign = {}
    for key, gi in enumerate(sorted(range(len(groups)), key=lambda x: first[x])):
        for u in groups[gi]:
            for iid in corpus.members_of_uniq[u]:
                assign[iid] = key
    for it in corpus.items:  # forwards inherit their source's narrative
        if it["id"] not in assign and it.get("fwd_from"):
            src = corpus.forward_source(it)
            if src and src["id"] in assign:
                assign[it["id"]] = assign[src["id"]]
    return assign


def cluster(corpus: Corpus, threshold: float | None = None, min_size: int | None = None) -> dict[int, int]:
    """Returns item_id -> cluster key (>=0); unclustered items are omitted."""
    n_u = len(corpus.uniq_texts)
    if n_u == 0:
        return {}
    kind = "embeddings" if corpus.vector_method.startswith("embeddings") else "tfidf"
    thr = threshold if threshold is not None else THRESHOLDS[kind]
    if n_u == 1:
        labels = np.array([0])
    else:
        D = np.clip(1.0 - corpus.S, 0, 2)
        np.fill_diagonal(D, 0)
        labels = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average",
                                         distance_threshold=thr).fit_predict(D)
    labels = _split_oversized(corpus, labels, thr)
    n_items = len(corpus.texts)
    min_size = min_size or adaptive_min_size(n_items)
    size = Counter()
    for u, lab in enumerate(labels):
        size[lab] += len(corpus.members_of_uniq[u])
    keep = {lab for lab, s in size.items() if s >= min_size}
    # Stable cluster keys: order by earliest member
    first_ts = {}
    for u, lab in enumerate(labels):
        if lab in keep:
            for iid in corpus.members_of_uniq[u]:
                ts = corpus.by_id[iid]["ts"]
                first_ts[lab] = min(first_ts.get(lab, ts), ts)
    order = {lab: k for k, lab in enumerate(sorted(keep, key=lambda l: (first_ts[l], l)))}
    assign = {}
    for u, lab in enumerate(labels):
        if lab in keep:
            for iid in corpus.members_of_uniq[u]:
                assign[iid] = order[lab]
    # forwards with no text of their own inherit the source's narrative (confirmed relation)
    for it in corpus.items:
        if it["id"] not in assign and it.get("fwd_from"):
            src = corpus.forward_source(it)
            if src and src["id"] in assign:
                assign[it["id"]] = assign[src["id"]]
    return assign


def _ground_claims(claims: list[str], member_ids: list[int], corpus: Corpus,
                   claim_vecs: np.ndarray | None = None) -> list[dict]:
    """Keep only claims that match actual member posts; attach the matching item ids.

    claim_vecs: embeddings of `claims` in the same space as corpus.X (when the corpus is embedded).
    """
    if not claims:
        return []
    ids = [i for i in member_ids if i in corpus.uniq_of]
    if not ids:
        return []
    if claim_vecs is not None:
        S = claim_vecs @ np.asarray(corpus.X[[corpus.uniq_of[i] for i in ids]]).T
        thr = 0.55
    else:
        from .vectors import sim_matrix, tfidf_matrix
        M = tfidf_matrix(claims + [corpus.texts[i] for i in ids])
        S = sim_matrix(M[: len(claims)], M[len(claims):])
        thr = 0.18
    out = []
    for k, c in enumerate(claims):
        order = np.argsort(-S[k])
        best = float(S[k, order[0]])
        if best >= thr:
            out.append({"text": c, "grounding_score": round(best, 3),
                        "source_item_ids": [ids[j] for j in order[:5] if S[k, j] >= thr]})
    return out


def _representatives(corpus: Corpus, members: list[int]) -> tuple[list[int], dict[int, float]]:
    """Up to 8 representative posts (closest to the centroid, distinct texts, higher engagement on ties) and each
    member's similarity to the centroid."""
    uniq_idx = sorted({corpus.uniq_of[i] for i in members if i in corpus.uniq_of})
    if not uniq_idx:
        return [], {}
    cen = centroid(corpus.X, uniq_idx)
    sims = np.asarray(corpus.X[uniq_idx] @ cen).ravel()
    ranked = [uniq_idx[j] for j in np.argsort(-sims)]
    rep_ids = []
    for u in ranked[:8]:
        mem = corpus.members_of_uniq[u]
        rep_ids.append(max(mem, key=lambda i: (corpus.engagement(corpus.by_id[i]), -i)))
    sims_by_item = {}
    for j, u in enumerate(uniq_idx):
        for iid in corpus.members_of_uniq[u]:
            sims_by_item[iid] = float(sims[j])
    return rep_ids, sims_by_item


def run(conn: sqlite3.Connection, corpus: Corpus, llm: LLMGateway | None, topic_desc: str,
        progress=lambda p, m, unit=None: None) -> dict:
    assign = llm_group(corpus, llm, topic_desc) if llm is not None else None
    grouping = "llm" if assign is not None else "clustering"
    if assign is None:
        assign = cluster(corpus)
    groups: dict[int, list[int]] = defaultdict(list)
    for iid, k in assign.items():
        groups[k].append(iid)
    # Comment-only groups that never mention the topic are audience chatter ("thanks for sharing",
    # "nice video"), not narratives. They stay searchable in the Content Explorer.
    topic_toks = _topic_tokens(corpus.inv.get("topic") or {})
    dropped = 0
    for k in list(groups):
        members = groups[k]
        has_post = any(corpus.by_id[i]["item_type"] in ("tg_message", "yt_video") for i in members)
        on_topic = sum(1 for i in members if _mentions(corpus.texts.get(i, ""), topic_toks)) / len(members)
        if not has_post and on_topic < 0.2:
            for i in members:
                assign.pop(i, None)
            del groups[k]
            dropped += 1
    cluster_texts = {k: [corpus.texts[i] for i in v if i in corpus.texts] for k, v in groups.items()}
    terms = _ctfidf_terms(cluster_texts)
    meta = {"vector_method": corpus.vector_method, "grouping": grouping,
            "min_narrative_size": adaptive_min_size(len(corpus.texts)) if grouping == "clustering" else 1,
            "clusters": len(groups), "clustered_items": len(assign),
            "unclustered_items": len(corpus.items) - len(assign), "labels_llm": 0, "labels_deterministic": 0,
            "ungrounded_claims_dropped": 0, "comment_chatter_groups_dropped": dropped}
    from . import claims as claims_mod

    pending: list[dict] = []
    used_titles: list[str] = []
    ordered = sorted(groups.items(), key=lambda kv: -len(kv[1]))
    prepared = []
    for k, members in ordered:
        rep_ids, sims_by_item = _representatives(corpus, members)
        prepared.append((k, members, rep_ids, sims_by_item))

    # AI titles where they matter: the largest narratives one call each, the next ones several per call, the rest
    # automatic titles from their most central post and distinctive terms. One call per narrative made a month of
    # data (135 narratives) cost ~25 min on the GPU, most of it on small groups of 8-20 posts.
    opts = corpus.inv.get("options") or {}
    ai_max = int(opts.get("ai_label_narratives", AI_LABEL_MAX))
    use_ai = llm is not None and bool(llm.provider)
    n_ai = min(len(prepared), ai_max) if use_ai else 0
    solo = min(n_ai, AI_LABEL_SOLO)
    batches = [list(range(i, min(i + LABEL_BATCH, n_ai))) for i in range(solo, n_ai, LABEL_BATCH)]
    calls = solo + len(batches)
    meta.update(ai_label_limit=ai_max, label_calls=calls, labels_batched=n_ai - solo)
    labels: dict[int, NarrativeLabel | None] = {}
    progress(0.0, f"Titling {len(groups)} narratives ({calls} AI calls)", unit=("label", 0, calls))
    done_calls = 0

    def tick() -> None:
        nonlocal done_calls
        done_calls += 1
        progress(0.9 * done_calls / max(1, calls), f"Narrative titles: AI call {done_calls}/{calls}",
                 unit=("label", done_calls, calls))

    def used_block() -> str:
        return "\n".join(f"- {t}" for t in used_titles[-25:]) or "(none yet)"

    for n in range(solo):
        k, members, rep_ids, _ = prepared[n]
        label = None
        if rep_ids:
            posts = "\n".join(
                f"[{i + 1}] ({corpus.by_id[r]['platform']}, {corpus.by_id[r]['published_at'][:10]}) "
                f"{corpus.texts[r][:500]}" for i, r in enumerate(rep_ids[:8]))
            label = llm.structured("narrative_label", LABEL_SYSTEM,
                                   f"Investigation topic (context only): {topic_desc}\nCategories: {CATEGORIES}\n"
                                   f"Titles already used:\n{used_block()}\n\nPosts in this cluster:\n{posts}",
                                   NarrativeLabel, max_tokens=700)
        labels[n] = label
        if label is not None:
            used_titles.append(label.title.strip()[:140])
        tick()
    for batch in batches:
        blocks = []
        for j, n in enumerate(batch):
            _, members, rep_ids, _ = prepared[n]
            posts = "\n".join(f"  [{i + 1}] {corpus.texts[r][:300]}" for i, r in enumerate(rep_ids[:4]))
            blocks.append(f"Cluster {j + 1} ({len(members)} items):\n{posts}")
        got = llm.structured("narrative_label_batch", LABEL_BATCH_SYSTEM,
                             f"Investigation topic (context only): {topic_desc}\nCategories: {CATEGORIES}\n"
                             f"Titles already used:\n{used_block()}\n\n" + "\n\n".join(blocks),
                             NarrativeLabelBatch, max_tokens=320 * len(batch))
        if got is not None:
            for lab in got.labels:
                if 1 <= lab.cluster <= len(batch) and batch[lab.cluster - 1] not in labels:
                    labels[batch[lab.cluster - 1]] = lab
                    used_titles.append(lab.title.strip()[:140])
        tick()
    if use_ai and n_ai < len(prepared):
        meta["labels_automatic_small"] = len(prepared) - n_ai

    used_titles = []
    for n, (k, members, rep_ids, sims_by_item) in enumerate(prepared):
        label = labels.get(n)
        if label is not None:
            title, summary, category = clean_title(label.title)[:140], label.summary.strip(), label.category
            raw_claims = [c.strip() for c in label.key_claims[:4] if c.strip()]
            method, model = "llm", llm.model_name
            meta["labels_llm"] += 1
        else:
            central = corpus.texts[rep_ids[0]] if rep_ids else ""
            title = _central_sentence(central)
            category = _category_deterministic(terms.get(k, []), cluster_texts.get(k, []))
            accs = {corpus.by_id[i]["account_id"] for i in members}
            summary = (f"{len(members)} items from {len(accs)} accounts. Most representative post: "
                       f"“{central[:220]}”. Distinctive terms: {', '.join(terms.get(k, [])[:6])}.")
            raw_claims = [c["text"] for c in claims_mod.deterministic_claims([corpus.texts[r] for r in rep_ids[:6]])[:4]]
            method, model = "deterministic", None
            meta["labels_deterministic"] += 1
        if title.lower() in {t.lower() for t in used_titles}:      # still a duplicate: disambiguate with terms
            extra = ", ".join(t for t in terms.get(k, [])[:3])
            title = f"{title} ({extra})" if extra else f"{title} (cluster {n + 1})"
        used_titles.append(title)
        pending.append(dict(k=k, members=members, rep_ids=rep_ids, sims=sims_by_item, title=title, summary=summary,
                            category=category, raw_claims=raw_claims, method=method, model=model))

    before = len(pending)
    pending = _merge_similar(pending, corpus, llm)
    meta["merged_near_duplicates"] = before - len(pending)
    meta["clusters"] = len(pending)

    # Grounding: one batched embedding call for all claims (avoids swapping models in VRAM per narrative)
    all_claims = [c for p in pending for c in p["raw_claims"]]
    claim_vecs = None
    if all_claims and llm is not None and corpus.vector_method.startswith("embeddings"):
        claim_vecs = llm.embed(all_claims)
    offset = 0
    for p in pending:
        cv = claim_vecs[offset: offset + len(p["raw_claims"])] if claim_vecs is not None else None
        offset += len(p["raw_claims"])
        p["grounded"] = _ground_claims(p["raw_claims"], p["members"], corpus, cv)
        meta["ungrounded_claims_dropped"] += len(p["raw_claims"]) - len(p["grounded"])
        _insert(conn, corpus, p, terms)
    conn.commit()
    return meta


def _merge_similar(pending: list[dict], corpus: Corpus, llm: LLMGateway | None) -> list[dict]:
    """Merge narratives that tell the same story (e.g. the same event discussed in news posts and in comments).
    Both the CONTENT (cluster centroids) and the LABELS must agree, so a lookalike title alone never merges
    unrelated groups."""
    if len(pending) < 2:
        return pending
    embedded = corpus.vector_method.startswith("embeddings")
    cents = []
    for p in pending:
        idx = sorted({corpus.uniq_of[i] for i in p["members"] if i in corpus.uniq_of})
        cents.append(centroid(corpus.X, idx) if idx else None)
    tvecs = llm.embed([p["title"] for p in pending]) if (embedded and llm is not None) else None
    c_thr, t_thr = (0.80, 0.85) if embedded else (0.55, 0.5)
    alive = list(range(len(pending)))                     # pending is ordered largest first
    for i in range(len(pending)):
        if i not in alive or cents[i] is None:
            continue
        for j in range(i + 1, len(pending)):
            if j not in alive or cents[j] is None:
                continue
            csim = float(np.dot(cents[i], cents[j]))
            if tvecs is not None:
                tsim = float(tvecs[i] @ tvecs[j])
            else:
                a, b = set(textutil.tokens(pending[i]["title"])), set(textutil.tokens(pending[j]["title"]))
                tsim = len(a & b) / max(1, len(a | b))
            if csim >= c_thr and (tsim >= t_thr or csim >= 0.92):
                pi, pj = pending[i], pending[j]
                pi["members"] = pi["members"] + pj["members"]
                pi["sims"] = {**pj["sims"], **pi["sims"]}
                pi["rep_ids"] = (pi["rep_ids"] + [r for r in pj["rep_ids"] if r not in pi["rep_ids"]])[:8]
                pi["raw_claims"] = list(dict.fromkeys(pi["raw_claims"] + pj["raw_claims"]))[:6]
                pi.setdefault("merged_titles", []).append(pj["title"])
                alive.remove(j)
    return [pending[i] for i in alive]


AUDIENCE_TYPES = ("yt_comment", "yt_reply")


def engagement_breakdown(items: list[dict]) -> dict:
    """Only metrics the platforms actually expose; None when no item reports that metric."""
    def total(key, pred=lambda i: True):
        vals = [i.get(key) for i in items if pred(i) and i.get(key) is not None]
        return sum(vals) if vals else None
    comments = [x for x in (total("comment_count"), total("reply_count")) if x is not None]
    out = {"views": total("views"), "likes_reactions": total("likes"), "forwards": total("forwards"),
           "comments_replies": sum(comments) if comments else None,
           "items_with_metrics": sum(1 for i in items if any(i.get(k) is not None for k in
                                                              ("views", "likes", "forwards", "comment_count", "reply_count")))}
    out["interactions"] = sum(v for k, v in out.items() if k in ("likes_reactions", "forwards", "comments_replies") and v)
    return out


def _insert(conn: sqlite3.Connection, corpus: Corpus, p: dict, terms: dict) -> None:
    k, members, rep_ids = p["k"], p["members"], p["rep_ids"]
    its = [corpus.by_id[i] for i in members]
    plat = Counter(i["platform"] for i in its)
    daily = Counter(i["published_at"][:10] for i in its)
    days = sorted(daily)
    last_day = days[-1] if days else None
    prev = [daily[d] for d in days[:-1]]
    prev_mean = (sum(prev) / len(prev)) if prev else 0
    kind = "audience" if all(i["item_type"] in AUDIENCE_TYPES for i in its) else "storyline"
    eng = engagement_breakdown(its)
    if kind == "audience":
        p["category"] = "Audience discussion"
    trend = {"kind": kind, "engagement": eng, "merged_titles": p.get("merged_titles", []),
             "daily": dict(sorted(daily.items())),
             "emerging": bool(last_day and daily[last_day] >= 3 and daily[last_day] >= 2 * max(prev_mean, 0.5)),
             "last_day_count": daily.get(last_day, 0) if last_day else 0, "prev_daily_mean": round(prev_mean, 2)}
    cur = conn.execute(
        """INSERT INTO narratives(investigation_id, cluster_key, title, summary, category, key_claims, top_terms,
               method, model, size, first_seen, last_seen, platforms, engagement, trend, representative_ids)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (corpus.inv["id"], k, p["title"], p["summary"], p["category"], dumps(p["grounded"]),
         dumps(terms.get(k, [])), p["method"], p["model"], len(members), min(i["published_at"] for i in its),
         max(i["published_at"] for i in its), dumps(dict(plat)), eng["interactions"],
         dumps(trend), dumps(rep_ids[:6])))
    nid = cur.lastrowid
    conn.executemany("INSERT INTO narrative_items(narrative_id, item_id, similarity) VALUES (?,?,?)",
                     [(nid, i, p["sims"].get(i)) for i in members])
