"""Narrative assessment: which reliability bucket a narrative falls into, and WHY.

Derived only from the narrative's assessed claims and the evidence documents behind their verdicts (never from an
LLM's opinion), so every sentence of the explanation points to a claim and to the outlets or fact-checks that
decided it. Computed at query time, so it always matches the current claim verdicts.
"""
from __future__ import annotations

import re

from .outlets import canonical

BAD = ("Contradicted", "Potentially Misleading")

# fallback without an AI answer: narrative titles that clearly reject or doubt what they discuss
SKEPTIC_TITLE = re.compile(
    r"(?i)\b(?:demands?|calls?|requests?)\s+for\s+(?:evidence|proof)|\bdismiss(?:ed|es)?\b|\bbaseless\b|\bunfounded\b|"
    r"\bunproven\b|\bdebunk|\brebut|\brefut|\bscepti|\bskepti|\bdoubts?\s+(?:about|over|on)\b|\bno\s+evidence\b|"
    r"\bdefen[cs]e\s+of\b.*\bagainst\b|\bdefend\w*\b.*\bagainst\b")


def title_stance(title: str) -> str | None:
    return "questions" if title and SKEPTIC_TITLE.search(title) else None



BUCKETS = {
    "misleading": {"label": "Contains false or misleading claims", "tone": "critical"},
    "pushback": {"label": "Pushes back on a misleading claim", "tone": "good"},
    "supported": {"label": "Supported by credible reporting", "tone": "good"},
    "partly": {"label": "Partly supported", "tone": "partly"},
    "unverified": {"label": "Not enough information", "tone": "neutral"},
    "opinion": {"label": "Opinion and reaction", "tone": "muted"},
    "none": {"label": "Not assessed", "tone": "muted"},
    "offtopic": {"label": "Off-topic / spam", "tone": "muted"},
    "side": {"label": "Side discussion (not about the topic)", "tone": "muted"},
}

VERDICT_RANK = {"Contradicted": 0, "Potentially Misleading": 1, "Supported": 2, "Unverified": 3,
                "Insufficient Information": 4}


def _quote(t: str, n: int = 160) -> str:
    t = t.strip().rstrip(".")
    return f"“{t[:n].rstrip()}…”" if len(t) > n else f"“{t}”"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _join(names: list[str]) -> str:
    names = [n for n in names if n]
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _sources(c: dict, limit: int = 4) -> list[dict]:
    """The documents behind a claim's verdict: those that decided it; for Unverified claims, the outlets that only
    discuss it (as an allegation or without stating it as fact)."""
    ev = [e for e in (c.get("evidence") or []) if e.get("kind") != "corpus_contradiction"]
    if c["verdict"] in ("Supported", "Contradicted", "Potentially Misleading"):
        picked = [e for e in ev if e.get("decisive")] or [e for e in ev if e.get("agrees_with_verdict")]
        role = "decided the verdict"
    elif c["verdict"] in ("Unverified", "Insufficient Information") and c.get("check_worthy"):
        picked = [e for e in ev if e.get("stance") == "mentions"] or \
                 [e for e in ev if e.get("stance") in ("supports", "contradicts", "partially_supports", "misattributed", "undermines")]
        role = "discusses it, not as established fact"
    else:
        return []
    # strongest documents first: fact-checks, then outlets on the recognised list, then the rest
    def rank(e: dict) -> tuple:
        return (e.get("kind") != "fact_check", not canonical(e.get("source_name") or e.get("outlet")), e.get("date") or "")
    out, seen = [], set()
    for e in sorted(picked, key=rank):
        name = e.get("source_name") or e.get("outlet") or "Unknown source"
        if name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "title": e.get("title") or e.get("quote") or e.get("reviewed_claim") or "",
                    "url": e.get("url"), "item_id": e.get("item_id"), "date": e.get("date"), "kind": e.get("kind"),
                    "stance": e.get("stance"), "rating": e.get("rating"), "role": role,
                    "outlet": e.get("source_name") or e.get("outlet"), "snippet": e.get("snippet"), "article_excerpt": e.get("article_excerpt"), "quote": e.get("quote"),
                    "stance_method": e.get("stance_method"), "origin": e.get("origin"), "decisive": e.get("decisive"),
                    "reviewed_claim": e.get("reviewed_claim"), "claimant": e.get("claimant"), "search": e.get("search"),
                    "recognised": e.get("kind") == "fact_check" or bool(canonical(e.get("source_name") or e.get("outlet")))})
        if len(out) >= limit:
            break
    return out


