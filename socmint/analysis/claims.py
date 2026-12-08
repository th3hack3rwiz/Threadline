"""Claim extraction and evidence-based assessment.

Pipeline per investigation:
 1. Extract check-worthy factual claims from each narrative's representative posts
    (LLM with schema validation; deterministic sentence heuristics as fallback). Opinions, questions and
    calls to action are not claims.
 2. Detect framing features (urgency, unverified attribution, cover-up language, exaggeration...)
    with transparent lexicons; the LLM may add flags, each recorded with its source.
 3. Retrieve evidence:
      a. fact-check records (Google Fact Check Tools API in live mode; synthetic records in demo mode),
      b. statements by analyst-designated REFERENCE sources in the collected data (e.g. official channels),
      c. conflicting statements elsewhere in the collected data (shown for context, never decisive).
 4. Stance of each evidence document towards the claim: LLM (must quote the evidence verbatim; the quote is
    verified) or a lexical heuristic, clearly labelled. Fact-check ratings are used as published.
 5. Verdict from explicit rules over the evidence (see `decide`). The LLM's own opinion is never evidence:
    without a retrieved document, a claim cannot be Supported, Contradicted or Potentially Misleading.
"""
from __future__ import annotations

import json
import re
import threading
import sqlite3
import time
import unicodedata
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from .. import textutil
from ..config import settings
from ..db import dumps, rows
from ..llm import LLMGateway
from .corpus import Corpus
from .outlets import account_outlet, canonical, outlet_key
from .vectors import sim_matrix, tfidf_matrix

# Four verdicts (user decision 2026-12-08): a claim is Supported, Contradicted, Potentially Misleading, or there is
# Insufficient Information to assess it. "Unverified" is no longer produced (older stored claims may still carry it).
VERDICTS = ["Supported", "Contradicted", "Potentially Misleading", "Insufficient Information"]
INSUFFICIENT = "Insufficient Information"
# kept in stance_method when the judge said a headline covers THIS claim only as an allegation, suspicion or denial
JUDGE_ALLEGATION_NOTE = "judge: covers the claim only as an allegation or denial"
# added by confirm_allegations when a second, focused judge question confirms it is the SAME assertion as the claim
SAME_ASSERTION_NOTE = "same assertion confirmed"

ALLEGATION_MATCH_SYSTEM = """You compare a CLAIM with news HEADLINES. Each headline reports that someone alleges,
suspects, asks or denies something. Return the numbers of the headlines whose allegation, question or denial is about
THE SAME assertion the claim states: the same subject doing the same thing. Do NOT select a headline about a related
but different assertion, or about the opposite assertion.
Examples:
CLAIM "The mayor took bribes" + "Mayor denies taking bribes from contractor" -> same (select).
CLAIM "City funds paid for the mayor's house" + "Mayor denies knowing donors paid for his house" -> different (donors
are not city funds; do not select).
CLAIM "The shipment was legal" + "Firm accused of illegal shipment" -> opposite assertion (do not select).
CLAIM "The company disclosed that regulators approved the deal" + "CEO denies special treatment by regulators" ->
different (do not select).
Answer JSON {"matches": [numbers]}; an empty list if none."""


def asserts_as_fact(claim: str) -> bool:
    """The claim states something as established fact: not hedged ("alleged", "reportedly"), not reported speech,
    not a report of an accusation, not a question and not itself a denial."""
    return bool(claim) and "?" not in claim and not ALLEGATION.search(claim) and not REPORTED_SPEECH.search(claim) \
        and not ACCUSED_CLAIM.search(claim) and not NO_EVIDENCE.search(claim) and not NEGATION.search(claim)
FRAMING = ["urgency_or_alarm", "unverified_attribution", "conspiracy_or_cover_up", "exaggeration",
           "causal_speculation", "emotional_language", "missing_context"]

FRAMING_LEXICON = {
    "urgency_or_alarm": ["urgent", "share before", "before they delete", "do not drink", "spread the word",
                         "share this", "act now", "exposed", "عاجل", "تحذير", "انشروا"],
    "unverified_attribution": ["insiders say", "sources say", "sources claim", "they say", "i heard", "heard that",
                               "people are saying", "مصادر", "يقولون"],
    "conspiracy_or_cover_up": ["covering it up", "cover-up", "cover up", "hiding", "they don't want you", "wake up",
                               "the real reason", "lying to us", "تخفي", "يخفون", "تستر"],
    "exaggeration": ["triple", "everyone", "all of", "never", "100%", "massive", "ستتضاعف"],
    "causal_speculation": ["to justify", "because of the", "the real reason", "that's why", "لتبرير"],
    "emotional_language": ["poisoned", "liars", "disgrace", "shameful", "terrifying", "scary", "كذابين"],
}

NEG_CUES = ["false", "no ", "not ", "deny", "denies", "denied", "untrue", "incorrect", "fake", "baseless",
            "nobody", "none ", "never", "misleading", "غير صحيح", "لا ", "نفت", "ينفي", "كاذب"]

CHECKWORTHY_CUES = re.compile(
    r"\d|%|\b(was|were|is|are|has|have|had|will|caused|killed|died|hospitali[sz]ed|closed|shut|attack|hacked|"
    r"contaminated|announced|confirmed|arrested|banned|increase|rise|triple|double)\b|"
    r"(تم|أعلن|اعلن|تسبب|ارتفاع|مغلقة|ملوثة|المستشفى)", re.I)
NON_CLAIM = re.compile(r"\?|؟|^(please|thank|thanks|watch|share|stock up|do not|don't|buy|subscribe|follow)\b|"
                       r"\b(i think|i feel|in my opinion|imo|i believe)\b", re.I)


# Vague statements cannot be checked against any document ("celebrated by some people").
VAGUE = re.compile(r"\b(some|many|several|a lot of|most|certain)\s+(people|users|viewers|fans|critics|observers|"
                   r"commenters|experts|analysts)\b|\b(?:was|were|is|are|has been)\s+(?:celebrated|praised|critici[sz]ed|"
                   r"mocked|loved|hated)\b(?!\s+by\s+[A-Z])|"
                   r"\b(?:revealed|said|told|knew|explained|exposed|admitted|confessed|did)\s+(?:everything|"
                   r"it all|all of it|something|anything)\s*[.!]?$|"
                   r"\b(?:is|was|are)\s+(?:the|a|an)\s+(?:real\s+)?(?:boss|man|goat|g\.o\.a\.t\.?|king|queen|legend|"
                   r"genius|best|greatest|real deal)\s*[.!]?$", re.I)
NUMBER = re.compile(r"\d[\d,.]*")
# "A person is confirmed to be a spy", "This person laundered chips": the extraction lost the subject, so no
# document can be matched to it.
GENERIC_SUBJECT = re.compile(r"^\s*(?:a|an|this|that|some|the)\s+(?:person|man|woman|guy|girl|lady|individual|someone|people|spy|agent|official)\b|^\s*(?:someone|somebody|they|he|she|this|it)\s", re.I)


def ungrounded_numbers(claim: str, sources: list[str]) -> list[str]:
    """Numbers/dates in the claim that appear in none of its source posts (a sign the model invented them)."""
    # decimal points are kept ("1.7" must not ground "7"); thousands separators are dropped
    src = re.sub(r"(?<=\d),(?=\d)", "", unicodedata.normalize("NFKC", " ".join(sources)).lower())
    src = re.sub(r"\s+", " ", src)
    bad = []
    for m in NUMBER.finditer(claim):
        n = m.group(0)
        k = re.sub(r"(?<=\d),(?=\d)", "", n).rstrip(".,")
        if not k:
            continue
        # "lost 7 trillion" is not grounded by "1.7 trillion" or "7%": token boundaries, and the same scale word
        unit = SCALE.match(claim[m.start() + len(n.rstrip(".,")):])
        word = (unit.group(1) or unit.group(2)).lower() if unit else ""
        tail = (r"\s*(?:" + SCALE_ALIASES.get(word, re.escape(word)) + ")") if unit else r"(?![\d]|\.\d)"
        if not re.search(r"(?<![\d.])" + re.escape(k) + tail, src):
            bad.append(n.rstrip(".,") + (" " + word if unit and word != "%" else word))
    return bad


SCALE = re.compile(r"\s*(trillion|billion|million|thousand|percent|tn|bn|mn)\b|\s*(%)", re.I)
SCALE_ALIASES = {"trillion": "trillion|tn|t\\b", "tn": "trillion|tn", "billion": "billion|bn|b\\b",
                 "bn": "billion|bn", "million": "million|mn|m\\b", "mn": "million|mn",
                 "percent": "percent|%|per cent", "%": "%|percent|per cent", "thousand": "thousand|k\\b"}


SPEAKER = re.compile(r"^\s*[A-Z][A-Za-z]{0,2}\s*:\s+")      # transcript speaker labels: "J: Jensen is ..."
SPLIT_NUMBER = re.compile(r"\b(\d+):(\d+)\b")
MID_SPEAKER = re.compile(r"(?<=\s)[A-Z]:\s+(?=[A-Z])")       # label inside the sentence: "met at D: Denny's"


def tidy_claim(claim: str, sources: list[str]) -> str:
    """Remove transcript speaker labels and repair numbers the model split with a colon ("2:025" -> "2025",
    "1:00%" -> "100%") when only the joined form occurs in the source posts."""
    claim = MID_SPEAKER.sub("", SPEAKER.sub("", claim.strip()))
    raw = " ".join(sources)
    src = textutil.normalize(raw).replace(",", "")

    def fix(m: re.Match) -> str:
        joined = m.group(1) + m.group(2)
        return joined if (joined in src and m.group(0) not in raw) else m.group(0)
    return SPLIT_NUMBER.sub(fix, claim)


NORMATIVE = re.compile(r"\b(should|must|had better|ought to|need(?:s)? to|deserves?|it is time to)\b", re.I)


ALLEGATION = re.compile(r"\b(suspect(?:ed)?|alleg(?:ed|edly|ation|ations)|accus(?:ed|es|ation)|reportedly|"
                        r"rumou?r(?:ed|s)?|claims?|denies|denied|deny|probe|investigat(?:ed|ion|ing))\b", re.I)


NO_EVIDENCE = re.compile(r"\b(no (?:verified |credible |hard |real )?(?:evidence|proof)|not (?:been )?(?:proven|confirmed)|"
                         r"unproven|unsubstantiated|without (?:any )?evidence|"
                         r"(?:has|have|had)(?:n't| not) (?:yet )?(?:concluded|determined|established|found)|"
                         r"no (?:conclusion|finding)s? that)\b", re.I)
# the accusation is the claim's MAIN assertion ("X is accused of ...", "allegations that ..."), not a hedged detail
# ("admitted an affair with a woman allegedly linked to ...")
ACCUSED_CLAIM = re.compile(r"\b(?:is|are|was|were|be|been|being|stands?|remains?)\s+(?:\w+\s+)?(?:accused|suspected|alleged)\b|"
                           r"\b(?:accus(?:ed|es|ations?)|allegations?|claims?|rumou?rs?|suspicions?)\s+(?:of|that|about)\b|"
                           r"^\s*(?:allegedly|reportedly|rumou?red)\b", re.I)
DENIAL = re.compile(r"\b(denies|denied|deny|rejects?|rejected|dismiss(?:es|ed)?)\b", re.I)


COUNTER = re.compile(r"\b(no evidence|no proof|not (?:a |an )?spy|(?:has|have|had)(?:n't| not) (?:yet )?(?:concluded|determined|established)|denies|denied|deny|false(?:ly)?|debunk\w*|"
                     r"unfounded|baseless|unproven|not true|fake|hoax|misleading|retract\w*|cleared|doubts?|"
                     r"casts? doubt|disputes?|rejects?|rejected)\b", re.I)


REACTION = re.compile(r"\b(memes?|jokes?|joking|satire|satirical|parody|trolls?|trolling|reacts?|reactions?|"
                      r"netizens|hilarious|roasts?|roasted)\b", re.I)


REPORTED_SPEECH = re.compile(r"\b(said|says|stated|states|told|claimed|claims|announced|declared|called|"
                             r"reported that|reports that|wrote that|writes that)\b", re.I)
SPEECH_DENIAL = re.compile(r"\b(denies|denied|never said|did not say|didn't say|fake quote|fabricated|misquoted|"
                           r"false(?:ly)? attributed|no such)\b", re.I)


NEGATION = re.compile(r"\b(no|not|never|none|nobody|nothing|denies|denied|deny|false|rejects?|rejected|"
                      r"debunk(?:s|ed)?|without|unfounded|baseless)\b|n't\b", re.I)
IS_LABEL = re.compile(r"^(?P<subject>.+?)\s+(?:is|was|has been|is secretly)\s+(?:a|an|the)\s+(?P<label>.+?)[.!]?$", re.I)


LABEL_TAIL = re.compile(r"\s+(?:who|whom|that|which|linked|tied|connected|associated|related|with|from|in|at|for|of|"
                        r"working|accused|close|involved|behind|on|to|and|after|during|amid)\b.*$", re.I)


def _label_parts(claim: str) -> tuple[list[str], list[str]] | None:
    """Claim "X is a <label> ...": (subject words, label words). The label stops at a clause that only describes it
    ("a Chinese spy LINKED TO Jensen Huang" -> "chinese spy"), so its head noun is "spy", not the last word."""
    m = IS_LABEL.match(claim.strip())
    if not m:
        return None
    label = LABEL_TAIL.sub("", m.group("label"))
    subject_words = [w for w in textutil.tokens(m.group("subject")) if len(w) > 2]
    label_words = [w for w in textutil.tokens(label) if len(w) > 2]
    if not subject_words or not label_words:
        return None
    return subject_words, label_words


def no_evidence_for_label(claim: str, headline: str) -> bool:
    """Claim "X is a <label>" stated as fact; the headline names X and the label and says no evidence was found
    ("US finds no evidence China told Alice Huang to spy"). Deterministic "undermines" reading."""
    parts = _label_parts(claim)
    if not parts or NEGATION.search(claim) or ACCUSED_CLAIM.search(claim) or not NO_EVIDENCE.search(headline):
        return False
    subject_words, label_words = parts
    h = textutil.normalize(headline)
    return " ".join(subject_words) in h and re.search(r"\b" + re.escape(label_words[-1]), h) is not None


def label_applied_elsewhere(claim: str, headline: str) -> bool:
    """Claim "X is a <label>": does the headline name X but apply <label> to ANOTHER party, i.e. the label follows a
    preposition/verb linking X to someone else ("affair WITH a suspected spy", "information TO alleged spy",
    "TELL a suspected spy")? Deterministic and explainable; used to catch misattribution."""
    parts = _label_parts(claim)
    if not parts or NO_EVIDENCE.search(headline) or label_applied_to_subject(claim, headline):
        return False            # "no evidence X spied" undermines; "X, alleged spy" applies the label to X itself
    subject_words, label_words = parts
    h = textutil.normalize(headline)
    # the FULL subject must appear ("alice huang", not just the shared surname "huang" of "jensen huang")
    if " ".join(subject_words) not in h:
        return False
    head = label_words[-1]          # the label's head noun, e.g. "spy" in "chinese spy"
    # "in touch WITH Chinese spy AGENCY": the label word only modifies another noun -> not a person labelled
    return bool(re.search(r"\b(with|to|about|tell|told|telling|and|from|by)\s+(?:an?\s+|the\s+|her\s+|his\s+)?"
                          r"(?:\w+\s+){0,3}" + re.escape(head) + r"\b(?!\s+" + LABEL_MODIFIED + r"\b)", h))


