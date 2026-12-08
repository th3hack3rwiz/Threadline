"""Re-decide verdicts: re-apply the verdict RULES to an investigation's stored claims and evidence, without any search
or AI call (seconds instead of a re-check). Used after a rule change: API POST /api/investigations/{id}/redecide,
header button "Re-decide verdicts", and scripts/redecide_claims.py.

Stances already given by the judge are kept; only the deterministic layers run again: fact-check context rules,
reported-speech refutation, "no evidence" wording, hedged headlines, names guard, label rules, checkability rules,
misattribution demotion, decide(), unconfirmed details and the local-judge cap (not applied when the user chose the
local judge for the run).
"""
from __future__ import annotations

import json

from . import claims as C
from ..db import dumps


def _headline_rules(text: str, ev: list[dict]) -> None:
    for e in ev:
        if e.get("kind") == "fact_check" and e.get("stance_method") == "published fact-check rating":
            why = C.factcheck_context_only(text, e.get("reviewed_claim") or "")
            if why:
                e["stance"], e["stance_method"] = "mentions", why
            continue
        if (e.get("kind") == "news_report" and e.get("stance") == "contradicts"
                and C.REPORTED_SPEECH.search(text) and not C.SPEECH_DENIAL.search(e.get("title") or "")):
            e["stance"], e["stance_method"] = "mentions", "rule: a reported statement is refuted only by a denial/misquote"
            continue
        if (e.get("kind") == "news_report" and e.get("stance") == "undermines"
                and (e.get("stance_method") or "").startswith("llm:")
                and not C.NO_EVIDENCE.search(" ".join(x for x in (e.get("title"), e.get("snippet"),
                                                                   e.get("article_excerpt")) if x))):
            e["stance"], e["stance_method"] = "mentions", "rule: the document does not say that no evidence was found"
            continue
        if e.get("kind") != "news_report" or e.get("stance") in ("contradicts", "undermines"):
            continue
        title = e.get("title") or ""
        full = " ".join(x for x in (title, e.get("snippet") or "", e.get("article_excerpt") or "") if x)
        # like the pipeline: read the sentence the judge quoted (headline, summary or article), not only the headline
        judged = title + (f" — {e['snippet']}" if e.get("snippet") else "")             + (f" [Article: {e['article_excerpt']}]" if e.get("article_excerpt") else "")
        quoted = C.guard_text(title, judged, e.get("quote") or "")
        if (e.get("stance") in ("supports", "partially_supports") and C.hedges_claim(text, quoted)
                and not C.ALLEGATION.search(text)):
            e["stance"], e["stance_method"] = "mentions", "rule: the headline hedges the claim (alleged / scare quotes)"
            continue
        if e.get("stance") in ("supports", "partially_supports"):
            acc = C.accusation_absent(text, full)
            if acc:
                e["stance"], e["stance_method"] = "mentions", (e.get("stance_method") or "") +                     f"; rule: the document does not state the accusation ({acc})"
                continue
            fm = C.figure_mismatch(text, quoted if e.get("quote") else title)
            if fm:
                e["stance"], e["stance_method"] = "mentions", (e.get("stance_method") or "") + f"; rule: different figure ({fm})"
                continue
        if e.get("stance") in C.DECIDING_STANCES and C.names_absent(text, full):
            e["stance"], e["stance_method"] = "mentions", "rule: the document names none of the claim's names"
            continue
        if C.no_evidence_for_label(text, title):
            e["stance"], e["stance_method"] = "undermines", "rule: headline reports no evidence for the claim's label"
        elif (e.get("stance") == "misattributed" and (e.get("stance_method") or "").startswith("rule:")
              and not C.label_applied_elsewhere(text, title)):
            e["stance"], e["stance_method"] = "mentions", "rule: the label rule no longer applies (re-checked)"


def redecide(conn, inv_id: int, write: bool = True) -> dict:
    """Returns {"claims": n, "changed": [{id, text, before, after, confidence_before, confidence_after, explanation}]}."""
    meta = json.loads(conn.execute("SELECT analysis_meta FROM investigations WHERE id=?", (inv_id,)).fetchone()[0] or "{}")
    sources = (meta.get("claims") or {}).get("sources_searched") or ["Google Fact Check Tools API",
                                                                      "Google News + Bing News (RSS search)"]
    changed, n = [], 0
    for r in conn.execute("SELECT id, text, item_ids, check_worthy, verdict, confidence, explanation, evidence "
                          "FROM claims WHERE investigation_id=?", (inv_id,)).fetchall():
        n += 1
        ev = json.loads(r["evidence"] or "[]")
        ids = json.loads(r["item_ids"] or "[]")
        dates = sorted(x[0] for x in conn.execute(
            f"SELECT published_at FROM items WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall() if x[0]) if ids else []
        cw = bool(r["check_worthy"])
        nc = ""
        rule = C.checkability_reason(r["text"])
        if cw and rule:
            cw, nc = False, rule
        elif not cw and r["explanation"].startswith("Not assessed: "):
            nc = r["explanation"][len("Not assessed: "):].split(". No verdict")[0]
        _headline_rules(r["text"], ev)
        C.demote_misattribution(r["text"], ev)
        v, c, x = C.decide(ev, cw, sources, post_dates=dates, not_checkable=nc, claim_text=r["text"])
        v, c, x = C.unconfirmed_details(r["text"], ev, v, c, x)
        if (v, round(c, 2)) != (r["verdict"], round(r["confidence"], 2)):
            changed.append({"id": r["id"], "text": r["text"], "before": r["verdict"], "after": v,
                            "confidence_before": round(r["confidence"], 2), "confidence_after": round(c, 2),
                            "explanation": x})
        if write:
            label = "High" if c >= 0.75 else "Medium" if c >= 0.55 else "Low"
            conn.execute("UPDATE claims SET verdict=?, confidence=?, confidence_label=?, explanation=?, check_worthy=?, "
                         "evidence=? WHERE id=?", (v, c, label, x, 1 if cw else 0, dumps(ev), r["id"]))
    if write:
        conn.commit()
    return {"claims": n, "changed": changed}