def _who(c: dict) -> str:
    names = [s["name"] for s in _sources(c, 3)]
    return f" ({_join(names)})" if names else ""


SELECTION_RULE = ("the largest narratives that together hold 90% of the narrative posts (at least the 30 largest), "
                  "plus smaller narratives seen on both platforms")


def narrative_assessment(claims: list[dict], checked: bool | None = None, title: str = "") -> dict:
    """claims: rows of the claims table for one narrative (verdict, text, check_worthy, explanation, evidence,
    narrative_stance). checked: whether the narrative was in this run's fact-check selection (None = unknown, older
    runs). title: the narrative title (fallback for the stance when the AI judge gave none)."""
    if isinstance(checked, str) and checked.startswith("off_topic"):
        reason = checked.split(":", 1)[1] if ":" in checked else ""
        return {**BUCKETS["offtopic"], "bucket": "offtopic", "counts": {},
                "summary": ("Classified as “Off-topic / spam” because the AI judge found these posts unrelated to the "
                            "investigation topic" + (f" ({reason.rstrip('.')})" if reason else "") +
                            ". They carry the topic's hashtag or keyword but are not about it, so no claims were "
                            "extracted or fact-checked."), "points": []}
    if isinstance(checked, str) and checked.startswith("side"):
        reason = checked.split(":", 1)[1] if ":" in checked else ""
        return {**BUCKETS["side"], "bucket": "side", "counts": {},
                "summary": ("Not fact-checked: these posts are mainly about other matters, and the investigation topic "
                            "appears only in passing" + (f" ({reason.rstrip('.')})" if reason else "") +
                            ". They were collected by the search and stay in the results as context, but their claims "
                            "are not part of this investigation's fact-check."), "points": []}
    if not claims:
        if checked is False:
            why = ("Not assessed: this narrative was not in the fact-check selection. Claims are checked for "
                   f"{SELECTION_RULE}; this one is smaller and seen on one platform only.")
        elif checked:
            why = ("Not assessed: this narrative was searched for claims, but its representative posts contain no "
                   "factual statement that could be checked.")
        else:
            why = ("Not assessed: no claims were assessed for this narrative. Claims are checked for "
                   f"{SELECTION_RULE}, and only when their representative posts contain a factual statement.")
        return {**BUCKETS["none"], "bucket": "none", "counts": {}, "summary": why, "points": []}
    cs = sorted(claims, key=lambda c: (VERDICT_RANK.get(c["verdict"], 9), -len(c.get("item_ids") or [])))
    # checkable = claims that were assessed; "Insufficient Information" on a check-worthy claim = assessed, but the
    # documents found were not enough to decide (older runs called this "Unverified")
    checkable = [c for c in cs if c["check_worthy"]]
    bad = [c for c in checkable if c["verdict"] in BAD]
    sup = [c for c in checkable if c["verdict"] == "Supported"]
    # how the narrative's posts treat each claim: a narrative that QUESTIONS a false or misleading claim is pushing
    # back on it. The AI judge reads sample posts; a clearly sceptical narrative title (written from more posts) also
    # counts when the judge gave no answer or only "reports" - never against an "asserts" answer. (The reverse -
    # posts rejecting a Supported claim - is NOT used: on Jensen the judge read "clarify the figure is hypothetical"
    # and "debate the legality" as rejecting, which would have marked accurate narratives misleading.)
    def questioned(c: dict) -> bool:
        st = c.get("narrative_stance")
        return st == "questions" or (st in (None, "reports") and title_stance(title) == "questions")
    pushback = [c for c in bad if questioned(c)]
    bad = [c for c in bad if c not in pushback]
    unv = [c for c in checkable if c["verdict"] in ("Unverified", "Insufficient Information")]
    opinions = [c for c in cs if c not in checkable]
    n = len(checkable)
    counts = {v: sum(1 for c in cs if c["verdict"] == v) for v in VERDICT_RANK if any(c["verdict"] == v for c in cs)}

    if bad:
        bucket = "misleading"
        parts = [f"{_quote(c['text'])} is {c['verdict'].lower()}"
                 f"{' (outdated: the situation changed after it was first reported)' if (c.get('explanation') or '').startswith('Outdated') else ''}"
                 f"{_who(c)}" for c in bad[:2]]
        lead = (("its only checkable claim is" if n == 1 else
                 f"{len(bad)} of its {n} checkable claims {'is' if len(bad) == 1 else 'are'}") +
                " rated false or misleading by the retrieved evidence: " + "; ".join(parts) + ".")
        if sup:
            lead += (f" {_plural(len(sup), 'other claim')} {'is' if len(sup) == 1 else 'are'} supported by "
                     f"independent reporting, so the narrative mixes accurate and misleading statements.")
    elif pushback:
        bucket = "pushback"
        c = pushback[0]
        lead = (f"its posts question or reject {_quote(c['text'])}, which the retrieved evidence rates "
                f"{c['verdict'].lower()}{_who(c)}"
                + (f" (and {len(pushback) - 1} more such claim{'s' if len(pushback) > 2 else ''})" if len(pushback) > 1 else "")
                + ": the narrative pushes back on the claim rather than spreading it.")
        if sup:
            lead += f" {_plural(len(sup), 'other claim')} {'is' if len(sup) == 1 else 'are'} supported by independent reporting."
    elif sup and not unv:
        bucket = "supported"
        outlets = sorted({s["name"] for c in sup for s in _sources(c, 4)})
        lead = (f"{'Its only checkable claim is' if n == 1 else f'All {n} of its checkable claims are'} reported as "
                f"fact by at least two independent outlets ({_join(outlets[:5])}"
                f"{f' and {len(outlets) - 5} more' if len(outlets) > 5 else ''}): "
                + "; ".join(_quote(c["text"]) for c in sup[:3]) + ".")
    elif sup:
        bucket = "partly"
        lead = (f"{len(sup)} of its {_plural(n, 'checkable claim')} {'is' if len(sup) == 1 else 'are'} confirmed by "
                f"independent outlets — " + "; ".join(f"{_quote(c['text'])}{_who(c)}" for c in sup[:2]) +
                (". The other claim" if len(unv) == 1 else f". The other {len(unv)} claims") +
                " could not be confirmed by a fact-check or by two independent outlets"
                + (f": {_quote(unv[0]['text'])}." if len(unv) == 1 else f", e.g. {_quote(unv[0]['text'])}."))
    elif unv:
        bucket = "unverified"
        def stances(c: dict) -> set:
            return {s.get("stance") for s in _sources(c)}
        discussed = [c for c in unv if "mentions" in stances(c)]
        single = [c for c in unv if c not in discussed and stances(c) & {"supports", "contradicts", "partially_supports"}]
        lead = ((f"its only checkable claim, {_quote(unv[0]['text'])}, is not" if n == 1 else
                 f"none of its {n} checkable claims is") +
                " confirmed or refuted by a published fact-check or by at least two independent outlets reporting it "
                "as fact.")
        if discussed:
            c = discussed[0]
            lead += (" News outlets discuss it only as an allegation or without stating it as fact"
                     f"{_who(c)}." if n == 1 else
                     f" News outlets discuss {len(discussed)} of them only as an allegation or without stating them as "
                     f"fact — e.g. {_quote(c['text'])}{_who(c)}.")
        if single:
            c = single[0]
            lead += (f" Only one outlet reports it{_who(c)}; a verdict needs two independent outlets." if n == 1 else
                     f" {_plural(len(single), 'claim')} {'is' if len(single) == 1 else 'are'} reported by a single "
                     f"outlet only — e.g. {_quote(c['text'])}{_who(c)}; a verdict needs two independent outlets.")
        lead += " Not enough information is not a finding that the claims are false."
    else:
        bucket = "opinion"
        lead = (f"Its posts make no checkable factual claim: the {_plural(len(opinions), 'statement')} extracted "
                f"{'is an opinion, reaction or vague remark' if len(opinions) == 1 else 'are opinions, reactions or vague remarks'}"
                f" (e.g. {_quote(opinions[0]['text'])}), so there is nothing a document could confirm or refute.")
    if opinions and bucket != "opinion":
        lead += f" {_plural(len(opinions), 'further statement')} {'is' if len(opinions) == 1 else 'are'} opinion and not assessed."

    points = []
    for c in cs:
        points.append({"claim_id": c["id"], "text": c["text"], "verdict": c["verdict"],
                       "narrative_stance": "questions" if c in pushback else c.get("narrative_stance"),
                       "confidence_label": c.get("confidence_label"), "check_worthy": bool(c["check_worthy"]),
                       "reason": (c.get("explanation") or "").strip(), "sources": _sources(c)})
    return {**BUCKETS[bucket], "bucket": bucket, "counts": counts,
            "summary": f"Classified as “{BUCKETS[bucket]['label']}” because {lead[0].lower() + lead[1:]}",
            "points": points}