# Nouns that turn a label into a modifier: "spy agency", "spy network", "spy tactic", "fraud case".
LABEL_MODIFIED = (r"(?:agency|agencies|network|networks|service|services|ring|rings|scandal|case|cases|tactic|tactics|"
                  r"probe|chief|chiefs|plot|operation|operations|craft|ware|unit|units|program|programme|allegations?|"
                  r"claims?|charges?|trial|saga|story|links?|ties|row|affair|investigation|balloon|satellite|app|apps)")


def label_applied_to_subject(claim: str, headline: str) -> bool:
    """Claim "X is a <label>": does the headline apply <label> to X itself, even as an allegation ("Alice Huang,
    suspected China spy", "Is Alice Huang a spy?", "... didn't believe Alice Huang was a Chinese spy")? Then a
    misattribution reading of another headline about the same story is unsafe."""
    parts = _label_parts(claim)
    if not parts:
        return False
    subject_words, label_words = parts
    h = textutil.normalize(headline)
    subj = re.escape(" ".join(subject_words))
    head = re.escape(label_words[-1])
    return bool(re.search(r"\b" + subj + r"\s+(?:who\s+is\s+|who\s+s\s+)?(?:\w+\s+){0,3}" + head + r"\b(?!\s+" + LABEL_MODIFIED + r"\b)", h)
                or re.search(r"\b" + head + r"\s+(?:named\s+|called\s+)?" + subj + r"\b", h))


def _polarity_disagrees(claim: str, headline: str) -> bool:
    return bool(NEGATION.search(claim)) != bool(NEGATION.search(headline))


# Opinions and personal judgements: no document can confirm or refute them, even when they name a real person
# ("Jensen has a heavy accent", "Jensen's ego is critical to his success", "Huang lacks class").
SUBJECTIVE = re.compile(
    r"\b(?:i think|i feel|i believe|in my (?:opinion|view)|imo|imho|personally)\b|"
    r"\b(?:heavy|thick|strong|funny|weird|cute|bad|good|nice|terrible|charming)\s+accent\b|"
    r"\b(?:ego|egos|arrogan\w*|humble|humility|charisma\w*|charming|overrated|underrated|"
    r"full of (?:him|her|them)sel(?:f|ves)|lacks? class|classy|classless)\b|"
    r"\bspeaks? (?:the )?(?:truth|true)\b|\b(?:is|was|are) (?:always )?(?:right|wrong)\s*[.!]?$|"
    r"\b(?:is|are|was|were) (?:critical|key|essential|crucial|vital) to (?:his|her|their|its|the) success\b|"
    r"\b(?:is|are) (?:the )?world(?:'s)? (?:language|leader|best)\b|"
    r"\b(?:amazing|awesome|brilliant|pathetic|disgusting|shameful|ridiculous|hilarious|beautiful|ugly)\b", re.I)


def checkability_reason(claim: str) -> str:
    """Why a statement cannot be checked against a document ('' when it can)."""
    # "Trump called Huang brilliant" is a checkable quotation, not the claimant's own opinion
    if SUBJECTIVE.search(claim) and not REPORTED_SPEECH.search(claim):
        return "it is an opinion or personal judgement, not a factual assertion"
    if NORMATIVE.search(claim):
        return "it is a demand or recommendation, not a factual assertion"
    if VAGUE.search(claim):
        return "it is too vague or figurative to verify"
    if GENERIC_SUBJECT.search(claim) and not NAMED.search(claim):
        return "it names no identifiable person or organisation, so no document can confirm or refute it"
    return ""


def is_vague(claim: str) -> bool:
    """Vague, normative or subjective statements cannot be checked against a document."""
    return bool(checkability_reason(claim))


class ExtractedClaim(BaseModel):
    claim: str = Field(description="One self-contained, checkable factual assertion, in English.")
    source_post: int = Field(description="Number of the post it came from.")
    check_worthy: bool = Field(description="False for opinions, predictions without basis, jokes or vague statements.")
    framing: list[Literal[tuple(FRAMING)]] = Field(default_factory=list)  # type: ignore[valid-type]
    search_query: str = Field(default="", description="3-6 keywords (names, organisations, event) to find fact-checks "
                                                      "or news reports about this claim")


class ClaimList(BaseModel):
    claims: list[ExtractedClaim]


CHECK_KINDS = ["verifiable_fact", "opinion_or_judgement", "prediction_or_speculation", "vague_or_figurative",
               "joke_or_sarcasm"]
CHECK_KIND_REASON = {"opinion_or_judgement": "it is an opinion or personal judgement, not a factual assertion",
                     "prediction_or_speculation": "it is a prediction or speculation, not a factual assertion",
                     "vague_or_figurative": "it is too vague or figurative to verify",
                     "joke_or_sarcasm": "it is a joke or sarcasm, not a factual assertion"}


class Checkability(BaseModel):
    n: int
    kind: Literal[tuple(CHECK_KINDS)]  # type: ignore[valid-type]
    reason: str = Field(description="Max 12 words.")


class CheckabilityList(BaseModel):
    items: list[Checkability]


CHECKABILITY_SYSTEM = """You sort statements extracted from social media posts for a fact-checking desk.
For each numbered statement decide its kind, judging the statement exactly as written (do NOT decide whether it is
true, and do not use outside knowledge):
- verifiable_fact: asserts a specific event, action, decision, number, status, relationship or quotation that a
  news report, official record or published fact-check could confirm or refute. Examples: "X resigned as CEO",
  "the board reinstated X", "officials told Congress there is no evidence", "Y is a spy", "X said Z",
  "the stock rose 30%".
- opinion_or_judgement: praise or criticism, character or personality judgements, how someone sounds, looks or
  behaves in the speaker's view, what is "critical to success", who "speaks true", what is "the world language",
  or a causal theory that only expresses the speaker's view. Examples: "X has a heavy accent", "X's ego is
  critical to his success", "X lacks class", "X's memory has improved".
- prediction_or_speculation: about the future, or an explicit guess.
- vague_or_figurative: too unspecific to check, or figurative ("X is the boss", "X revealed everything",
  "X faces mounting pressure").
- joke_or_sarcasm.
reason: max 12 words. Return one entry per statement. Return JSON only."""


def classify_checkability(texts: list[str], llm: LLMGateway | None, batch: int = 15) -> dict[int, tuple[str, str]]:
    """{index: (kind, reason)} from the AI model; {} without a model."""
    out: dict[int, tuple[str, str]] = {}
    if llm is None or not llm.can_judge:
        return out
    from ..parallel import pmap
    starts = list(range(0, len(texts), batch))

    def ask(b0: int):
        listing = "\n".join(f"[{k + 1}] {t}" for k, t in enumerate(texts[b0:b0 + batch]))
        return llm.structured("claim_checkability", CHECKABILITY_SYSTEM, f"STATEMENTS:\n{listing}",
                              CheckabilityList, max_tokens=60 * len(texts[b0:b0 + batch]) + 100)
    for b0, got in zip(starts, pmap(ask, starts)):
        chunk = texts[b0:b0 + batch]
        if got is None:
            continue
        for it in got.items:
            if 1 <= it.n <= len(chunk):
                out[b0 + it.n - 1] = (it.kind, it.reason.strip()[:120])
    return out


NARRATIVE_STANCES = ("asserts", "questions", "reports")


class NarrativeStance(BaseModel):
    n: int
    stance: Literal[NARRATIVE_STANCES]  # type: ignore[valid-type]


class NarrativeStanceList(BaseModel):
    items: list[NarrativeStance]


NARRATIVE_STANCE_SYSTEM = """You read groups of social media posts. Each numbered item gives a CLAIM and sample POSTS
from one narrative (a group of posts about the same thing). Decide how the POSTS, taken as a group, treat the claim.
Do NOT decide whether the claim is true.
- asserts: the posts state, spread or endorse the claim, or treat it as true (also when angry, joking or
  speculative but clearly believing it).
- questions: the posts doubt, deny, reject, debunk or mock the claim, call it baseless, or demand evidence for it.
- reports: the posts neutrally relay that others make the claim, or are evenly mixed.
Example: claim "X is a spy"; posts "Where is the proof X is a spy? This is a smear" -> questions.
Example: claim "X is a spy"; posts "Everyone knows X works for Beijing" -> asserts.
Return one entry per item. Return JSON only."""

def judge_narrative_stances(conn, inv_id: int, llm: LLMGateway | None, batch: int = 8) -> dict[int, str]:
    """For every decisive claim (Supported / Contradicted / Potentially Misleading), whether its narrative's posts
    assert it, question it or only report it; stored in claims.narrative_stance. A narrative that QUESTIONS a misleading
    claim is pushback, not misinformation (assessment.py). Without an AI answer: NULL (assessment.py then uses the title
    rule for false or misleading claims only)."""
    from ..parallel import LockedConn, pmap
    if not isinstance(conn, LockedConn):          # called outside claims.run (script): parallel calls share one connection
        conn = LockedConn(conn)
        if llm is not None:
            llm.conn = conn
    rows_ = conn.execute(
        "SELECT c.id, c.text, n.title, n.representative_ids FROM claims c JOIN narratives n ON n.id = c.narrative_id "
        "WHERE c.investigation_id=? AND c.check_worthy=1 AND c.verdict IN ('Supported','Contradicted',"
        "'Potentially Misleading')", (inv_id,)).fetchall()
    if not rows_:
        return {}
    items = []
    for cid, text, title, reps in rows_:
        ids = [int(x) for x in (json.loads(reps or "[]"))[:4]]
        posts = [r[0] for r in conn.execute(
            f"SELECT text FROM items WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()] if ids else []
        items.append((cid, text, title or "", [re.sub(r"\s+", " ", p or "")[:280] for p in posts if p]))
    out: dict[int, str] = {}
    if llm is not None and llm.can_judge:
        starts = list(range(0, len(items), batch))

        def ask(b0: int):
            chunk = items[b0:b0 + batch]
            listing = "\n\n".join(f"[{k + 1}] CLAIM: {text}\nPOSTS:\n" + "\n".join(f"- {p}" for p in posts)
                                  for k, (_, text, _, posts) in enumerate(chunk))
            return llm.structured("narrative_stance", NARRATIVE_STANCE_SYSTEM, listing, NarrativeStanceList,
                                  max_tokens=30 * len(chunk) + 100)
        for b0, got in zip(starts, pmap(ask, starts)):
            chunk = items[b0:b0 + batch]
            for it in (got.items if got is not None else []):
                if 1 <= it.n <= len(chunk):
                    out[chunk[it.n - 1][0]] = it.stance
    for cid, _, _, _ in items:
        conn.execute("UPDATE claims SET narrative_stance=? WHERE id=?", (out.get(cid), cid))
    conn.commit()
    return out


class Stance(BaseModel):
    stance: Literal["supports", "contradicts", "partially_supports", "unrelated"]
    evidence_quote: str = Field(description="Exact quote from the evidence text that justifies the stance; empty if unrelated.")
    rationale: str = Field(description="One sentence.")


EXTRACT_SYSTEM = """You extract checkable factual claims from social media posts for a fact-checking team.
Rules:
- A claim is a specific assertion about the world that could be verified (events, numbers, causes, actions).
- NOT claims: opinions, questions, calls to action ("share this", "don't drink"), greetings, jokes.
- Write each claim in English as one self-contained sentence (name the place/organisation; no pronouns).
- Do not merge different assertions. Do not invent claims that are not in the posts. Max 5 claims.
- NARRATIVE names what this group of posts is about. If the posts assert its central point as a fact (an event, or
  an accusation about a named person or organisation), the FIRST claim states that point plainly, as the posts
  assert it, without "allegedly" or "posts claim" (narrative "Jensen Huang is accused of being a Chinese spy" ->
  claim "Jensen Huang is a Chinese spy"; narrative "Nvidia's board reinstated Jensen Huang as CEO" -> that sentence).
  source_post = the post that asserts it most directly. Skip this if no post asserts it.
- check_worthy=false if the claim is too vague to verify.
- search_query: 3-6 English keywords naming the people/organisations and the event (not a sentence).
- framing: list rhetorical features of the source post (urgency_or_alarm, unverified_attribution,
  conspiracy_or_cover_up, exaggeration, causal_speculation, emotional_language, missing_context).
Return JSON only."""

STANCE_SYSTEM = """You compare a CLAIM with an EVIDENCE text published by a source the analyst designated as authoritative.
Decide only what the evidence text itself says about the claim:
- supports: the evidence states the claim is true.
- contradicts: the evidence states something incompatible with the claim.
- partially_supports: the evidence confirms part of the claim but the claim exaggerates, omits key context or
  generalises from a narrow case.
- unrelated: the evidence does not address the claim.
Use no outside knowledge. evidence_quote MUST be copied exactly from the evidence text. Return JSON only."""


def _stem_tokens(text: str) -> set[str]:
    return {t[:5] if re.match(r"[a-z]", t) and len(t) > 5 else t for t in textutil.tokens(text)}


def framing_flags(text: str) -> list[dict]:
    low = text.lower()
    out = []
    for flag, cues in FRAMING_LEXICON.items():
        hits = [c for c in cues if c in low]
        if hits:
            out.append({"flag": flag, "triggers": hits[:3], "method": "lexicon"})
    return out


def deterministic_claims(texts: list[str]) -> list[dict]:
    """Heuristic extraction: declarative sentences with check-worthy cues. Ordered by frequency."""
    seen: dict[str, dict] = {}
    for t in texts:
        for s in textutil.sentences(t):
            s_clean = re.sub(r"#\S+", "", s)
            # bare links without http(s), e.g. "apnews.com/article/..." are not claims
            s_clean = re.sub(r"\b[\w.-]+\.(?:com|org|net|gov|news|io|co|uk|in|sg|ae|tv|me|ly)(?:/\S*)?", " ", s_clean, flags=re.I)
            s_clean = re.sub(r"\s+", " ", s_clean).strip(" .!")
            s_clean = re.sub(r"^[^\w؀-ۿ]+", "", s_clean)            # leading emoji / symbols
            s_clean = re.sub(r"^(urgent|breaking|watch[^:]*|fact check|clarification|notice|update|عاجل|توضيح)\s*:\s*",
                             "", s_clean, flags=re.I).strip()
            s_clean = re.sub(r"^(insiders|sources|reports|they) (say|claim|said|claimed)( that)? ", "", s_clean,
                             flags=re.I).strip()
            s_clean = s_clean[:1].upper() + s_clean[1:]
            if len(s_clean) < 20 or NON_CLAIM.search(s_clean) or not CHECKWORTHY_CUES.search(s_clean):
                continue
            key = textutil.normalize(s_clean)[:80]
            if key in seen:
                seen[key]["count"] += 1
            else:
                seen[key] = {"text": s_clean + ".", "count": 1}
    return sorted(seen.values(), key=lambda c: -c["count"])


def heuristic_stance(claim: str, evidence: str) -> tuple[str, str]:
    """Lexical stance: best-overlapping evidence sentence, then negation cues. Returns (stance, sentence)."""
    ct = _stem_tokens(claim)
    c_low = " " + claim.lower() + " "
    best, best_s = 0, ""
    neg_best, neg_s = 0, ""
    for s in textutil.sentences(evidence) or [evidence]:
        ov = len(ct & _stem_tokens(s))
        if ov > best:
            best, best_s = ov, s
        s_low = " " + s.lower() + " "
        # a denial anywhere in the evidence counts if that sentence is about the claim
        if ov >= max(2, 0.3 * len(ct)) and ov > neg_best and any(n in s_low and n not in c_low for n in NEG_CUES):
            neg_best, neg_s = ov, s
    if neg_best:
        return "contradicts", neg_s
    if best < 2:
        return "unrelated", ""
    # "supports" needs near-complete coverage of the claim, including every number in it
    nums_claim = set(re.findall(r"\d+", textutil.normalize(claim)))
    nums_ev = set(re.findall(r"\d+", textutil.normalize(best_s)))
    if best >= max(3, 0.7 * len(ct)) and nums_claim <= nums_ev:
        return "supports", best_s
    return "unrelated", ""


def quote_verified(quote: str, evidence: str) -> bool:
    q, e = textutil.normalize(quote), textutil.normalize(evidence)
    if len(q) < 8:
        return False
    if q in e:
        return True
    qt = q.split()
    return len(qt) >= 4 and sum(1 for t in qt if t in set(e.split())) / len(qt) >= 0.9


def rating_stance(rating: str) -> str:
    r = (rating or "").lower()
    if any(k in r for k in ["mislead", "partly", "partially", "half", "mixed", "missing context", "out of context",
                            "exaggerat", "مضلل", "جزئي"]):
        return "partially_supports"
    if any(k in r for k in ["false", "incorrect", "fake", "pants on fire", "wrong", "fabricated", "no evidence",
                            "unsupported", "خطأ", "زائف", "كاذب", "مفبرك"]):
        return "contradicts"
    if any(k in r for k in ["true", "correct", "accurate", "صحيح"]):
        return "supports"
    return "unrelated"


def evidence_strength(e: dict) -> int:
    """3 = published fact-check matched to this claim; 2 = LLM stance with verified quote (reference source or news
    headline); 1 = lexical heuristic."""
    if e["kind"] == "fact_check":
        return 3
    return 2 if "llm" in e.get("stance_method", "") and "failed" not in e.get("stance_method", "") else 1


MAX_CLAIMS = 60                     # assessed claims per run: the floor of the dynamic cap below
# Which narratives get fact-checked follows the data: the largest ones that together hold COVERAGE of all narrative
# items (never fewer than MIN_NARRATIVES, never more than MAX_NARRATIVES), plus up to SPREAD_EXTRA smaller ones that
# appear on more than one platform. Claims: CLAIMS_PER_NARRATIVE per selected narrative (>= MAX_CLAIMS, <=
# MAX_CLAIMS_CEILING).
COVERAGE = 0.9
MIN_NARRATIVES = 30
MAX_NARRATIVES = 80
SPREAD_EXTRA = 10
CLAIMS_PER_NARRATIVE = 2
MAX_CLAIMS_CEILING = 150
MAX_HEADLINES = 12        # headlines judged per claim (own search + shared pool + trusted outlets, most similar first)
# A claim naming a person/organisation and accusing it of something is a factual assertion (true, false or unproven),
# even if worded like a judgement: never "opinion". "A person claims to know a spy" (no name) stays vague.
ACCUSATION = re.compile(r"\b(spy|spies|spied|spying|spymaster|espionage|double agent|(?:foreign |secret )?agent of|"
                        r"informant|traitor|treason|criminal|fraud(?:ster)?|terrorist|accused|charged|arrested|"
                        r"indicted|convicted|sanctioned|resign(?:ed|s)?|fired|ousted|reinstated|investigat\w*)\b", re.I)
NAMED = re.compile(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)+\b|\b[A-Z]{2,}\b")   # a proper name or an acronym


class Focus(BaseModel):
    number: int
    label: Literal["about", "side", "spam"]
    reason: str = Field(max_length=200)


class FocusList(BaseModel):
    groups: list[Focus]


FOCUS_SYSTEM = """You sort groups of social-media posts that were collected with some search terms (NAMES).
Give every numbered group one label:
"about" - the posts discuss any of the NAMES or the matter they stand for, in any language or spelling: the event
  itself, the people, companies and organisations involved, victims, consequences, the response and defences, debate,
  rumours, jokes and reactions. A comment under a video about the matter that reacts to it is "about", even when it
  does not repeat the name.
"side" - the posts mainly discuss OTHER people, companies or news stories, and the NAMES appear only in passing: for
  example a news round-up covering many stories, or comments about something else entirely.
"spam" - adverts, crypto price lists, unrelated propaganda or announcements that merely carry a search term as a
  hashtag or keyword.
When unsure, answer "about". Answer JSON {"groups": [{"number": n, "label": "about" | "side" | "spam",
"reason": "<short reason>"}]} with one entry per group."""

FOCUS_SHARE = 0.5    # narratives where fewer posts than this name the topic in their text are asked about their focus
# a narrative title that itself says it is not about the topic ("... unrelated to ARTEX")
UNRELATED_TITLE = re.compile(r"\b(unrelated to|not related to|not about|no mention of|without mention(?:ing)? of|"
                             r"nothing to do with)\b", re.I)


def topic_text(inv: dict) -> str:
    """The search terms as NAMES (entities and hashtags, then short keywords) - not the investigation's sentence,
    which made the judge treat everything outside one allegation as off-topic."""
    t = inv.get("topic") or {}
    names = list(t.get("entities") or []) + ["#" + h.lstrip("#") for h in (t.get("hashtags") or [])] + \
        [k for k in (t.get("keywords") or []) if len(k.split()) <= 3]
    return ", ".join(dict.fromkeys(n for n in names if n.strip())) or (inv.get("name") or "")


def topic_mention_share(conn, nid: int, corpus: Corpus) -> float:
    """Share of the narrative's posts that name the topic in their text (hashtags do not count)."""
    from .quality import _body, _mentions, topic_tokens
    toks = topic_tokens(corpus.inv.get("topic") or {})
    ids = [r[0] for r in conn.execute("SELECT item_id FROM narrative_items WHERE narrative_id=?", (nid,))]
    texts = [t for t in (corpus.all_texts.get(i) or corpus.texts.get(i) or "" for i in ids) if t]
    return sum(1 for t in texts if _mentions(_body(t), toks)) / len(texts) if texts else 0.0


def title_says_unrelated(title: str, inv: dict) -> bool:
    """The narrative's own title says it is not about the topic ("Posts discuss X and Y unrelated to ARTEX")."""
    from .quality import _mentions, topic_tokens
    m = UNRELATED_TITLE.search(title or "")
    return bool(m) and _mentions(title[m.start():], topic_tokens(inv.get("topic") or {}))


def _video_context(conn, item_id: int) -> str:
    """Title of the video a comment / reply was posted under (the comment reacts to it)."""
    r = conn.execute("""SELECT coalesce(gp.title, p.title) FROM items i JOIN items p ON p.id = i.parent_item_id
                        LEFT JOIN items gp ON gp.id = p.parent_item_id WHERE i.id=?""", (item_id,)).fetchone()
    return (r[0] or "").strip() if r else ""


def narrative_focus(conn, narratives: list[dict], corpus: Corpus, llm: LLMGateway | None) -> dict[int, tuple[str, str]]:
    """{narrative id: ("side" | "spam", reason)} for narratives that are not about the investigation topic.
    Only narratives where fewer than FOCUS_SHARE of the posts name the topic in their text are asked (a reaction or a
    news round-up can match the search without being about it). Comments are shown with the title of the video they
    were posted under. Batches of 8; no judge -> nothing."""
    if llm is None or not llm.can_judge:
        return {}
    topic = topic_text(corpus.inv)
    cands = [n for n in narratives if topic_mention_share(conn, n["id"], corpus) < FOCUS_SHARE]
    out: dict[int, tuple[str, str]] = {}
    from ..parallel import pmap
    batches = [cands[b:b + 8] for b in range(0, len(cands), 8)]

    def block(k: int, nar: dict) -> str:
        reps = nar["representative_ids"]
        if isinstance(reps, str):
            reps = json.loads(reps or "[]")
        posts = []
        for r in [r for r in reps if r in corpus.texts][:4]:
            video = _video_context(conn, r)
            text = corpus.texts[r][:240].replace("\n", " ")
            posts.append(f'(comment under the video "{video[:120]}") {text}' if video else text)
        return f"[{k + 1}] TITLE: {nar.get('title') or ''}\n    POSTS: " + " || ".join(posts)

    def ask(batch: list[dict]):
        return llm.structured("narrative_focus", FOCUS_SYSTEM,
                              f"NAMES: {topic}\n\nGROUPS:\n" + "\n".join(block(k, n) for k, n in enumerate(batch)),
                              FocusList, max_tokens=700)
    for batch, v in zip(batches, pmap(ask, batches)):
        if v is None:
            continue
        for g in v.groups:
            if 1 <= g.number <= len(batch) and g.label in ("side", "spam"):
                out[batch[g.number - 1]["id"]] = (g.label, g.reason.strip())
    return out


CONFLICT_SYSTEM = """You compare a CLAIM with numbered social-media POSTS. Return the numbers of the posts that say the
claim is false, or state as fact something that cannot be true at the same time as the claim, about the SAME subject
and event. Do NOT select posts about a related but different matter, posts that merely disagree in tone, or posts
that only ask questions. Answer JSON {"matches": [numbers]}; an empty list if none."""


HIJACK_SHARE = 0.5     # share of a narrative's posts that must carry the topic ONLY as a hashtag before it can be removed


def hashtag_carried_share(conn, nid: int, corpus: Corpus) -> float:
    """Share of the narrative's posts in which the topic appears only inside a hashtag (#ARTEX on a crypto price list),
    the signature of hashtag hijacking. Comments under topic videos and posts naming the topic in their text are not."""
    from .quality import HASHTAG, _body, _mentions, topic_tokens
    toks = topic_tokens(corpus.inv.get("topic") or {})
    ids = [r[0] for r in conn.execute("SELECT item_id FROM narrative_items WHERE narrative_id=?", (nid,))]
    texts = [corpus.all_texts.get(i) or corpus.texts.get(i) or "" for i in ids]
    texts = [t for t in texts if t]
    if not texts:
        return 0.0
    carried = sum(1 for t in texts if not _mentions(_body(t), toks)
                  and any(_mentions(h[1:], toks) for h in HASHTAG.findall(t)))
    return carried / len(texts)


def remove_off_topic(conn, corpus: Corpus, off: dict[int, str], narratives: list[dict]) -> dict[int, dict]:
    """Off-topic narratives (spam that only carries a search term) leave the results completely: the narrative is
    deleted, its posts are marked as spam (quality_flag 'off_topic', shown with the other excluded spam) and taken out
    of claim analysis. Coordination analysis still sees them, like all spam: bot farms are coordination evidence."""
    ids = sorted(off)
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    posts = dict(conn.execute(f"SELECT narrative_id, count(*) FROM narrative_items WHERE narrative_id IN ({marks}) "
                              "GROUP BY narrative_id", ids).fetchall())
    items = [r[0] for r in conn.execute(f"SELECT item_id FROM narrative_items WHERE narrative_id IN ({marks})", ids)]
    conn.executemany("UPDATE items SET quality_flag='off_topic' WHERE id=? AND quality_flag IS NULL", [(i,) for i in items])
    for t in ("spikes", "propagation_edges"):           # kept from a previous run by Re-check claims
        conn.execute(f"DELETE FROM {t} WHERE narrative_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM narrative_items WHERE narrative_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM narratives WHERE id IN ({marks})", ids)
    conn.commit()
    corpus.drop_texts(set(items))
    titles = {n["id"]: n.get("title") for n in narratives}
    return {nid: {"reason": off[nid], "title": titles.get(nid), "posts": posts.get(nid, 0)} for nid in ids}


def influence_scores(allrows: list[dict]) -> dict[int, float]:
    """Influence of each narrative = half its share of all narrative posts + half its share of all platform-reported
    engagement (views + likes/reactions + forwards + comments + replies). A narrative with few posts but a viral video
    and a narrative with many low-reach posts both rank high; one with few posts and little reach ranks low."""
    tot_n = sum(r["size"] or 0 for r in allrows) or 1
    tot_e = sum(r.get("engagement") or 0 for r in allrows) or 1
    return {r["id"]: 0.5 * (r["size"] or 0) / tot_n + 0.5 * (r.get("engagement") or 0) / tot_e for r in allrows}


def select_narratives(conn: sqlite3.Connection, inv: dict, exclude=()) -> tuple[list[dict], dict]:
    """Narratives to extract claims from, largest first, and how they were chosen. Size = what is talked about the
    most (user, 2026-12-08: engagement ranking removed - one viral video should not outrank what most posts say).
    exclude: side discussions (not about the topic) - never fact-checked, not counted in the coverage."""
    opts = inv.get("options") or {}
    coverage = float(opts.get("claim_coverage", COVERAGE))
    allrows = rows(conn, "SELECT id, title, representative_ids, size, engagement, platforms FROM narratives "
                         "WHERE investigation_id=? ORDER BY size DESC, id", (inv["id"],))
    allrows = [r for r in allrows if r["id"] not in set(exclude)]
    total = sum(r["size"] or 0 for r in allrows) or 1
    total_e = sum(r["engagement"] or 0 for r in allrows)
    chosen, acc, acc_e = [], 0, 0
    for r in allrows:
        enough = acc >= coverage * total
        if len(chosen) >= MAX_NARRATIVES or (enough and len(chosen) >= MIN_NARRATIVES):
            break
        chosen.append(r)
        acc += r["size"] or 0
        acc_e += r["engagement"] or 0
    by_rank = len(chosen)
    spread = []
    for r in allrows[by_rank:]:
        plats = r["platforms"]
        if isinstance(plats, str):
            plats = json.loads(plats or "{}")
        if len(spread) < SPREAD_EXTRA and sum(1 for v in (plats or {}).values() if v) > 1:     # {"telegram": n, ...}
            spread.append(r)
    chosen += spread
    covered = sum(r["size"] or 0 for r in chosen)
    covered_e = sum(r["engagement"] or 0 for r in chosen)
    info = {"narratives_total": len(allrows), "narratives_checked": len(chosen), "narratives_by_size": by_rank,
            "narratives_cross_platform_added": len(spread), "coverage_target": coverage, "ranking": "size",
            "items_share_checked": round(covered / total, 3),
            "engagement_share_checked": round(covered_e / total_e, 3) if total_e else None,
            "narrative_ids": [r["id"] for r in chosen]}
    return chosen, info


TOP_ENGAGED_POSTS = 0     # 0: the AI reads the narrative's most typical posts (engagement bias removed 2026-12-08)


def extraction_posts(conn: sqlite3.Connection, nar: dict, corpus: Corpus, n: int = 6) -> list[int]:
    """Posts shown to the AI for claim extraction: the TOP_ENGAGED_POSTS most-engaged member posts (distinct texts),
    then the most representative ones, so claims come from what people actually saw as well as what is typical."""
    members = [r[0] for r in conn.execute("SELECT item_id FROM narrative_items WHERE narrative_id=?", (nar["id"],))]
    members = [i for i in members if i in corpus.texts and corpus.by_id.get(i)]
    out: list[int] = []
    seen: set[str] = set()

    def add(i: int) -> None:
        key = textutil.normalize(corpus.texts[i])[:200]
        if i not in out and key not in seen:
            out.append(i)
            seen.add(key)
    for i in sorted(members, key=lambda i: (-corpus.engagement(corpus.by_id[i]), i)):
        if len(out) >= TOP_ENGAGED_POSTS:
            break
        if corpus.engagement(corpus.by_id[i]) > 0:
            add(i)
    for i in nar["representative_ids"]:
        if len(out) >= n:
            break
        if i in corpus.texts:
            add(i)
    return out


def claim_cap(n_narratives: int, llm: LLMGateway | None, conn: sqlite3.Connection, inv: dict) -> tuple[int, str]:
    opts = inv.get("options") or {}
    if opts.get("max_claims"):
        return int(opts["max_claims"]), "set in the investigation's options"
    cap = max(MAX_CLAIMS, min(MAX_CLAIMS_CEILING, CLAIMS_PER_NARRATIVE * n_narratives))
    why = f"{CLAIMS_PER_NARRATIVE} per fact-checked narrative (min {MAX_CLAIMS}, max {MAX_CLAIMS_CEILING})"
    return cap, why

DECIDING_KINDS = ("fact_check", "reference_source", "news_report")
DECIDING_STANCES = ("supports", "contradicts", "partially_supports", "misattributed", "undermines")


def decide(evidence: list[dict], check_worthy: bool, sources_searched: list[str], post_dates: list[str] = (),
           claim_text: str = "",
           not_checkable: str = "") -> tuple[str, float, str]:
    """Verdict rules (documented in the Technical Walkthrough). Returns (verdict, confidence, explanation).

    Only the strongest tier of evidence present decides; weaker evidence that disagrees with it is reported
    but outweighed. A conflict inside the deciding tier -> Insufficient Information (analyst review).
    News headlines can support a claim only when at least TWO independent outlets report it as fact.
    """
    auth_all = [e for e in evidence if e["kind"] in DECIDING_KINDS and e["stance"] in DECIDING_STANCES]
    # News headlines decide only when >= 2 independent outlets agree - in BOTH directions. A single headline judged
    # to "refute" a claim is too weak (a small model can misread a differently worded headline), and wrongly
    # labelling true news as Contradicted is the most damaging error this product can make.
    single_outlet = None
    for stance in ("supports", "contradicts", "partially_supports", "misattributed", "undermines"):
        outlets = {e.get("outlet") or outlet_key(e.get("source_name")) for e in auth_all
                   if e["kind"] == "news_report" and e["stance"] == stance}
        if len(outlets) == 1:
            single_outlet = (next(iter(outlets)), stance)
            auth_all = [e for e in auth_all if not (e["kind"] == "news_report" and e["stance"] == stance)]
    top = max((evidence_strength(e) for e in auth_all), default=0)
    decisive = [e for e in auth_all if evidence_strength(e) == top]
    stances = {e["stance"] for e in decisive}
    agreeing = [e for e in auth_all if e["stance"] in stances]
    outweighed = len(auth_all) - len(agreeing)
    for e in auth_all:
        e["decisive"] = e in decisive
        e["agrees_with_verdict"] = e["stance"] in stances
    # conflict is judged inside the deciding tier; counts include weaker evidence that agrees with it
    if len(stances) > 1 and "supports" in stances and "contradicts" in stances:
        sup = [e for e in decisive if e["stance"] == "supports"]
        con = [e for e in decisive if e["stance"] == "contradicts"]
        part = []
        mis = []
    else:
        sup = [e for e in agreeing if e["stance"] == "supports"]
        con = [e for e in agreeing if e["stance"] == "contradicts"]
        part = [e for e in agreeing if e["stance"] == "partially_supports"]
    mis = [e for e in agreeing if e["stance"] == "misattributed"]
    und = [e for e in agreeing if e["stance"] == "undermines"]
    ctx = {
        "has_fc": any(e["kind"] == "fact_check" for e in agreeing),
        "n_ref": len({e.get("item_id") for e in agreeing if e["kind"] == "reference_source"}),
        "news_domains": sorted({e.get("outlet") or outlet_key(e.get("source_name")) for e in agreeing
                                if e["kind"] == "news_report"}),
        "heuristic_only": bool(decisive) and top == 1,
    }
    # outlets on the recognised list (outlets.py / trusted_outlets.txt) among those agreeing with the verdict
    ctx["recognised"] = sorted({canonical(d) for d in ctx["news_domains"] if canonical(d)})
    src = ", ".join(sources_searched) or "no evidence sources"
    note = f" {outweighed} weaker evidence item(s) disagreed and were outweighed." if outweighed else ""
    v, c, x = _decide_core(sup, con, part, ctx, check_worthy, src, sources_searched, mis, und)
    # >= 2 outlets report it as fact AND >= 2 outlets report that officials found no evidence: the reporting itself
    # disagrees (one side may be repeating an allegation) - an analyst must look, no verdict either way
    if check_worthy and sup and und and v in ("Supported", "Potentially Misleading"):
        s_out = sorted({e.get("source_name") or e.get("outlet") or "?" for e in sup})
        u_out = sorted({e.get("source_name") or e.get("outlet") or "?" for e in und})
        v, c = INSUFFICIENT, 0.4
        x = (f"Evidence conflicts: {len(s_out)} outlet(s) report this as fact ({', '.join(s_out[:4])}), while "
             f"{len(u_out)} report that officials or investigators found no evidence for it ({', '.join(u_out[:4])}). "
             "Analyst review needed.")
    if not check_worthy and not_checkable:
        x = f"Not assessed: {not_checkable}. No verdict is given for statements that no document could confirm or refute."
    if check_worthy and sup and con:
        timed = _temporal_verdict(sup, con, post_dates)
        if timed:
            v, c, x = timed
    if single_outlet and v == INSUFFICIENT and check_worthy and not x.startswith("Evidence conflicts"):
        verb = {"supports": "it reports the claim as fact",
                "contradicts": "its headline may differ from the claim - low reliability",
                "partially_supports": "it reports the claim with qualifications",
                "misattributed": "it may attribute the assertion to someone else - low reliability",
                "undermines": "it reports that officials or investigators found no evidence for it"}[single_outlet[1]]
        x = (f"Only one news outlet ({single_outlet[0]}) addressed this claim ({verb}); a verdict requires at least "
             f"two independent outlets or a published fact-check, so there is not enough information to assess it. "
             f"Sources searched: {src}.")
    if v == "Supported" and sup and not ctx["has_fc"] and not ctx["n_ref"] \
            and all("core event only" in (e.get("stance_method") or "") for e in sup):
        c = min(c, 0.5)
        x += (" The headlines confirm the core event; some details of the claim as worded (dates, numbers, "
              "wording) are not stated in them.")
    discussing = [e for e in evidence if e["kind"] == "news_report" and e["stance"] == "mentions"]
    disc_outlets = sorted({e.get("source_name") or e.get("outlet") or "" for e in discussing} - {""})
    if v == INSUFFICIENT and check_worthy and not single_outlet and len(disc_outlets) >= 2 and not auth_all \
            and not x.startswith("Evidence conflicts"):
        hedged = sum(1 for e in discussing if ALLEGATION.search(e.get("title") or "") or "?" in (e.get("title") or ""))
        shown = ", ".join(disc_outlets[:5]) + (f" and {len(disc_outlets) - 5} more" if len(disc_outlets) > 5 else "")
        # the judge itself said these headlines cover THIS claim only as an allegation/denial (not another assertion)
        alleg = [e for e in discussing if SAME_ASSERTION_NOTE in (e.get("stance_method") or "")]
        alleg_outlets = sorted({e.get("source_name") or e.get("outlet") or "" for e in alleg} - {""})
        if len(alleg_outlets) >= 2 and asserts_as_fact(claim_text):
            # the claim states as fact what >= 2 independent outlets report only as an allegation or open question
            rec = any(canonical(o) for o in alleg_outlets)
            v, c = "Potentially Misleading", 0.45 if rec else 0.4
            for e in alleg:
                e["decisive"] = True
            shown = ", ".join(alleg_outlets[:5]) + (f" and {len(alleg_outlets) - 5} more" if len(alleg_outlets) > 5 else "")
            x = (f"Presents an unproven allegation as established fact: {len(alleg_outlets)} news outlets ({shown}) "
                 "cover it only as an allegation, suspicion or open question, and none reports it as fact; no "
                 "published fact-check rates it. Unproven is not the same as false, so it is rated misleading rather "
                 f"than contradicted. Sources searched: {src}.")
        else:
            how = ("only as an allegation, suspicion or open question" if hedged * 2 >= len(discussing)
                   else "without stating it as established fact")
            x = (f"{len(disc_outlets)} news outlets discuss this claim ({shown}), but {how}; none reports it as "
                 f"established fact and no published fact-check rates it, so there is not enough information to "
                 f"assess it. Sources searched: {src}.")
    if v == INSUFFICIENT and check_worthy and discussing and x.startswith("Not enough information: no document"):
        # related reports exist but none decides: name them instead of saying nothing was found
        first = discussing[0]
        shown = ", ".join(disc_outlets[:5]) + (f" and {len(disc_outlets) - 5} more" if len(disc_outlets) > 5 else "")
        x = (f"Not enough information: {len(discussing)} related report(s) from {shown} (e.g. “{(first.get('title') or '')[:120]}”) "
             f"cover the same topic, but none states this claim as fact or refutes it, and no published fact-check rates "
             f"it. Sources searched: {src}. This is not a finding that the claim is false.")
    if ctx["news_domains"] and not ctx["recognised"] and not ctx["has_fc"] and not ctx["n_ref"]             and v in ("Supported", "Contradicted", "Potentially Misleading"):
        note += " None of these outlets is on the recognised-outlet list, so confidence is Low."
    return v, c, x + (note if v != "Insufficient Information" else "")


def _day(iso: str | None) -> str:
    return (iso or "")[:10]


def _fmt_day(day: str) -> str:
    import datetime as _dt
    try:
        d = _dt.date.fromisoformat(day)
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return day


def _drop_date_outliers(sup: list[dict], con: list[dict]) -> tuple[list[dict], list[dict]]:
    """One mis-dated page (an SEO site stamping an old date on a later story) must not turn a clear before/after
    change into an "evidence conflicts". On the larger side, at most 1 in 7 documents (min 1) that fall inside the
    other side's period are ignored for the timing, if >= 2 remain."""
    def med(ev):
        ds = sorted(_day(e.get("date")) for e in ev)
        return ds[len(ds) // 2]
    big, small = (sup, con) if len(sup) >= len(con) else (con, sup)
    later = med(big) > med(small)
    edge = max(_day(e.get("date")) for e in small) if later else min(_day(e.get("date")) for e in small)
    out = [e for e in big if (_day(e.get("date")) <= edge if later else _day(e.get("date")) >= edge)]
    if not out or len(out) > max(1, len(big) // 7) or len(big) - len(out) < 2:
        return sup, con
    kept = [e for e in big if e not in out]
    return (kept, small) if big is sup else (small, kept)


def _temporal_verdict(sup: list[dict], con: list[dict], post_dates: list[str]):
    """Supporting and contradicting reports that do not overlap in time describe a situation that CHANGED
    ("the board isn't welcoming him back" was reported 16-18 Nov, the reinstatement from 24 Nov). The verdict then
    depends on when the posts repeating the claim were published, not on a head count of headlines."""
    sd, cd = [_day(e.get("date")) for e in sup], [_day(e.get("date")) for e in con]
    if not all(sd) or not all(cd) or not post_dates:
        return None
    sup, con = _drop_date_outliers(sup, con)
    sd, cd = [_day(e.get("date")) for e in sup], [_day(e.get("date")) for e in con]
    if max(sd) < min(cd):
        first, later, change, first_d, later_d = "supports", "contradicts", min(cd), sd, cd
    elif max(cd) < min(sd):
        first, later, change, first_d, later_d = "contradicts", "supports", min(sd), cd, sd
    else:
        return None                                  # overlapping in time: a genuine conflict
    first_ev, later_ev = (sup, con) if first == "supports" else (con, sup)
    names = lambda ev: ", ".join(sorted({e.get("source_name") or e.get("outlet") or "?" for e in ev})[:4])
    n_after = sum(1 for d in post_dates if _day(d) >= change)
    n = len(post_dates)
    span = lambda ds: _fmt_day(min(ds)) + ("" if min(ds) == max(ds) else f" - {_fmt_day(max(ds))}")
    for e in first_ev:
        e["decisive"] = n_after * 2 < n
    for e in later_ev:
        e["decisive"] = n_after * 2 >= n
    when = (f"{n_after} of the {n} posts repeating it were published on or after {_fmt_day(change)}" if n_after
            else f"all {n} posts repeating it were published before {_fmt_day(change)}")
    if first == "supports" and n_after * 2 >= n:
        return ("Potentially Misleading", 0.5,
                f"Outdated: {names(first_ev)} reported this as fact ({span(first_d)}), but later reporting by "
                f"{names(later_ev)} (from {_fmt_day(change)}) shows the situation changed. {when[0].upper() + when[1:]}, so "
                "they repeat a claim that was no longer accurate.")
    if first == "supports":
        return ("Supported", 0.5,
                f"Accurate when posted: {names(first_ev)} reported this as fact ({span(first_d)}) and {when}. Later "
                f"reporting by {names(later_ev)} (from {_fmt_day(change)}) shows the situation changed afterwards.")
    if n_after * 2 >= n:
        return ("Supported", 0.5,
                f"Early reports by {names(first_ev)} ({span(first_d)}) differed, but later reporting by "
                f"{names(later_ev)} (from {_fmt_day(change)}) confirms it, and {when}.")
    return ("Supported", 0.4,
            f"Confirmed later: when the posts were published ({when}), reporting by {names(first_ev)} "
            f"({span(first_d)}) differed from the claim; it was confirmed by {names(later_ev)} (from "
            f"{_fmt_day(change)}). The posts got ahead of the reporting, so confidence is Low.")


def _sources_phrase(ctx: dict) -> str:
    parts = []
    if ctx["has_fc"]:
        parts.append("fact-check")
    if ctx["n_ref"]:
        parts.append("reference source")
    if ctx["news_domains"]:
        d = ctx["news_domains"]
        parts.append(f"{len(d)} news outlet{'s' if len(d) > 1 else ''}: " + ", ".join(d[:4]) + ("..." if len(d) > 4 else ""))
    return "; ".join(parts)


def _decide_core(sup, con, part, ctx, check_worthy, src, sources_searched, mis=(), und=()):
    def conf(base: float) -> float:
        c = base + (0.25 if ctx["has_fc"] else 0) + 0.12 * min(2, ctx["n_ref"]) \
            + 0.06 * min(4, len(ctx["news_domains"])) - (0.15 if ctx["heuristic_only"] else 0)
        if not ctx["has_fc"] and not ctx["n_ref"]:
            c = min(c, 0.7)                  # news reporting alone never yields "High" confidence
            if ctx["news_domains"] and not ctx["recognised"]:
                c = min(c, 0.5)              # only outlets outside the recognised list: "Low"
        return round(min(0.95, max(0.2, c)), 2)

    if not check_worthy:
        return ("Insufficient Information", 0.3,
                "The statement is too vague or not a checkable factual assertion, so it was not assessed.")
    if sup and con:
        return (INSUFFICIENT, 0.35, f"Evidence conflicts ({len(sup)} supporting, {len(con)} contradicting), so "
                "there is not enough information to decide. Analyst review required.")
    if part:
        return ("Potentially Misleading", conf(0.45),
                f"{len(part)} evidence document(s) indicate the claim is partly accurate but exaggerated or missing "
                "key context" + (f"; {len(con)} contradict it" if con else "") + f" ({_sources_phrase(ctx)}).")
    if und and not con and not sup:
        n = len({e.get("outlet") or e.get("source_name") for e in und})
        return ("Potentially Misleading", conf(0.45),
                f"The claim states this as fact, but {n} independent outlets report that officials or investigators "
                f"found no evidence for it ({_sources_phrase(ctx)}). Unproven is not the same as false, so the claim "
                "is rated misleading rather than contradicted.")
    if mis and not con and not sup:
        return ("Potentially Misleading", conf(0.4),
                f"{len({e.get('outlet') or e.get('source_name') for e in mis})} independent outlets report this assertion "
                f"about a different person or organisation than the claim names ({_sources_phrase(ctx)}): the claim "
                "appears to misattribute the reporting.")
    if con:
        return ("Contradicted", conf(0.45), f"Contradicted by {len(con)} evidence document(s) ({_sources_phrase(ctx)}).")
    if sup:
        return ("Supported", conf(0.45), f"Supported by {len(sup)} evidence document(s) ({_sources_phrase(ctx)}).")
    return (INSUFFICIENT, 0.3,
            f"Not enough information: no document addressing this claim was found in: {src}. This is not a finding "
            "that the claim is false.")


# ------------------------------------------------------------------------------------------------
class FactCheckProvider:
    """Google Fact Check Tools API (live) or the synthetic records (demo)."""

    def __init__(self, mode: str, conn=None):
        self.mode = mode
        self.enabled = mode == "demo" or settings.factcheck_configured
        self.calls = 0
        self.errors: list[str] = []
        if mode == "live" and self.enabled:
            from ..collectors.http import CachedClient
            self.http = CachedClient(ttl_hours=24, conn=conn)

    @property
    def name(self) -> str:
        return "synthetic fact-check records (demo)" if self.mode == "demo" else "Google Fact Check Tools API"

    def search(self, query: str) -> list[dict]:
        """`query` should be a few keywords: the API matches claim texts/titles; long sentences return nothing."""
        if not self.enabled:
            return []
        if self.mode == "demo":
            from ..demo.generator import demo_factchecks
            return demo_factchecks()
        q = query.strip()[:120]
        if not q:
            return []
        try:
            data, _ = self.http.get_json("https://factchecktools.googleapis.com/v1alpha1/claims:search",
                                         {"query": q, "pageSize": 10, "key": settings.factcheck_api_key})
            self.calls += 1
            return data.get("claims", [])
        except Exception as e:  # network/API problems must not stop the analysis
            self.errors.append(str(e)[:200])
            return []


class MatchList(BaseModel):
    matches: list[int] = Field(description="Numbers of the fact-checks that review the SAME assertion as the claim")


SAME_CLAIM_SYSTEM = """You match a CLAIM against numbered fact-checked assertions. Return the numbers of those that
review the SAME factual assertion (same event, same person, same quantity or cause). A related topic is not enough;
return an empty list if none match. A fact-check of a PHOTO, VIDEO, IMAGE or QUOTE ("this photo shows X") reviews
that media item, not the underlying event: it matches only if the claim is about that same media item.
Return JSON only."""

MEDIA = re.compile(r"\b(photos?|pictures?|images?|videos?|clips?|footage|screenshots?|viral (?:post|clip|image))\b", re.I)


def media_only_review(claim: str, reviewed: str) -> bool:
    """A fact-check of a photo/video (e.g. "this photo shows Alice Huang") rates the media's identification, not
    the event itself; its rating must not decide a claim that is not about that media."""
    return bool(MEDIA.search(reviewed or "")) and not MEDIA.search(claim)


def speech_only_review(claim: str, reviewed: str) -> bool:
    """A fact-check of whether someone SAID something ("Singapore's PM said the Trump administration blocked ...",
    rated False because he never said it) rates the attribution, not the event; it must not decide a claim that
    is not itself about that statement."""
    head = " ".join((reviewed or "").split()[:14])
    return bool(REPORTED_SPEECH.search(head)) and not REPORTED_SPEECH.search(claim)


def factcheck_context_only(claim: str, reviewed: str) -> str:
    """Reason a matched fact-check is context only for this claim ('' = it may decide)."""
    if media_only_review(claim, reviewed):
        return "fact-check reviews a photo/video, not this claim (context only)"
    if speech_only_review(claim, reviewed):
        return "fact-check rates whether someone said this, not the event itself (context only)"
    return ""


def claim_since(claim: str, window_start) -> "datetime | None":
    """A claim naming an earlier year ("won all 8 golds at the 2025 World Cup") is searched from that year on:
    the default news window (30 days before the date range) can never contain the reporting of such an event."""
    from datetime import datetime, timezone
    years = [int(y) for y in re.findall(r"\b(19[5-9]\d|20\d\d)\b", claim)]
    early = [y for y in years if y < window_start.year]
    return datetime(max(min(early), window_start.year - 5), 1, 1, tzinfo=timezone.utc) if early else None


COUNTER_SLOTS = 3         # of the MAX_HEADLINES per claim, reserved for headlines that deny / find no evidence
PREFILTER = 400           # candidates kept (by shared words) before the TF-IDF ranking of one claim
ARTICLE_FETCH = 5         # per claim, the top headlines whose article text is read (direct publisher links only)


def pick_headlines(claim: str, cands: list[dict]) -> list[dict]:
    """The MAX_HEADLINES candidates most similar to the claim (TF-IDF >= 0.1). Always looks for counter-evidence:
    dozens of near-identical headlines repeating an assertion can crowd out the few reporting that it was denied or
    that no evidence was found, so COUNTER_SLOTS places go to the most similar of those."""
    if not cands:
        return []
    text = lambda a: a["title"] + " " + (a.get("snippet") or "")
    # cheap word-overlap prefilter: the pool (claim + narrative + challenge searches + collected outlet posts) can hold
    # thousands of texts; a character-n-gram TF-IDF fitted on all of them per claim exhausted memory (inv 6, 7 Dec)
    want = set(textutil.tokens(claim))
    overlap = [len(want & set(textutil.tokens(text(a)))) for a in cands]
    if len(cands) > PREFILTER:
        keep = sorted(range(len(cands)), key=lambda j: -overlap[j])[:PREFILTER]
        cands, overlap = [cands[j] for j in keep], [overlap[j] for j in keep]
    try:
        M = tfidf_matrix([claim] + [text(a) for a in cands])
        S = sim_matrix(M[:1], M[1:])[0]
    except MemoryError:                                  # low memory: rank by shared words instead of failing the run
        S = np.array([o / max(1, len(want)) for o in overlap], dtype=float)
    ranked = [cands[j] for j in np.argsort(-S) if S[j] >= 0.1]
    counter = [a for a in ranked if COUNTER.search(a["title"] + " " + (a.get("snippet") or ""))][:COUNTER_SLOTS]
    top = [a for a in ranked if a not in counter][:MAX_HEADLINES - len(counter)]
    return top + [a for a in counter if a not in top]


def guard_text(headline: str, full: str, quote: str) -> str:
    """Text the rule guards check: the headline (+ summary) if the quote is there, else the excerpt sentence."""
    q = " ".join((quote or "").lower().split())
    if not q or q in " ".join(headline.lower().split()):
        return headline
    for s in re.split(r"(?<=[.!?])\s+|\s…\s", full):
        if q in " ".join(s.lower().split()):
            return s.strip(" []")
    return headline


NAME_TOKEN = re.compile(r"\b(?:[A-Z][a-zA-Z]+|[A-Z]{2,}|[A-Z]+\d+[A-Za-z]*)\b")


GENERIC_CAPS = {"CEO", "CFO", "COO", "CTO", "US", "USA", "UK", "EU", "UN", "AI", "GPU", "GPUS", "CPU", "TV",
                "PRESIDENT", "SENATOR", "SECRETARY", "MINISTER", "CHAIRMAN", "DIRECTOR", "OFFICIALS"}


# Accusations a document must state itself before it can confirm a claim making them: "chips were diverted to China"
# does not confirm "Jensen Huang sold chips illegally" (Jensen re-check, 2026-12-08: Supported from 4 such headlines).
ACCUSATION_FAMILIES = {
    "illegal": r"illegal\w*|unlawful\w*|against the law|violat\w*",
    "spy": r"spy|spie[sd]|spying|espionage|intelligence (?:asset|agent|operative)|agent of|double agent",
    "crime": r"crim(?:e|es|inal\w*)|felon\w*|indict\w*|charged",
    "guilty": r"guilty|convict\w*",
    "fraud": r"fraud\w*|scam\w*|deceiv\w*|deception",
    "bribe": r"brib\w*|kickback\w*",
    "corrupt": r"corrupt\w*",
    "treason": r"treason|traitor\w*|sold out",
    "theft": r"steal\w*|stole\w*|theft|stolen",
    "launder": r"launder\w*",
}
_ACC_RE = {k: re.compile(r"\b(?:" + v + r")\b", re.I) for k, v in ACCUSATION_FAMILIES.items()}


def accusation_absent(claim: str, text: str) -> str:
    """The accusation family the claim makes but the document does not state ('' if none is missing)."""
    for k, rx in _ACC_RE.items():
        if rx.search(claim or "") and not rx.search(text or ""):
            return k
    return ""


def names_absent(claim: str, text: str) -> bool:
    """The claim names people/organisations, and the document names none of them ("Huang is found guilty" vs a
    headline about Huawei). Such a document cannot confirm or refute the claim, whatever a model says."""
    names = {m.group(0).lower() for m in NAME_TOKEN.finditer(claim)
             if m.group(0).lower() not in textutil.STOPWORDS and m.group(0).upper() not in GENERIC_CAPS
             and len(m.group(0)) > 1}
    if not names:
        return False
    src = " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()) + " "
    return not any(f" {n} " in src for n in names)


def ungrounded_names(claim: str, texts: list[str]) -> list[str]:
    """Proper names in the claim (after its first word) that none of the texts mention, grouped into phrases
    ("Xi Jinping"). Possessives and case are ignored."""
    src = " " + re.sub(r"[^a-z0-9]+", " ", " ".join(texts).lower()) + " "
    out, run = [], []
    for m in NAME_TOKEN.finditer(claim):
        w = m.group(0)
        if m.start() == 0 or w.lower() in textutil.STOPWORDS or len(w) < 2 or w.upper() in GENERIC_CAPS:
            continue
        miss = f" {w.lower()} " not in src
        if miss and run and claim[run[-1][1]:m.start()].strip() == "":
            run.append((w, m.end()))
        elif miss:
            if run:
                out.append(" ".join(x for x, _ in run))
            run = [(w, m.end())]
        elif run:
            out.append(" ".join(x for x, _ in run))
            run = []
    if run:
        out.append(" ".join(x for x, _ in run))
    return out


APPROX = re.compile(r"\b(about|around|roughly|approximately|approx|nearly|almost|close to|some|more than|over|"
                    r"less than|under|up to|just over|just under)\s*$|~\s*$", re.I)
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(trillion|tn|t|billion|bn|b|million|mn|m)\b", re.I)
_SCALE_VALUE = {"t": 1e12, "tn": 1e12, "trillion": 1e12, "b": 1e9, "bn": 1e9, "billion": 1e9,
                "m": 1e6, "mn": 1e6, "million": 1e6}


def _amounts(text: str) -> list[tuple[float, bool]]:
    """(value, approximate?) for every scaled amount in the text ("nearly $1tn" -> (1e12, True))."""
    t = re.sub(r"(?<=\d),(?=\d)", "", text or "")
    out = []
    for m in _AMOUNT.finditer(t):
        before = t[max(0, m.start() - 20):m.start()].rstrip("$€£ ")
        out.append((float(m.group(1)) * _SCALE_VALUE[m.group(2).lower()], bool(APPROX.search(before))))
    return out


def approx_grounded(token: str, claim: str, texts: list[str], tol: float = 0.10) -> bool:
    """A missing amount ("950 billion") counts as confirmed when a document states the same amount within tol and the
    claim or the document marks its figure as approximate ("about", "nearly", ...). Exact figures need exact matches."""
    mine = _amounts(token)
    if not mine:
        return False
    val = mine[0][0]
    claim_approx = any(abs(v - val) < 1e-6 * val and a for v, a in _amounts(claim))
    for text in texts:
        for v, a in _amounts(text):
            if v and abs(v - val) / max(v, val) <= tol and (claim_approx or a):
                return True
    return False


_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent\b|per cent\b)", re.I)


def _figures(text: str) -> dict[str, list[tuple[float, bool, int]]]:
    """{"percent": [...], "amount": [...]} with (value, approximate?, decimals) for each figure in the text."""
    t = re.sub(r"(?<=\d),(?=\d)", "", text or "")
    out: dict[str, list[tuple[float, bool, int]]] = {"percent": [], "amount": []}
    for kind, rx in (("percent", _PERCENT), ("amount", _AMOUNT)):
        for m in rx.finditer(t):
            before = t[max(0, m.start() - 20):m.start()].rstrip("$€£ ")
            num = m.group(1)
            val = float(num) * (_SCALE_VALUE[m.group(2).lower()] if kind == "amount" else 1)
            out[kind].append((val, bool(APPROX.search(before)), len(num.split(".")[1]) if "." in num else 0))
    return out


def _same_figure(c: tuple[float, bool, int], d: tuple[float, bool, int]) -> bool:
    (cv, ca, cdec), (dv, da, _) = c, d
    if ca or da:                                   # "about 8%" ~ "8.4%": within 10 %
        return abs(cv - dv) <= 0.10 * max(abs(cv), abs(dv))
    return round(dv, cdec) == round(cv, cdec) or abs(cv - dv) <= 0.005 * max(abs(cv), abs(dv))


def figure_mismatch(claim: str, doc: str) -> str:
    """A document stating a DIFFERENT figure of the same kind than the claim ("down 4.5%" for a claim of "fell 8.4%")
    reports another event or another measurement: it neither confirms the claim nor, alone, refutes it.
    Returns a short description, or "" when the figures agree or one side has none."""
    cf, df = _figures(claim), _figures(doc)
    for kind in ("percent", "amount"):
        if cf[kind] and df[kind] and not any(_same_figure(c, d) for c in cf[kind] for d in df[kind]):
            fmt = (lambda v: f"{v:g}%") if kind == "percent" else (lambda v: f"{v / 1e9:g} billion")
            return (f"the document reports {', '.join(fmt(d[0]) for d in df[kind][:3])}, the claim "
                    f"{', '.join(fmt(c[0]) for c in cf[kind][:2])}")
    return ""


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
CLAIM_DAY = re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b|\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}", re.I)


def published_day_matches(claim: str, doc_dates: list[str]) -> list[tuple[str, str]]:
    """(day, month word) pairs of dates named in the claim ("December 3", "3 Dec") that a supporting document's
    publication date confirms: published on that day or the day after (time zones, overnight reporting)."""
    import datetime as _dt
    days = set()
    for d in doc_dates:
        try:
            days.add(_dt.date.fromisoformat(d[:10]))
        except ValueError:
            pass
    out = []
    for m in CLAIM_DAY.finditer(claim):
        mon_word, day = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        mon = next((i + 1 for i, name in enumerate(_MONTHS) if name.startswith(mon_word.lower().rstrip(".")[:3])), 0)
        if not mon:
            continue
        for pub in days:
            try:
                named = _dt.date(pub.year, mon, int(day))
            except ValueError:
                continue
            if 0 <= (pub - named).days <= 1:
                out.append((day, mon_word.rstrip(".")))
                break
    return out


def unconfirmed_details(claim: str, evidence: list[dict], verdict: str, confidence: float, explanation: str):
    """A "Supported" claim whose specific numbers or dates appear in none of the supporting documents is not
    supported as worded ("interim CEO since 2013" when outlets only confirm "interim CEO"): Insufficient Information, with the
    confirmed core named. Fact-checks and reference sources are trusted as a whole."""
    if verdict != "Supported":
        return verdict, confidence, explanation
    sup = [e for e in evidence if e.get("stance") == "supports" and e.get("kind") in ("news_report",)]
    if not sup or any(e.get("stance") == "supports" and e.get("kind") in ("fact_check", "reference_source")
                      for e in evidence):
        return verdict, confidence, explanation
    texts = [" ".join(str(e.get(k) or "") for k in ("title", "snippet", "quote", "article_excerpt")) for e in sup]
    years = {str(e.get("date") or "")[:4] for e in sup}            # a headline rarely repeats its own year
    missing = [m for m in ungrounded_numbers(claim, texts) if m.rstrip(".,") not in years]
    # headlines that confirm only the core event must at least name the people and things the claim names
    if all("core event only" in (e.get("stance_method") or "") for e in sup):
        missing += ungrounded_names(claim, texts)
    # nor its own day: "on December 3" is confirmed by a supporting report published that day or the next
    for day_tok, month_tok in published_day_matches(claim, [str(e.get("date") or "") for e in sup]):
        missing = [m for m in missing if m.rstrip(".,").lower() not in (day_tok, month_tok.lower())]
    # "about $950 billion" is confirmed by "nearly $1tn": same amount within 10 % when either side says it is approximate
    missing = [m for m in missing if not approx_grounded(m, claim, texts)]
    if not missing:
        return verdict, confidence, explanation
    outlets = sorted({e.get("source_name") or e.get("outlet") or "" for e in sup} - {""})
    return (INSUFFICIENT, 0.45,
            f"{len(outlets)} outlet(s) ({', '.join(outlets[:4])}) confirm the core of this claim, but none confirms "
            f"the specific detail(s) {', '.join(repr(m) for m in missing)}, so there is not enough information to "
            "assess the claim as worded.")


YEAR_TOKEN = re.compile(r"(?:19|20)\d\d")


def search_query_for(claim: str, llm_query: str = "") -> str:
    """Short keyword query: the LLM's suggestion, else capitalised names + distinctive words. Years the claim does not
    name are dropped from the suggestion (a model can loop "2024 2023 2022 ..." in this field) and it is cut to
    8 words."""
    if llm_query:
        words = [w for w in llm_query.split() if not (YEAR_TOKEN.fullmatch(w.strip(",.")) and w.strip(",.") not in claim)]
        if len(words) >= 2:
            return " ".join(words[:8])
    names = re.findall(r"\b[A-Z][\w-]+(?:\s+[A-Z][\w-]+)*", re.sub(r"'s\b", "", claim))
    words = [w for w in textutil.tokens(re.sub(r"'s\b", "", claim)) if len(w) > 3 and not w.isdigit()]
    out: list[str] = []
    seen: set[str] = set()
    for part in [n for n in names if n.lower() not in textutil.STOPWORDS] + words:
        for w in part.split():
            if w.lower() not in seen and len(out) < 6:
                seen.add(w.lower())
                out.append(w)
    return " ".join(out)


NARR_FRAME = re.compile(r"^\s*(?:(?:reports?|claims?|posts?|videos?|users?|comments?|discussions?|speculation|rumou?rs?|"
                        r"allegations?|accounts?)\s+(?:that|about|over|of|on|claiming|saying|suggesting)?\s*|"
                        r"(?:posts?|users?|videos?|comments?)\s+(?:claim|suggest|say|allege|question|criticize|criticise|"
                        r"mock|celebrate|praise|discuss|share|debate|react to|joke about|speculate about|"
                        r"speculate that)\s+(?:that\s+)?)", re.I)
NARR_NOISE = {"posts", "claims", "claim", "reports", "report", "users", "mock", "mocks", "celebrate", "celebrates",
              "criticize", "criticise", "suggest", "suggests", "amid", "specific", "regarding", "various"}


def narrative_query(title: str) -> str:
    """Search keywords for a narrative title: drop the framing ('Reports that', 'Posts mock claims that') and keep
    the names and distinctive words of the story itself."""
    t = title or ""
    for _ in range(2):                                   # "Posts mock claims that X" -> "X"
        t = NARR_FRAME.sub("", t, count=1)
    t = " ".join(w for w in t.split() if w.lower().strip(".,:;") not in NARR_NOISE)
    return search_query_for(t) if len(t.split()) >= 2 else ""


CHALLENGE_TERMS = '(false OR denies OR denied OR "no evidence" OR debunked OR "fact check" OR misleading OR hoax)'


def challenge_query(query: str, words: int = 3) -> str:
    """A refutation-seeking search for a claim: its core keywords plus words that denials and debunks use. Plain keyword
    searches mostly return coverage that repeats an allegation; this one brings the reports that dispute it to the top.
    (No 'confirmed' variant: a confirmation-framed search returns the same allegation coverage as the plain one.)
    The results only join the shared pool; the judge still decides every stance."""
    core = " ".join(query.split()[:words])
    return f"{core} {CHALLENGE_TERMS}" if len(core.split()) >= 2 else ""


def _match_factchecks(claim: str, records: list[dict], llm: LLMGateway | None = None) -> list[tuple[dict, dict, float]]:
    """Fact-check records that review the same assertion. Lexical similarity shortlists; with an LLM the match is
    confirmed in one call per claim; without one a stricter similarity threshold applies."""
    uniq, seen = [], set()
    for r in records:
        k = (r.get("text") or "")[:200]
        if k and k not in seen:
            seen.add(k)
            uniq.append(r)
    if not uniq:
        return []
    M = tfidf_matrix([claim] + [r.get("text", "") for r in uniq])
    S = sim_matrix(M[:1], M[1:])[0]
    short = [(r, float(sc)) for r, sc in sorted(zip(uniq, S), key=lambda x: -x[1]) if sc >= 0.12][:8]
    if not short:
        return []
    if llm is not None:
        listing = "\n".join(f"[{k + 1}] {r.get('text', '')[:300]}" for k, (r, _) in enumerate(short))
        v = llm.structured("factcheck_match", SAME_CLAIM_SYSTEM,
                           f"CLAIM: {claim}\n\nFACT-CHECKED ASSERTIONS:\n{listing}", MatchList, max_tokens=120)
        chosen = {k - 1 for k in v.matches} if v is not None else \
            {k for k, (_, sc) in enumerate(short) if sc >= 0.35}
    else:
        chosen = {k for k, (_, sc) in enumerate(short) if sc >= 0.35}
    out = []
    for k, (r, sc) in enumerate(short):
        if k in chosen:
            for cr in r.get("claimReview", [])[:2]:
                out.append((r, cr, sc))
    return out[:3]


def allegation_candidates(claim: str, evidence: list[dict]) -> list[dict]:
    """Headlines the stance judge read as covering the claim only as an allegation/denial, when the claim states it
    as fact and no document confirms or refutes it - the "allegation stated as fact" case needs a confirmation."""
    if not asserts_as_fact(claim) or any(e.get("stance") in ("supports", "contradicts", "partially_supports",
                                                             "undermines", "misattributed") for e in evidence):
        return []
    cand = [e for e in evidence if e.get("kind") == "news_report" and e.get("stance") == "mentions"
            and JUDGE_ALLEGATION_NOTE in (e.get("stance_method") or "")]
    return cand if len({e.get("source_name") or e.get("outlet") for e in cand}) >= 2 else []


def confirm_allegations(claim: str, evidence: list[dict], llm: LLMGateway | None) -> int:
    """One focused judge question: which of these allegation/denial headlines are about the SAME assertion as the
    claim (not a related or opposite one)? Marks the confirmed ones; without an answer nothing is marked, so the claim
    stays Insufficient Information. Returns the number confirmed."""
    cand = allegation_candidates(claim, evidence)
    if not cand or llm is None:
        return 0
    listing = "\n".join(f"[{k + 1}] {e.get('title') or ''}" for k, e in enumerate(cand[:12]))
    v = llm.structured("allegation_match", ALLEGATION_MATCH_SYSTEM, f"CLAIM: {claim}\n\nHEADLINES:\n{listing}",
                       MatchList, max_tokens=120)
    if v is None:
        return 0
    n = 0
    for k in {m - 1 for m in v.matches if 1 <= m <= len(cand[:12])}:
        cand[k]["stance_method"] = (cand[k].get("stance_method") or "") + f"; {SAME_ASSERTION_NOTE} ({llm.last_model})"
        n += 1
    return n


def demote_misattribution(claim: str, evidence: list[dict]) -> None:
    """If any retrieved headline applies the claim's label to the claim's own subject, the story IS about that
    subject: "misattributed" readings of other headlines become "mentions" (an allegation is not a misattribution)."""
    if not any(e.get("stance") == "misattributed" for e in evidence):
        return
    if any(label_applied_to_subject(claim, e.get("title") or "") for e in evidence if e["kind"] == "news_report"):
        for e in evidence:
            if e.get("stance") == "misattributed":
                e["stance"] = "mentions"
                e["stance_method"] = ("rule: other headlines apply the label to the claim's subject itself, "
                                      "so this is not a misattribution")


def _overlap(claim: str, text: str) -> float:
    ct = set(textutil.tokens(claim))
    return len(ct & set(textutil.tokens(text))) / len(ct) if ct else 0.0


HEDGE_WINDOW = 2
SCARE_QUOTE = re.compile(r"(?<![\w])['‘\"“]([^'’\"”]{2,40})['’\"”](?![\w])")


def _stem(w: str) -> str:
    return w[:5] if len(w) >= 4 else w


def hedges_claim(claim: str, title: str) -> bool:
    """The headline hedges (alleged, suspected, probe...) a word of the claim itself. "Huang resigns after affair with
    alleged spy" hedges only the spy detail, so it still reports the resignation as fact; "affair with suspected
    Chinese spy" hedges the claim "Alice Huang is a Chinese spy"."""
    words = re.findall(r"[\w']+", textutil.normalize(title))
    own = {_stem(t) for t in textutil.tokens(claim)}
    # scare quotes around one or two words ("affair with 'spy'") hedge them like "alleged" does
    for q in SCARE_QUOTE.findall(title or ""):
        if len(q.split()) <= 2 and any(_stem(t) in own for t in textutil.tokens(q)):
            return True
    for k, w in enumerate(words):
        if ALLEGATION.fullmatch(w):
            near = words[max(0, k - HEDGE_WINDOW):k] + words[k + 1:k + 1 + HEDGE_WINDOW]
            if any(_stem(n) in own for n in near if n not in textutil.STOPWORDS):
                return True
    return False


def news_evidence(claim: str, articles: list[dict], llm: LLMGateway | None, reader=None) -> list[dict]:
    """Stance of each headline towards the claim (one LLM call per claim; quotes verified). With a reader
    (news.ArticleText), the most claim-relevant sentences of the top articles are judged with their headline."""
    from .news import NEWS_STANCE_SYSTEM, STANCE_MAP, HeadlineStances, article_excerpt
    arts = [dict(a) for a in articles[:MAX_HEADLINES]]
    if not arts:
        return []
    if reader is not None and llm is not None:
        for a in arts[:ARTICLE_FETCH]:
            if a.get("origin") == "collected":
                continue
            url = a.get("url") or ""
            if "news.google.com" in url and getattr(reader, "resolve", None):
                url = reader.resolve(a["title"]) or ""
                if url:
                    a["article_url"] = url
            a["article_excerpt"] = article_excerpt(reader.paragraphs(url), claim) if url else ""
    # headline plus the feed's one-line summary (Bing) plus the article excerpt: more context, same verification
    head = [a["title"] + (f" — {a['snippet']}" if a.get("snippet") else "") for a in arts]
    txt = [h + (f" [Article: {a['article_excerpt']}]" if a.get("article_excerpt") else "") for h, a in zip(head, arts)]
    stances: dict[int, tuple[str, str, str]] = {}
    if llm is not None:
        listing = "\n".join(f"[{k + 1}] {t}" for k, t in enumerate(txt))
        v = llm.structured("news_stance", NEWS_STANCE_SYSTEM, f"CLAIM: {claim}\n\nHEADLINES:\n{listing}",
                           HeadlineStances, max_tokens=1200)
        items, how = (v.items if v is not None else None), "headline quote verified"
        if items:
            for h in items:
                if 1 <= h.n <= len(arts):
                    st = STANCE_MAP[h.stance]
                    if st != "unrelated" and not quote_verified(h.quote, txt[h.n - 1]):
                        continue                      # unverifiable quote: discard this judgement
                    # A headline hedged as an allegation ("suspected", "alleged", "accused") never reports the
                    # claim as fact, whatever the model says. The rules read the headline, or - when the quote comes
                    # from the article excerpt - the sentence of the excerpt that contains the quote.
                    title = guard_text(head[h.n - 1], txt[h.n - 1], h.quote)
                    if st in ("supports", "contradicts", "partially_supports") and hedges_claim(claim, title) \
                            and not ALLEGATION.search(claim):
                        st = "mentions"
                    figure_note = ""
                    # headlines about memes/jokes/reactions report that people joke about it, not that it happened
                    if st in ("supports", "partially_supports") and REACTION.search(title):
                        st = "mentions"
                    # a document naming none of the claim's people/organisations cannot decide it (model misread)
                    if st in ("supports", "contradicts", "partially_supports", "undermines") \
                            and names_absent(claim, txt[h.n - 1]):
                        st = "mentions"
                    # an accusation the document does not state itself (illegal, spy, fraud...) is not confirmed by it
                    if st in ("supports", "partially_supports"):
                        acc = accusation_absent(claim, txt[h.n - 1])
                        if acc:
                            st = "mentions"
                            figure_note = f"; rule: the document does not state the accusation ({acc})"
                    # a different figure of the same kind ("down 4.5%" vs "fell 8.4%") is another event, not support
                    if st in ("supports", "partially_supports"):
                        fm = figure_mismatch(claim, guard_text(title, txt[h.n - 1], h.quote or ""))
                        if fm:
                            st = "mentions"
                            figure_note = f"; rule: different figure ({fm})"
                    # a claim that someone SAID something is refuted only by a denial/misquote, not by other
                    # people disagreeing with what was said
                    if st == "contradicts" and REPORTED_SPEECH.search(claim) and not SPEECH_DENIAL.search(title):
                        st = "mentions"
                    # "no evidence found" needs the words for it in the document ("Who is Lori Huang?" is not)
                    if st == "undermines" and not NO_EVIDENCE.search(title):
                        st = "mentions"
                    allegation_note = ""
                    # "no evidence found": agrees with a claim that itself says there is no evidence; undermines only
                    # a claim stated as fact; says nothing about a claim that only reports an accusation
                    if st == "undermines":
                        if NO_EVIDENCE.search(claim):
                            st = "supports"
                        elif ALLEGATION.search(claim) or NEGATION.search(claim):
                            st = "mentions"
                    # a claim that only reports an ACCUSATION ("X is accused of spying") is confirmed by headlines
                    # reporting that accusation (not by denials)
                    elif h.stance == "allegation_or_denial" and ACCUSED_CLAIM.search(claim)                             and ALLEGATION.search(title) and not DENIAL.search(title):
                        st = "supports"
                        allegation_note = "; the claim reports an accusation and the headline reports that accusation"
                    core_only = False
                    if st == "partially_supports":
                        # for a headline, "partly confirms" means the core event is confirmed and a detail is not
                        # in the headline - not that the claim exaggerates (that would need a refuting source)
                        st, core_only = "supports", True
                    # a refutation needs opposite polarity: "no evidence" in both claim and headline is agreement
                    if st == "contradicts" and not _polarity_disagrees(claim, title):
                        st = "mentions"
                    method = f"llm:{llm.last_model} ({how})" + allegation_note + figure_note
                    if h.stance == "allegation_or_denial" and st == "mentions":
                        method += "; " + JUDGE_ALLEGATION_NOTE
                    if core_only:
                        method += "; core event only - some details not in the headline"
                    if no_evidence_for_label(claim, title) and st not in ("contradicts", "undermines"):
                        st, method = "undermines", "rule: headline reports no evidence for the claim's label"
                    elif label_applied_elsewhere(claim, title) and st not in ("contradicts", "undermines"):
                        st, method = "misattributed", "rule: headline applies the label to another party"
                    elif st == "misattributed":
                        # the model's "different subject" alone is unreliable (it misread "Hackers use X, warns
                        # Microsoft" as being about another party): only the deterministic label rule may say so
                        st = "mentions"
                    stances[h.n - 1] = (st, h.quote, method)
                    continue
                    stances[h.n - 1] = (st, h.quote, f"llm:{llm.last_model} (headline quote verified)")
    if not stances:
        for k, a in enumerate(arts):
            st, q = heuristic_stance(claim, txt[k])
            stances[k] = (st, q, "heuristic (headline lexical overlap)")
    for k, a in enumerate(arts):            # headlines the model skipped or judged unrelated
        if k not in stances or stances[k][0] in ("unrelated", "mentions"):
            if no_evidence_for_label(claim, txt[k]):
                stances[k] = ("undermines", "", "rule: headline reports no evidence for the claim's label")
            elif label_applied_elsewhere(claim, txt[k]):
                stances[k] = ("misattributed", "", "rule: headline applies the label to another party")
    out = []
    for k, (st, q, method) in stances.items():
        if st == "unrelated":
            continue
        a = arts[k]
        out.append({"kind": "news_report", "source_name": a.get("outlet_name") or a["domain"],
                    "outlet": outlet_key(a["domain"]), "snippet": a.get("snippet") or None,
                    "url": a["url"], "title": a["title"], "date": a["date"], "quote": q, "stance": st,
                    "stance_method": method, "origin": a.get("origin", "gdelt"), "item_id": a.get("item_id"),
                    "is_synthetic": bool(a.get("is_synthetic")), "found_by_query": a.get("found_by_query"), "found_via": a.get("found_via"),
                    "article_excerpt": a.get("article_excerpt") or None, "article_url": a.get("article_url")})
    return out


def run(conn: sqlite3.Connection, corpus: Corpus, llm: LLMGateway | None, progress=lambda p, m, unit=None: None) -> dict:
    """Claims step. AI calls, news searches and article reads run NVIDIA_WORKERS at a time (socmint/parallel.py); the
    connection and the progress callback are shared under one lock, results are stored in the sequential order."""
    from ..parallel import LockedConn, locked
    conn = LockedConn(conn)
    progress = locked(progress, conn.lock)
    prev = llm.conn if llm is not None else None
    if llm is not None:
        llm.conn = conn
    try:
        return _run(conn, corpus, llm, progress)
    finally:
        if llm is not None:
            llm.conn = prev


def _run(conn, corpus: Corpus, llm: LLMGateway | None, progress) -> dict:
    from ..parallel import pmap
    inv = corpus.inv
    use_llm = llm is not None and llm.provider is not None
    judge = llm is not None and llm.can_judge          # evidence judging by the AI model
    removed: dict[int, dict] = {}
    side: dict[str, str] = {}
    if judge:
        # every narrative, not only the fact-checked ones: off-topic spam is removed from all results
        progress(0.0, "Checking narratives are on topic")
        alln = rows(conn, "SELECT id, title, representative_ids, size FROM narratives WHERE investigation_id=?",
                    (inv["id"],))
        judged = narrative_focus(conn, alln, corpus, llm)
        spam = {k: reason for k, (label, reason) in judged.items() if label == "spam"}
        # Removal is final, so the AI's judgement alone is not enough: the posts must also show hashtag hijacking.
        # (Artex test: the AI also called "comments distrusting digital security" and "AI agents accelerate
        # cyberattacks" unrelated - real discussion around the topic, which stays.)
        share = {nid: hashtag_carried_share(conn, nid, corpus) for nid in spam}
        removed = remove_off_topic(conn, corpus, {k: v for k, v in spam.items() if share[k] >= HIJACK_SHARE}, alln)
        # side discussions (and "spam" without hijacking) stay visible but are not fact-checked
        side = {str(k): reason for k, (label, reason) in judged.items() if k not in removed}
    for n in rows(conn, "SELECT id, title FROM narratives WHERE investigation_id=?", (inv["id"],)):
        if str(n["id"]) not in side and title_says_unrelated(n["title"], inv):
            side[str(n["id"])] = "the narrative's own title says it is unrelated to the investigation topic"
    narratives, selection = select_narratives(conn, inv, exclude={int(k) for k in side})
    if side:
        selection["side_discussion"] = side
    if removed:
        selection["off_topic"] = {str(k): v["reason"] for k, v in removed.items()}
        selection["off_topic_removed"] = {"narratives": len(removed), "posts": sum(v["posts"] for v in removed.values()),
                                          "titles": {str(k): v["title"] for k, v in removed.items()}}
    meta = {"extraction": "llm" if use_llm else "deterministic", "claims": 0, "llm_extraction_failures": 0,
            "stance_llm": 0, "stance_heuristic": 0, "quotes_rejected": 0, "ungrounded_claims_dropped": 0,
            "selection": selection}
    meta_lock = threading.Lock()

    def bump(key: str, n: int = 1) -> None:
        with meta_lock:
            meta[key] = meta.get(key, 0) + n
    raw: list[dict] = []
    progress(0.0, "Extracting claims", unit=("extract", 0, len(narratives)))
    reps_of = [extraction_posts(conn, nar, corpus) for nar in narratives]

    def extract(k: int):
        reps = reps_of[k]
        if not reps or not use_llm:
            return None
        posts = "\n".join(f"[{i + 1}] {corpus.texts[r][:600]}" for i, r in enumerate(reps))
        title = (narratives[k].get("title") or "").strip()
        head = f"NARRATIVE: {title}\n\n" if title and not title.startswith("“") else ""     # “quoted” = automatic
        return llm.structured("claim_extraction", EXTRACT_SYSTEM, f"{head}Posts:\n{posts}", ClaimList, max_tokens=900)
    extracted = pmap(extract, range(len(narratives)), on_done=lambda d: progress(
        0.4 * d / max(1, len(narratives)), f"Extracted claims from narrative {d}/{len(narratives)}",
        unit=("extract", d, len(narratives))))
    for n, nar in enumerate(narratives):
        reps = reps_of[n]
        if not reps:
            continue
        got = extracted[n]
        if use_llm and got is None:
            meta["llm_extraction_failures"] += 1
        if got is not None:
            for c in got.claims[:3]:
                src = reps[c.source_post - 1] if 1 <= c.source_post <= len(reps) else reps[0]
                c.claim = tidy_claim(c.claim, [corpus.texts[r] for r in reps])
                bad = ungrounded_numbers(c.claim, [corpus.texts[r] for r in reps])
                # a claim about a person/organisation named in the investigation topic is always checkable
                names_topic = any(e.lower() in c.claim.lower() for e in (inv.get("topic") or {}).get("entities", [])
                                  if len(e) > 3)
                if bad:          # the model added a number/date that no source post contains: discard
                    meta["ungrounded_claims_dropped"] += 1
                    continue
                raw.append({"text": c.claim.strip(), "narrative_id": nar["id"], "source_item": src,
                            "check_worthy": (c.check_worthy or names_topic) and not is_vague(c.claim),
                            "llm_check_worthy": c.check_worthy, "not_checkable": checkability_reason(c.claim),
                            "llm_framing": list(c.framing),
                            "query": c.search_query.strip(), "method": f"llm:{llm.model_name}"})
        else:
            for c in deterministic_claims([corpus.texts[r] for r in reps])[:4]:
                src = next((r for r in reps if textutil.normalize(c["text"][:40]) in textutil.normalize(corpus.texts[r])), reps[0])
                raw.append({"text": c["text"], "narrative_id": nar["id"], "source_item": src, "check_worthy": True,
                            "llm_framing": [], "query": "", "method": "deterministic"})

    if not raw:
        return meta
    # --- de-duplicate claims and map them to the items that carry them ---
    claim_texts = [c["text"] for c in raw]
    emb = llm.embed(claim_texts) if (use_llm and corpus.vector_method.startswith("embeddings")) else None
    if emb is not None:
        CC = emb @ emb.T
        CI = emb @ np.asarray(corpus.X).T
        dup_thr, item_thr = 0.88, 0.72
    else:
        M = tfidf_matrix(claim_texts + corpus.uniq_texts)
        CC = sim_matrix(M[: len(raw)])
        CI = sim_matrix(M[: len(raw)], M[len(raw):])
        dup_thr, item_thr = 0.6, 0.33
    keep: list[int] = []
    for i in range(len(raw)):
        dup = next((j for j in keep if CC[i, j] >= dup_thr), None)
        if dup is None:
            keep.append(i)
    # Reach of each claim: platform-reported engagement of the posts that carry it (its source post included).
    for i in keep:
        carriers = {iid for u in np.where(CI[i] >= item_thr)[0] for iid in corpus.members_of_uniq[u]
                    if iid not in corpus.dropped} | {raw[i]["source_item"]}
        raw[i]["reach"] = sum(corpus.engagement(corpus.by_id[x]) for x in carriers if corpus.by_id.get(x))
        raw[i]["carriers"] = len(carriers)
    # Cap the number of assessed claims, spread round-robin over the narratives (largest first) so that every
    # narrative gets its first claim assessed before any gets a third.
    rounds: dict[int, list[int]] = {n["id"]: [] for n in narratives}
    for i in keep:                    # the order the AI found them in (reach is kept as information only)
        rounds.setdefault(raw[i]["narrative_id"], []).append(i)
    rounds = {k: v for k, v in rounds.items() if v}
    order = [idxs[r] for r in range(max((len(v) for v in rounds.values()), default=0))
             for idxs in rounds.values() if r < len(idxs)]
    cap, cap_why = claim_cap(len(narratives), llm if judge else None, conn, inv)
    meta["selection"].update(claim_cap=cap, claim_cap_reason=cap_why, claims_found=len(order))
    keep = sorted(order[:cap])
    # --- checkability: a second, stricter judgement by the AI model separates verifiable
    # facts from opinions/judgements. The extraction model's own flag is unreliable, and naming a topic entity
    # does not make an opinion about that person checkable ("Jensen has a heavy accent").
    progress(0.4, f"Separating facts from opinions ({len(keep)} claims)", unit=("checkability", 0, 1))
    kinds = classify_checkability([raw[i]["text"] for i in keep], llm if judge else None)
    meta["checkability_judged"] = len(kinds)
    for k, i in enumerate(keep):
        c = raw[i]
        rule = c.get("not_checkable") or checkability_reason(c["text"])
        if rule:
            c["check_worthy"], c["not_checkable"] = False, rule
        elif k in kinds:
            kind, why = kinds[k]
            if kind == "verifiable_fact" or (kind in ("opinion_or_judgement", "vague_or_figurative")
                                             and ACCUSATION.search(c["text"]) and NAMED.search(c["text"])):
                c["check_worthy"] = True
            else:
                c["check_worthy"] = False
                c["not_checkable"] = CHECK_KIND_REASON[kind] + (f" (AI classifier: {why.rstrip('.')})" if why else "")
    # --- evidence ---
    fc = FactCheckProvider(inv["mode"], conn)
    # topic-level pool: one short query per topic entity/keyword, shared by all claims
    fc_pool: list[dict] = []
    if fc.enabled and inv["mode"] == "live":
        topic = inv.get("topic") or {}
        for q in list(dict.fromkeys(topic.get("entities", []) + topic.get("keywords", [])))[:4]:
            fc_pool += fc.search(q)
    news = None
    if inv["mode"] == "live" and settings.news_corroboration in ("rss", "gdelt"):
        from ..collectors import inv_window
        from .news import GdeltNews, RssNews
        s0, e0 = inv_window(inv)
        # rss (default): Google News + Bing News, one search per claim, fast and not rate-limited for this volume.
        # gdelt: one search per narrative, 6 s spacing (GDELT blocks this machine after heavy use).
        news = RssNews(conn, s0, e0) if settings.news_corroboration == "rss" else GdeltNews(conn, s0, e0)
    per_claim_news = news is not None and news.name.startswith("Google")
    ref_items = [it for it in corpus.items if it["account_id"] in corpus.reference_accounts and it["id"] in corpus.texts]
    sources_searched = ([fc.name] if fc.enabled else []) + ([news.name] if news else []) + \
        ([f"{len(ref_items)} posts from designated reference sources"] if ref_items else [])
    # (a) trusted outlets inside the collected data (posts/videos only, never their comments)
    outlet_items = []
    for it in corpus.items:
        acc = corpus.accounts.get(it["account_id"]) or {}
        name = account_outlet(acc)
        if name and it["item_type"] in ("yt_video", "tg_message") and it["id"] in corpus.texts:
            outlet_items.append({"title": (it.get("title") or corpus.texts[it["id"]])[:300], "url": it.get("url"),
                                 "domain": name, "date": it["published_at"], "origin": "collected",
                                 "item_id": it["id"], "is_synthetic": bool(it.get("is_synthetic"))})
    if outlet_items:
        sources_searched.append(f"{len({a['domain'] for a in outlet_items})} trusted news outlets in the collected data")
    # (b) GDELT: ONE search per narrative (largest first), shared by that narrative's claims
    gdelt_pool: dict[int, list[dict]] = {}
    if news is not None and not per_claim_news:
        by_narr: dict[int, list[int]] = {}
        for i in keep:
            if raw[i]["check_worthy"]:
                by_narr.setdefault(raw[i]["narrative_id"], []).append(i)
        for k, (nid, idxs) in enumerate(list(by_narr.items())[:12]):
            q = search_query_for(raw[idxs[0]]["text"], raw[idxs[0]].get("query", ""))
            gdelt_pool[nid] = news.search(q, maxrecords=20)
            progress(0.4 + 0.2 * (k + 1) / min(12, len(by_narr)), f"Gathering evidence (1/2): news search for narrative {k + 1}",
                     unit=("news", k + 1, min(12, len(by_narr))))

    # Shared evidence pool: every headline found by ANY claim's search is a candidate for every claim. Claims of one
    # investigation share a story; a claim's own keywords often miss the decisive report ("US finds no evidence
    # X spied" was found for a neighbouring claim, not for "X is a spy").
    shared_pool: dict[str, dict] = {}

    def news_search(q: str, claim_text: str) -> list[dict]:
        since = claim_since(claim_text, news.start) if isinstance(news, RssNews) else None
        return news.search(q, maxrecords=20, since=since) if since else news.search(q, maxrecords=20)

    def remember(found: list[dict], q: str, via: str = "claim") -> None:
        for a in found:
            k = " ".join((a.get("title") or "").lower().split())
            if k and k not in shared_pool:
                shared_pool[k] = {**a, "found_by_query": q, "found_via": via}
    if news is not None:
        if per_claim_news:
            todo = [i for i in keep if raw[i]["check_worthy"]]
            claim_q = [(search_query_for(raw[i]["text"], raw[i].get("query", "")), raw[i]["text"]) for i in todo]
            # refutation-seeking searches: one per distinct claim core (claims about one subject share it)
            cq = list(dict.fromkeys(q for q0, _ in claim_q for q in [challenge_query(q0)] if q))
            # narrative titles as extra searches: they name the story in other words than its claims and find
            # reports the claim keywords miss. Results only join the shared pool (judging stays per claim, so no extra
            # judge calls). One search per fact-checked narrative that has a check-worthy claim; cached 24 h.
            claim_qs = {q.lower() for q, _ in claim_q}
            checked_nids = {raw[i]["narrative_id"] for i in todo}
            nq = list(dict.fromkeys(q for nar in narratives if nar["id"] in checked_nids
                                    for q in [narrative_query(nar.get("title") or "")] if q and q.lower() not in claim_qs))
            # every search is known now: the progress counts all of them (the time estimate used to see only the
            # claim searches and believed the step was over while denial and narrative searches still ran)
            jobs = [(q, t, "claim") for q, t in claim_q] + [(q, None, "challenge") for q in cq] + \
                [(q, None, "narrative_title") for q in nq]
            what = {"claim": "news search for claims", "challenge": "searching for denials and debunks",
                    "narrative_title": "news search for narratives"}

            def search_job(job):
                q, text, _ = job
                return news_search(q, text) if text is not None else news.search(q, maxrecords=20)

            def searched(d: int) -> None:
                progress(0.4 + 0.2 * d / len(jobs), f"Gathering evidence (1/2): {what[jobs[d - 1][2]]} - search {d}/{len(jobs)}",
                         unit=("news", d, len(jobs)))
            # Google and Bing are paced separately (one request at a time each): 3 searches in flight keep both busy
            found_all = pmap(search_job, jobs, n_workers=3, on_done=searched) if jobs else []
            counts = {"challenge": [0, 0], "narrative_title": [0, 0]}
            for (q, _, via), found in zip(jobs, found_all):
                before = len(shared_pool)
                remember(found, q, via)
                if via in counts:
                    counts[via][0] += 1
                    counts[via][1] += len(shared_pool) - before
            meta["challenge_searches"] = {"queries": counts["challenge"][0], "new_headlines": counts["challenge"][1]}
            meta["narrative_searches"] = {"queries": counts["narrative_title"][0],
                                          "new_headlines": counts["narrative_title"][1]}
        else:
            for nid, found in gdelt_pool.items():
                remember(found, "")
    meta["shared_pool_headlines"] = len(shared_pool)
    from .news import ArticleText
    reader = ArticleText(conn) if (news is not None and settings.read_articles) else None
    if reader is not None and isinstance(news, RssNews):
        reader.resolve = news.publisher_url          # Google News headline -> publisher link via Bing News

    def headlines_for(claim_text: str, nid: int, query: str) -> list[dict]:
        found = news_search(query, claim_text) if per_claim_news else gdelt_pool.get(nid, [])   # cached
        own = {" ".join((a.get("title") or "").lower().split()) for a in found}
        cands = outlet_items + found + [a for k, a in shared_pool.items() if k not in own]
        return pick_headlines(claim_text, cands)
    ref_texts = [corpus.texts[it["id"]] for it in ref_items]
    progress(0.6, f"Checking {len(keep)} claims against evidence", unit=("evidence", 0, len(keep)))

    def assess(n: int, i: int) -> tuple:
        c = raw[i]
        claim = c["text"]
        item_ids = sorted({iid for u in np.where(CI[i] >= item_thr)[0] for iid in corpus.members_of_uniq[u]
                           if corpus.by_id[iid]["account_id"] not in corpus.reference_accounts
                           and iid not in corpus.dropped}
                          | {c["source_item"]})
        query = search_query_for(claim, c.get("query", ""))

        def news_part() -> list[dict]:
            evidence: list[dict] = []
            if c["check_worthy"]:
                heads = headlines_for(claim, c["narrative_id"], query)
                if heads:
                    evidence += news_evidence(claim, heads, llm if judge else None, reader)
                # how each document was found, so the UI can explain why it is attached to this claim
                for e in evidence:
                    if e.get("origin") == "collected":
                        e["search"] = {"how": "collected_outlet"}
                    elif news is not None and e.get("found_by_query") and e["found_by_query"] != query:
                        e["search"] = {"how": "shared_pool", "query": e["found_by_query"], "claim_query": query,
                                       "engine": news.name, "from": f"{news.start:%Y-%m-%d}", "to": f"{news.end:%Y-%m-%d}",
                                       "candidates": len(heads), "pool": len(shared_pool),
                                       "via": e.get("found_via") or "claim"}
                    elif news is not None:
                        e["search"] = {"how": "per_claim" if per_claim_news else "per_narrative", "query": query,
                                       "engine": news.name, "from": f"{news.start:%Y-%m-%d}", "to": f"{news.end:%Y-%m-%d}",
                                       "candidates": len(heads)}
            return evidence

        def factcheck_part() -> list[dict]:
            evidence: list[dict] = []
            fc_records = (fc.search(query) + fc_pool) if c["check_worthy"] else []   # vague statements: no search
            for rec, cr, score in _match_factchecks(claim, fc_records, llm if judge else None):
                evidence.append({"kind": "fact_check", "source_name": (cr.get("publisher") or {}).get("name") or
                                 (cr.get("publisher") or {}).get("site") or "Unknown publisher (not provided by API)",
                                 "url": cr.get("url"), "title": cr.get("title"), "reviewed_claim": rec.get("text"),
                                 "claimant": rec.get("claimant"), "rating": cr.get("textualRating"),
                                 "date": cr.get("reviewDate"),
                                 "stance": "mentions" if factcheck_context_only(claim, rec.get("text", ""))
                                 else rating_stance(cr.get("textualRating", "")),
                                 "stance_method": factcheck_context_only(claim, rec.get("text", ""))
                                 or "published fact-check rating", "match_score": round(score, 3),
                                 "is_synthetic": inv["mode"] == "demo",
                                 "search": {"how": "fact_check", "query": query}})
            return evidence

        def reference_part() -> list[dict]:
            evidence: list[dict] = []
            # reference sources: top candidates by lexical similarity, then stance
            if ref_texts:
                M = tfidf_matrix([claim] + ref_texts)
                S = sim_matrix(M[:1], M[1:])[0]
                for j in np.argsort(-S)[:3]:
                    if S[j] < 0.12:
                        break
                    it = ref_items[j]
                    ev_text = ref_texts[j]
                    stance, quote, method = "unrelated", "", "heuristic (lexical overlap + negation cues)"
                    st = llm.structured("stance", STANCE_SYSTEM, f"CLAIM: {claim}\n\nEVIDENCE: {ev_text}", Stance,
                                        max_tokens=300) if judge else None
                    if st is not None:
                        if st.stance == "unrelated" or quote_verified(st.evidence_quote, ev_text):
                            stance, quote, method = st.stance, st.evidence_quote, f"llm:{llm.last_model} (quote verified)"
                            bump("stance_llm")
                        else:
                            bump("quotes_rejected")
                            stance, quote = heuristic_stance(claim, ev_text)
                            method = "heuristic (LLM quote failed verification)"
                            bump("stance_heuristic")
                    else:
                        stance, quote = heuristic_stance(claim, ev_text)
                        bump("stance_heuristic")
                    if stance != "unrelated":
                        acc = corpus.accounts.get(it["account_id"], {})
                        evidence.append({"kind": "reference_source", "source_name": acc.get("display_name"),
                                         "url": it.get("url"), "item_id": it["id"], "date": it["published_at"],
                                         "quote": quote, "stance": stance, "stance_method": method,
                                         "match_score": round(float(S[j]), 3), "is_synthetic": bool(it.get("is_synthetic"))})
            return evidence

        def conflict_part() -> list[dict]:
            # conflicting statements elsewhere in the corpus (context only)
            # candidates by similarity + negation cues, then the judge confirms each one is about the SAME subject and
            # event (a word-overlap heuristic alone listed unrelated posts as "conflicting"); no judge -> none shown
            cands = []
            for u in np.argsort(-CI[i])[:40]:
                if CI[i, u] < item_thr * 0.6:
                    break
                for iid in corpus.members_of_uniq[u][:1]:
                    it = corpus.by_id[iid]
                    if iid in item_ids or it["account_id"] in corpus.reference_accounts or iid in corpus.dropped:
                        continue
                    st, sent = heuristic_stance(claim, corpus.texts[iid])
                    if st == "contradicts":
                        cands.append((iid, it, sent))
                if len(cands) >= 6:
                    break
            conflicts = []
            if cands and judge:
                listing = "\n".join(f"[{k + 1}] {corpus.texts[iid][:400]}" for k, (iid, _, _) in enumerate(cands))
                v = llm.structured("post_conflict", CONFLICT_SYSTEM, f"CLAIM: {claim}\n\nPOSTS:\n{listing}", MatchList,
                                   max_tokens=120)
                picked = sorted({m - 1 for m in v.matches if 1 <= m <= len(cands)}) if v is not None else []
                for k in picked[:3]:
                    iid, it, sent = cands[k]
                    conflicts.append({"kind": "corpus_contradiction", "item_id": iid, "url": it.get("url"),
                                      "quote": sent, "date": it["published_at"], "stance": "conflicting",
                                      "stance_method": f"llm:{llm.last_model} (context only; not used for the verdict)",
                                      "source_name": corpus.accounts.get(it["account_id"], {}).get("display_name")})
            return conflicts

        # the four parts ask independent questions: run them at the same time (the AI answer, not our code, is the
        # slow part); evidence keeps the fixed order news, fact-checks, reference sources, conflicting posts
        parts = pmap(lambda f: f(), [news_part, factcheck_part, reference_part, conflict_part], n_workers=4)
        evidence: list[dict] = [e for part in parts for e in part]
        # framing: lexicon on the source posts + LLM flags
        src_text = " ".join(corpus.texts.get(x, "") for x in item_ids[:5])
        flags = framing_flags(src_text)
        known = {f["flag"] for f in flags}
        flags += [{"flag": f, "triggers": [], "method": "llm"} for f in c["llm_framing"] if f not in known]
        demote_misattribution(claim, evidence)
        post_dates = sorted(corpus.by_id[x]["published_at"] for x in item_ids if corpus.by_id.get(x))
        if c["check_worthy"] and judge:
            bump("allegation_confirmed", confirm_allegations(claim, evidence, llm))
        verdict, confidence, explanation = decide(evidence, c["check_worthy"], sources_searched, post_dates=post_dates, claim_text=c["text"],
                                                  not_checkable=c.get("not_checkable", ""))
        verdict, confidence, explanation = unconfirmed_details(claim, evidence, verdict, confidence, explanation)
        label = "High" if confidence >= 0.75 else "Medium" if confidence >= 0.55 else "Low"
        return (inv["id"], c["narrative_id"], claim, dumps(item_ids), c["method"], 1 if c["check_worthy"] else 0, verdict,
                confidence, label, explanation, dumps(flags), dumps(evidence),
                "rules over retrieved evidence; stance by " + ("LLM with verified quotes" if judge else "lexical heuristic"))

    def assessed(d: int) -> None:
        progress(0.6 + 0.4 * d / len(keep), f"Gathering evidence (2/2): fact-checks + news for claim {d}/{len(keep)}",
                 unit=("evidence", d, len(keep)))
    results = pmap(lambda ni: assess(*ni), list(enumerate(keep)), on_done=assessed)
    for row_ in results:              # stored in the planned order, whatever order the answers arrived in
        conn.execute(
            """INSERT INTO claims(investigation_id, narrative_id, text, item_ids, extraction_method, check_worthy, verdict,
                   confidence, confidence_label, explanation, framing_flags, evidence, assessment_method)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", row_)
        meta["claims"] += 1
    # does each narrative push its decisive claims or push back on them? (narrative verdict, assessment.py)
    progress(0.99, "Checking whether each narrative asserts or questions its claims")
    stances = judge_narrative_stances(conn, inv["id"], llm if judge else None)
    meta["narrative_stance"] = {s: sum(1 for v in stances.values() if v == s) for s in NARRATIVE_STANCES}
    meta["news_source"] = news.name if news else "off"
    if reader is not None:
        meta["articles"] = {"fetched": reader.fetched, "cached": reader.cache_hits,
                            "hosts_skipped": sorted(h for h, n in reader.failures.items() if n >= 2)[:20]}
    meta["news_api_calls"] = news.calls if news else 0
    meta["trusted_outlet_posts"] = len(outlet_items)
    if llm is not None:
        meta["judge"] = {"model": llm.model_name, "calls": llm.successes, "cached": llm.cache_hits,
                         "failed": llm.failures}
    meta["news_errors"] = news.errors[-5:] if news else []
    meta["news_disabled_rate_limited"] = bool(news and news.disabled)
    meta["factcheck_source"] = fc.name if fc.enabled else "not configured"
    meta["factcheck_api_calls"] = fc.calls
    meta["factcheck_errors"] = fc.errors[:5]
    meta["reference_sources"] = len({it["account_id"] for it in ref_items})
    conn.commit()
    return meta
