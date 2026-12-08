from socmint.analysis.claims import (
    decide, deterministic_claims, framing_flags, heuristic_stance, quote_verified, rating_stance,
)

SRC = ["Google Fact Check Tools API", "3 posts from designated reference sources"]


def fc(stance):
    return {"kind": "fact_check", "stance": stance, "stance_method": "published fact-check rating"}


def ref(stance, method="llm:nvidia/test-model (quote verified)", item_id=1):
    return {"kind": "reference_source", "stance": stance, "stance_method": method, "item_id": item_id}


def test_no_evidence_is_insufficient_never_false():
    v, c, x = decide([], True, SRC)
    assert v == "Insufficient Information" and "not a finding that the claim is false" in x


def test_llm_opinion_alone_cannot_decide_without_document():
    # corpus contradictions are context only
    v, _, _ = decide([{"kind": "corpus_contradiction", "stance": "conflicting", "stance_method": "heuristic"}], True, SRC)
    assert v == "Insufficient Information"


def test_contradicted_and_supported():
    assert decide([fc("contradicts")], True, SRC)[0] == "Contradicted"
    assert decide([ref("supports")], True, SRC)[0] == "Supported"


def test_partial_is_potentially_misleading():
    assert decide([fc("partially_supports"), ref("contradicts", "heuristic")], True, SRC)[0] == "Potentially Misleading"


def test_stronger_tier_outweighs_heuristic():
    ev = [fc("contradicts"), ref("supports", "heuristic (lexical overlap + negation cues)")]
    v, _, x = decide(ev, True, SRC)
    assert v == "Contradicted" and "outweighed" in x
    assert ev[1]["decisive"] is False and ev[1]["agrees_with_verdict"] is False


def test_conflict_within_deciding_tier_needs_review():
    v, _, _ = decide([ref("supports", item_id=1), ref("contradicts", item_id=2)], True, SRC)
    assert v == "Insufficient Information"


def test_agreeing_weaker_evidence_raises_confidence():
    c1 = decide([fc("contradicts")], True, SRC)[1]
    c2 = decide([fc("contradicts"), ref("contradicts", "heuristic")], True, SRC)[1]
    assert c2 > c1


def test_not_checkworthy():
    assert decide([fc("contradicts")], False, SRC)[0] == "Insufficient Information"


def test_heuristic_only_lowers_confidence():
    llm_c = decide([ref("contradicts")], True, SRC)[1]
    heu_c = decide([ref("contradicts", "heuristic (lexical overlap + negation cues)")], True, SRC)[1]
    assert heu_c < llm_c


def test_rating_mapping():
    assert rating_stance("False") == "contradicts"
    assert rating_stance("Misleading") == "partially_supports"
    assert rating_stance("Mostly true") == "supports"
    assert rating_stance("مضلل") == "partially_supports"
    assert rating_stance("Satire") == "unrelated"


def test_heuristic_stance_uses_best_sentence():
    ev = ("Clarification: The Saltmere plant is closed for planned 48-hour maintenance. "
          "Claims of chemical contamination are false.")
    assert heuristic_stance("The Saltmere plant is closed for planned 48-hour maintenance.", ev)[0] == "supports"
    assert heuristic_stance("Toxic chemical contamination closed the Saltmere plant.", ev)[0] == "contradicts"
    # numbers in the claim must appear in the evidence before it can 'support'
    assert heuristic_stance("Over 300 people drank Saltmere tap water.",
                            "Saltmere tap water meets all drinking water standards.")[0] != "supports"


def test_quote_verification():
    ev = "No hospital admissions linked to tap water have been recorded in Saltmere."
    assert quote_verified("No hospital admissions linked to tap water", ev)
    assert not quote_verified("300 people were admitted to hospital", ev)


def test_deterministic_extraction_skips_questions_and_calls_to_action():
    out = [c["text"] for c in deterministic_claims([
        "Is the water poisoned? Share this now! The plant was closed because of contamination. I think it's bad."])]
    assert out == ["The plant was closed because of contamination."]


def test_framing_flags():
    flags = {f["flag"] for f in framing_flags("URGENT: share before they delete this! Insiders say they are hiding it")}
    assert {"urgency_or_alarm", "unverified_attribution", "conspiracy_or_cover_up"} <= flags


def test_photo_factcheck_does_not_decide_the_event():
    from socmint.analysis.claims import media_only_review
    reviewed = "This photo shows Alice Huang, the Chinese spy who had an affair with Nvidia's CEO Jensen Huang."
    assert media_only_review("Alice Huang is a spy", reviewed)
    assert not media_only_review("This photo shows Alice Huang with Jensen Huang", reviewed)
    assert not media_only_review("Alice Huang is a spy", "Alice Huang was arrested for espionage")


def _news(stance, outlet):
    return {"kind": "news_report", "stance": stance, "outlet": outlet, "source_name": outlet,
            "stance_method": "llm:nvidia/test-model (headline quote verified)", "title": "t"}


def test_officials_found_no_evidence_makes_claim_stated_as_fact_misleading():
    v, _, x = decide([_news("undermines", "cnbc"), _news("undermines", "scmp")], True, SRC)
    assert v == "Potentially Misleading" and "no evidence" in x
    v, _, x = decide([_news("undermines", "cnbc")], True, SRC)            # one outlet: not enough
    assert v == "Insufficient Information" and "Only one news outlet" in x


def test_accusation_about_named_person_is_checkable():
    from socmint.analysis.claims import ACCUSATION, NAMED
    ok = lambda t: bool(ACCUSATION.search(t) and NAMED.search(t))
    assert ok("Alice Huang is a double agent") and ok("The DOJ is investigating the firm")
    assert not ok("A person claims to know a spy") and not ok("Jensen has a heavy accent")


class _FakeJudge:
    last_model = "nvidia/test-model"

    def __init__(self, stance):
        self.stance = stance

    def structured(self, task, system, user, schema, max_tokens=0):
        from socmint.analysis.news import HeadlineStance, HeadlineStances
        return HeadlineStances(items=[HeadlineStance(n=1, stance=self.stance, quote=user.split("[1] ")[1][:20])])


def _art(title):
    return {"title": title, "url": "https://x.example/1", "domain": "cnbc.com", "date": "2026-11-20"}


def test_no_evidence_headline_agrees_with_no_evidence_claim():
    from socmint.analysis.claims import news_evidence
    t = "US finds no evidence China told Alice Huang to spy"
    assert news_evidence("There is no verified evidence that Alice Huang is a spy", [_art(t)],
                         _FakeJudge("no_evidence_found"))[0]["stance"] == "supports"
    assert news_evidence("Alice Huang is a Chinese spy", [_art(t)],
                         _FakeJudge("no_evidence_found"))[0]["stance"] == "undermines"


def test_reported_accusation_confirms_claim_about_the_accusation():
    from socmint.analysis.claims import news_evidence
    t = "Who is Alice Huang, the alleged Chinese spy at the center of the Nvidia scandal?"
    assert news_evidence("Alice Huang is accused of being a Chinese spy", [_art(t)],
                         _FakeJudge("allegation_or_denial"))[0]["stance"] == "supports"
    assert news_evidence("Alice Huang is a Chinese spy", [_art(t)],
                         _FakeJudge("allegation_or_denial"))[0]["stance"] == "mentions"      # not proof she is one
    assert news_evidence("Alice Huang is accused of being a Chinese spy", [_art("Alice Huang denies spying")],
                         _FakeJudge("allegation_or_denial"))[0]["stance"] == "mentions"


def test_claim_about_earlier_year_searches_from_that_year():
    from datetime import datetime, timezone
    from socmint.analysis.claims import claim_since
    w = datetime(2026, 10, 8, tzinfo=timezone.utc)
    assert claim_since("The team won all 8 gold medals at the 2025 World Cup", w).year == 2025
    assert claim_since("Huang resigned on November 12, 2026", w) is None
    assert claim_since("Founded in 1993, the company grew", w).year == 2021        # at most 5 years back


def test_supported_needs_the_claims_specific_details():
    from socmint.analysis.claims import unconfirmed_details
    ev = [{"kind": "news_report", "stance": "supports", "source_name": "CNBC", "date": "2026-11-13T00:00:00Z",
           "title": "Jensen Huang resigns from Nvidia: Board names Colette Kress interim CEO"}]
    assert unconfirmed_details("Colette Kress is interim CEO since 2013", ev, "Supported", 0.6, "")[0] == "Insufficient Information"
    ev2 = [{**ev[0], "title": "Huang resigned on November 12"}]
    assert unconfirmed_details("Jensen Huang resigned on November 12, 2026", ev2, "Supported", 0.6, "")[0] == "Supported"


def test_article_excerpt_is_judged_and_guarded_by_its_own_sentence():
    from socmint.analysis.claims import guard_text, news_evidence
    from socmint.analysis.news import _Paragraphs, article_excerpt
    html = ("<html><nav><p>Menu item that is long enough to be a paragraph of navigation text here</p></nav>"
            "<p>Nvidia's board voted on Sunday to reinstate Jensen Huang as chief executive, the company said.</p>"
            "<p>Shares of the chipmaker rose sharply in early trading on Monday after the announcement.</p></html>")
    paras = _Paragraphs().run(html)
    assert len(paras) == 2                                      # navigation text skipped
    ex = article_excerpt(paras, "The board reinstated Jensen Huang as CEO")
    assert "reinstate Jensen Huang" in ex
    full = "Huang news — summary [Article: Officials alleged he spied. The board reinstated Huang.]"
    assert guard_text("Huang news — summary", full, "The board reinstated Huang") == "The board reinstated Huang."

    class Reader:
        def paragraphs(self, url):
            return paras
    ev = news_evidence("The board reinstated Jensen Huang as CEO", [_art("Huang news")],
                       _FakeJudge("reports_as_fact"), Reader())
    assert ev[0]["article_excerpt"] and "reinstate" in ev[0]["article_excerpt"]


def test_google_headline_resolved_to_publisher_link_before_reading():
    from socmint.analysis.claims import news_evidence
    seen = []

    class Reader:
        def resolve(self, title):
            return "https://publisher.example/story"

        def paragraphs(self, url):
            seen.append(url)
            return ["Nvidia's board voted on Sunday to reinstate Jensen Huang as chief executive, the company said."]
    art = {**_art("Nvidia reinstates Huang"), "url": "https://news.google.com/rss/articles/CBMi123"}
    ev = news_evidence("The board reinstated Jensen Huang as CEO", [art], _FakeJudge("reports_as_fact"), Reader())
    assert seen == ["https://publisher.example/story"] and ev[0]["article_url"] == "https://publisher.example/story"
    assert ev[0]["url"].startswith("https://news.google.com")        # the original link is kept


def test_counter_evidence_is_not_crowded_out():
    from socmint.analysis.claims import MAX_HEADLINES, pick_headlines
    same = [{"title": f"Alice Huang, alleged Chinese spy, linked to Nvidia CEO Jensen Huang (report {k})"} for k in range(30)]
    counter = {"title": "US finds no evidence China told Alice Huang to spy on Nvidia CEO"}
    got = pick_headlines("Alice Huang is a Chinese spy linked to Nvidia CEO Jensen Huang", same + [counter])
    assert len(got) == MAX_HEADLINES and counter in got


def test_numbers_need_token_and_scale_match():
    from socmint.analysis.claims import ungrounded_numbers
    assert ungrounded_numbers("The market lost over 7 trillion dollars",
                              ["stocks lose $1.7 trillion", "Nvidia falls 7%"]) == ["7 trillion"]
    assert ungrounded_numbers("Nvidia lost $2.5 trillion and fell 8%",
                              ["losses near $2.5 trillion", "stock falls 8 percent"]) == []
    assert ungrounded_numbers("Revenue of $115.8 billion", ["revenue reached $115.8bn"]) == []


def test_core_event_support_must_name_the_claims_names():
    from socmint.analysis.claims import ungrounded_names, unconfirmed_details
    assert ungrounded_names("Nvidia CEO Jensen Huang could not sell chips because Xi Jinping blocked it",
                            ["Jensen Huang says Nvidia chips were diverted"]) == ["Xi Jinping"]
    ev = [{"kind": "news_report", "stance": "supports", "title": t, "source_name": o, "date": "2026-11-20",
           "stance_method": "llm:nvidia/test-model (headline quote verified); core event only - some details not stated"}
          for t, o in (("Nvidia chips diverted to China", "A"), ("Questions over Nvidia China chip sales", "B"))]
    v, c, x = unconfirmed_details("Nvidia could not sell chips to China because Xi Jinping blocked it", ev,
                                  "Supported", 0.5, "")
    assert v == "Insufficient Information" and "Xi Jinping" in x


def test_subjectless_claim_is_not_checkable():
    from socmint.analysis.claims import checkability_reason
    assert "no identifiable" in checkability_reason("A person is confirmed to be a spy")
    assert checkability_reason("A spokesperson for Nvidia Corp said the board met") == ""


def test_one_misdated_page_does_not_make_a_conflict():
    from socmint.analysis.claims import _temporal_verdict
    sup = [{"date": "2026-11-23", "source_name": f"S{i}"} for i in range(8)] + [{"date": "2026-11-12", "source_name": "seo"}]
    con = [{"date": "2026-11-16", "source_name": "WSJ"}, {"date": "2026-11-17", "source_name": "NPR"}]
    got = _temporal_verdict(sup, con, ["2026-11-24T10:00:00Z"] * 3 + ["2026-11-15T10:00:00Z"])
    assert got and got[0] == "Supported"


def test_narrative_query_drops_framing():
    from socmint.analysis.claims import narrative_query
    assert narrative_query("Reports that Nvidia's board reinstated Jensen Huang as CEO").startswith("Nvidia Jensen Huang")
    q = narrative_query("Posts mock claims that Jensen Huang is a Chinese spy")
    assert "Posts" not in q and "mock" not in q and "Jensen" in q
    assert narrative_query("Posts") == ""


def test_challenge_query_seeks_refutations():
    from socmint.analysis.claims import challenge_query
    q = challenge_query("Alice Huang Chinese Jensen spy")
    assert q.startswith("Alice Huang Chinese (") and '"no evidence"' in q and "debunked" in q
    assert challenge_query("Huang") == ""


def test_label_head_ignores_describing_clause_and_no_evidence_undermines():
    from socmint.analysis.claims import (_label_parts, label_applied_elsewhere as elsewhere,
                                         no_evidence_for_label as no_ev)
    c = "Alice Huang is a Chinese spy linked to Nvidia CEO Jensen Huang"
    assert _label_parts(c) == (["alice", "huang"], ["chinese", "spy"])
    # the label is applied to Alice herself (alleged) -> not a misattribution
    assert not elsewhere(c, "Who Is Alice Huang? Alleged Chinese Spy Who Had Affair With Jensen Huang")
    assert not elsewhere(c, "Jensen Huang denies giving sensitive Nvidia information to Alice Huang")
    # "no evidence" about the subject and the label -> undermines, never misattribution
    h = "US finds no evidence China told Alice Huang to spy on Nvidia CEO, report says"
    assert no_ev(c, h) and not elsewhere(c, h)
    assert not no_ev("Alice Huang is accused of being a spy", h)          # reports an accusation: not undermined
    # a genuine misattribution is still caught
    assert elsewhere("Jensen Huang is a spy", "Jensen Huang had affair with suspected Chinese spy Alice Huang")


def test_not_concluded_counts_as_no_evidence():
    from socmint.analysis.claims import COUNTER, no_evidence_for_label
    h = "US Justice Department has not concluded Alice Huang was Chinese spy, Blanche says"
    assert no_evidence_for_label("Alice Huang is a Chinese spy", h) and COUNTER.search(h)


def test_document_without_claim_names_cannot_decide():
    from socmint.analysis.claims import names_absent
    assert names_absent("Huang is found guilty of a crime", "Huawei Found Guilty of US Criminal Charges in Landmark Case")
    assert not names_absent("Huang is found guilty of a crime", "DOJ's Blanche says no evidence Huang, Nvidia committed crime")
    assert not names_absent("the stock fell 8% on Thursday", "Shares fell 8% on Thursday")   # no names: no test


def test_hedge_guard_only_when_hedge_touches_the_claim():
    from socmint.analysis.claims import hedges_claim
    claim = "Nvidia CEO Jensen Huang has resigned from his position."
    assert not hedges_claim(claim, "Jensen Huang resigns as Nvidia CEO after affair with alleged spy")
    assert not hedges_claim(claim, "What we know as Nvidia CEO Jensen Huang resigns over affair allegations")
    assert hedges_claim("Alice Huang is a Chinese spy", "Jensen Huang's affair with suspected Chinese spy")
    assert hedges_claim("Alice Huang is a Chinese spy", "Alice Huang, suspected China spy, speaks out")
    assert hedges_claim("Jensen Huang had an affair", "Jensen Huang accused of affair")


def test_accusation_claim_means_the_main_assertion():
    from socmint.analysis.claims import ACCUSED_CLAIM
    assert ACCUSED_CLAIM.search("Alice Huang is accused of being a Chinese spy")
    assert ACCUSED_CLAIM.search("There are allegations that Huang leaked secrets")
    assert ACCUSED_CLAIM.search("Huang was publicly accused of spying")
    assert not ACCUSED_CLAIM.search("Jensen Huang admitted to an affair with a woman allegedly linked to Chinese intelligence")


def test_every_ai_task_goes_to_the_nvidia_model(monkeypatch):
    from pydantic import BaseModel
    from socmint import llm as L, nvidia
    from socmint.db import connect
    import uuid
    monkeypatch.setattr(nvidia, "configured", lambda: True)
    seen = []

    class FakeNv:
        def __init__(self, model):
            pass

        def generate(self, system, user, schema, max_tokens=800, **kw):
            seen.append(user)
            return schema.model_validate({"ok": True})
    monkeypatch.setattr(nvidia, "NvidiaJudge", FakeNv)

    class Out(BaseModel):
        ok: bool
    conn = connect()
    g = L.LLMGateway(investigation_id=None, conn=conn, model="nvidia/test-model")
    assert g.provider == "nvidia" and g.model_name == "nvidia/test-model"
    for task in ("claim_extraction", "news_stance", "narrative_label"):
        assert g.structured(task, "s", uuid.uuid4().hex, Out).ok is True
    assert len(seen) == 3 and g.last_model == "nvidia/test-model"


def test_llm_search_query_drops_looped_years_and_is_capped():
    from socmint.analysis.claims import search_query_for
    from socmint.nvidia import capped_schema
    from socmint.analysis.claims import ClaimList
    q = search_query_for("Nvidia's board voted to restore Jensen Huang as CEO",
                         "Nvidia board unanimous vote restore Jensen Huang CEO 2024 2025 2023 2022 2021")
    assert q == "Nvidia board unanimous vote restore Jensen Huang CEO"
    assert "2025" in search_query_for("Huang won an award in 2025", "Huang award 2025")
    props = capped_schema(ClaimList)["$defs"]["ExtractedClaim"]["properties"]
    assert props["search_query"]["maxLength"] == 100 and props["claim"]["maxLength"] == 600


def test_fact_check_of_a_statement_does_not_decide_the_event():
    from socmint.analysis.claims import factcheck_context_only, REPORTED_SPEECH
    reviewed = ("Singapore's Prime Minister Lawrence Wong said the administration of U.S. President Donald Trump "
                "blocked Singapore's investigation into a suspected Chinese spy who had an affair with Jensen Huang.")
    assert "said this" in factcheck_context_only("Jensen Huang had an affair with a Chinese spy.", reviewed)
    assert factcheck_context_only("Lawrence Wong said the Trump administration blocked the probe", reviewed) == ""
    assert factcheck_context_only("Alice Huang is a spy", "Alice Huang worked for Chinese intelligence") == ""
    assert REPORTED_SPEECH.search("The Washington Post reported that Nvidia's board will decide")


def test_scare_quotes_hedge_and_fact_vs_no_evidence_conflict():
    from socmint.analysis.claims import hedges_claim, decide
    assert hedges_claim("Jensen Huang had an affair with a spy", "Nvidia CEO's Affair With 'Spy' Helped China Buy Chips")
    assert not hedges_claim("Huang told an executive 'I hope you die'", "Huang told exec 'I hope you die and put us out of misery'")

    def n(outlet, stance):
        return {"kind": "news_report", "source_name": outlet, "outlet": outlet, "stance": stance, "title": "t"}
    ev = [n("a.com", "supports"), n("b.com", "supports"), n("c.com", "undermines"), n("d.com", "undermines")]
    v, c, x = decide(ev, True, ["news"])
    assert v == "Insufficient Information" and x.startswith("Evidence conflicts")


def test_no_evidence_stance_needs_no_evidence_words():
    from socmint.analysis.claims import news_evidence
    ev = news_evidence("Jensen Huang cheated on his wife", [_art("Who is Lori Huang, Jensen Huang's wife of 40 years")],
                       _FakeJudge("no_evidence_found"))
    assert ev and ev[0]["stance"] == "mentions"


def _disc(outlet, title, judge_alleg=True):
    m = "llm:test (headline quote verified)" + ("; judge: covers the claim only as an allegation or denial; "
                                                "same assertion confirmed (test)" if judge_alleg else "")
    return {"kind": "news_report", "source_name": outlet, "outlet": outlet.lower(), "title": title,
            "stance": "mentions", "stance_method": m, "date": "2026-11-20"}


def test_allegation_stated_as_fact_is_potentially_misleading():
    ev = [_disc("BBC", "Huang denies giving information to alleged spy"),
          _disc("Reuters", "Huang says he did not leak secrets to suspected spy")]
    v, c, x = decide(ev, True, SRC, claim_text="Jensen Huang leaked confidential information.")
    assert v == "Potentially Misleading" and x.startswith("Presents an unproven allegation as established fact")
    # the claim itself hedges or reports the accusation: nothing misleading about it
    v, _, _ = decide([dict(e) for e in ev], True, SRC, claim_text="Jensen Huang allegedly leaked confidential information.")
    assert v == "Insufficient Information"
    # headlines the judge did NOT class as covering this claim as an allegation do not count
    ev2 = [_disc("BBC", "Huang denies officials were invested in Nvidia", False),
           _disc("Reuters", "Huang denies knowing officials invested", False)]
    v, _, x = decide(ev2, True, SRC, claim_text="Taxpayer dollars are being invested in Nvidia.")
    assert v == "Insufficient Information" and "not enough information" in x


def test_no_unverified_verdict_is_produced():
    from socmint.analysis.claims import VERDICTS
    assert "Unverified" not in VERDICTS and len(VERDICTS) == 4


def test_allegation_needs_same_assertion_confirmation():
    from socmint.analysis.claims import confirm_allegations, JUDGE_ALLEGATION_NOTE

    class Judge:
        last_model = "fake"
        def __init__(self, picks): self.picks, self.calls = picks, 0
        def structured(self, task, system, user, schema, **kw):
            self.calls += 1
            assert task == "allegation_match"
            return schema(matches=self.picks)

    def ev():
        return [{"kind": "news_report", "source_name": o, "title": t, "stance": "mentions",
                 "stance_method": "llm:x (headline quote verified); " + JUDGE_ALLEGATION_NOTE}
                for o, t in (("BBC", "Huang denies leaking secrets"), ("CNN", "Huang says he never leaked secrets"))]
    claim = "Jensen Huang leaked confidential information."
    e1 = ev()
    assert confirm_allegations(claim, e1, Judge([1, 2])) == 2
    assert decide(e1, True, SRC, claim_text=claim)[0] == "Potentially Misleading"
    e2 = ev()                                         # judge: a different assertion -> not enough information
    assert confirm_allegations(claim, e2, Judge([])) == 0
    assert decide(e2, True, SRC, claim_text=claim)[0] == "Insufficient Information"
    e3 = ev()                                         # no judge available -> never misleading
    assert confirm_allegations(claim, e3, None) == 0
    assert decide(e3, True, SRC, claim_text=claim)[0] == "Insufficient Information"
    j = Judge([1, 2])                                 # hedged claim: no question asked at all
    assert confirm_allegations("Jensen Huang allegedly leaked information.", ev(), j) == 0 and j.calls == 0


def test_claimed_day_confirmed_by_publication_date():
    from socmint.analysis.claims import unconfirmed_details
    def sup(o, d):
        return {"kind": "news_report", "source_name": o, "title": "Huang questioned by senators over chips", "stance": "supports",
                "stance_method": "llm:x", "date": d}
    claim = "Jensen Huang faced questioning by US senators on December 3 about chips."
    assert unconfirmed_details(claim, [sup("Axios", "2026-12-03T23:00:00Z"), sup("DW", "2026-12-04T01:00:00Z")],
                               "Supported", 0.6, "")[0] == "Supported"
    # reports published a week later do not confirm the day
    assert unconfirmed_details(claim, [sup("Axios", "2026-12-10T10:00:00Z"), sup("DW", "2026-12-11T01:00:00Z")],
                               "Supported", 0.6, "")[0] == "Insufficient Information"
    # published the day BEFORE the claimed date: not confirmed
    assert unconfirmed_details("Huang testified on 3 Dec about chips.", [sup("A", "2026-12-02T10:00:00Z"), sup("B", "2026-12-02T12:00:00Z")],
                               "Supported", 0.6, "")[0] == "Insufficient Information"


def test_approximate_amounts_ground_each_other():
    from socmint.analysis.claims import approx_grounded, unconfirmed_details
    claim = "Nvidia added about $950 billion in market value in a single day."
    assert approx_grounded("950 billion", claim, ["Nvidia adds nearly $1tn to market value"])
    assert approx_grounded("950 billion", claim, ["Jensen Huang Reinstated: Nvidia Up 30%, $1T Added"])  # claim says "about"
    assert not approx_grounded("950 billion", claim, ["Nvidia adds $1.5tn"])                              # > 10 % apart
    # an exact figure is not confirmed by a different exact figure
    assert not approx_grounded("950 billion", "Nvidia added $950 billion.", ["Nvidia adds $1tn"])
    ev = [{"kind": "news_report", "source_name": o, "title": t, "stance": "supports", "stance_method": "llm:x", "date": "2026-11-23"}
          for o, t in (("FT", "Nvidia adds nearly $1tn to market value after it reinstates Jensen Huang"),
                       ("shattered.io", "Jensen Huang Reinstated: Nvidia Up 30%, $1T Added"))]
    assert unconfirmed_details(claim, ev, "Supported", 0.6, "")[0] == "Supported"


def test_different_figure_is_not_support():
    from socmint.analysis.claims import figure_mismatch
    claim = "Nvidia shares fell 8.4% in premarket trading on Thursday."
    assert figure_mismatch(claim, "Tech rout deepens globally; Softbank falls 15%, Nvidia down 4.5% premarket")
    assert figure_mismatch(claim, "At 09.33 ET, NVIDIA Corp shares fell 8.19% to $159.70")       # exact 8.4 != 8.19
    assert not figure_mismatch(claim, "Nvidia shares slide 8.4% before the bell")
    assert not figure_mismatch(claim, "Nvidia shares slide before the bell")                     # no figure: no rule
    assert not figure_mismatch("Nvidia fell about 8% premarket", "Nvidia drops 8.4% premarket")   # approximate
    assert not figure_mismatch("Nvidia added about $950 billion", "Nvidia Up 30%, $1T Added")    # different kinds ok
    assert figure_mismatch("Nvidia added $950 billion", "Nvidia adds $440 billion")


def test_related_reports_are_named_not_called_nothing_found():
    ev = [{"kind": "news_report", "source_name": "Reuters", "title": "Nvidia chips pile up in Hong Kong as China withholds import approval",
           "stance": "mentions", "stance_method": "llm:x", "date": "2026-11-05"}]
    v, _, x = decide(ev, True, SRC, claim_text="China has officially banned the import of Nvidia chips.")
    assert v == "Insufficient Information" and "Reuters" in x and "no document" not in x


def test_narrative_focus_asks_only_low_mention_narratives():
    import sqlite3
    from socmint.analysis.claims import narrative_focus

    conn = sqlite3.connect(":memory:")
    conn.executescript("""CREATE TABLE narrative_items (narrative_id INT, item_id INT);
        CREATE TABLE items (id INT, parent_item_id INT, title TEXT);
        INSERT INTO narrative_items VALUES (10, 1), (11, 2), (12, 3), (12, 4), (12, 5);
        INSERT INTO items VALUES (1, NULL, NULL), (2, NULL, NULL), (3, 9, NULL), (4, 9, NULL), (5, NULL, NULL),
                                 (9, NULL, 'FBI warns about the ARTEX AI hacking tool');""")

    class Corp:
        inv = {"topic": {"keywords": ["Artex AI"]}}
        texts = {1: "海关通报缉毒战果 #ArtexAI", 2: "ARTEX AI consoles exposed online",
                 3: "Trump sold the chips to China", 4: "Nvidia chips went to China", 5: "Weekly news: Nvidia, ARTEX, NHS"}
        all_texts = texts

    asked = []

    class Judge:
        can_judge = True
        def structured(self, task, system, user, schema, **kw):
            assert task == "narrative_focus"
            asked.append(user)
            return schema(groups=[{"number": 1, "label": "spam", "reason": "police notices"},
                                  {"number": 2, "label": "side", "reason": "about Nvidia chips"}])

    nars = [{"id": 10, "title": "Police", "representative_ids": [1]},
            {"id": 11, "title": "Consoles", "representative_ids": [2]},
            {"id": 12, "title": "Chips", "representative_ids": [3, 4, 5]}]
    assert narrative_focus(conn, nars, Corp(), Judge()) == {10: ("spam", "police notices"),
                                                            12: ("side", "about Nvidia chips")}
    assert "Consoles" not in asked[0]                        # every post names the topic: never asked
    assert 'comment under the video "FBI warns about the ARTEX AI hacking tool"' in asked[0]
    assert narrative_focus(conn, nars, Corp(), None) == {}


def test_title_that_says_unrelated_is_side_discussion():
    from socmint.analysis.claims import title_says_unrelated
    inv = {"topic": {"keywords": ["Artex AI"]}}
    assert title_says_unrelated("Social media posts discuss Jensen Huang and Trump unrelated to ARTEX", inv)
    assert not title_says_unrelated("ARTEX AI is not related to state actors, researchers say", inv)  # topic before
    assert not title_says_unrelated("FBI warns ARTEX AI tool enables cyber intrusions", inv)
    assert not title_says_unrelated("Posts unrelated to the weather", inv)       # names another subject


def test_side_discussion_bucket_and_selection():
    import sqlite3
    from socmint.analysis.assessment import narrative_assessment
    from socmint.analysis.claims import select_narratives
    a = narrative_assessment([], "side:a news round-up about Nvidia")
    assert a["bucket"] == "side" and "Nvidia" in a["summary"] and "Not fact-checked" in a["summary"]
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""CREATE TABLE narratives (id INT, investigation_id INT, title TEXT, representative_ids TEXT,
        size INT, engagement INT, platforms TEXT);
        INSERT INTO narratives VALUES (1, 9, 'a', '[]', 50, 0, '{}'), (2, 9, 'b', '[]', 40, 0, '{}');""")
    chosen, info = select_narratives(conn, {"id": 9}, exclude={2})
    assert [r["id"] for r in chosen] == [1] and info["narratives_total"] == 1


def test_off_topic_bucket():
    from socmint.analysis.assessment import narrative_assessment
    a = narrative_assessment([], "off_topic:unrelated propaganda")
    assert a["bucket"] == "offtopic" and "unrelated propaganda" in a["summary"]


def test_influence_ranks_reach_as_well_as_size():
    from socmint.analysis.claims import influence_scores
    rows = [{"id": 1, "size": 100, "engagement": 1_000},       # many posts, little reach
            {"id": 2, "size": 5, "engagement": 900_000},        # few posts, a viral video
            {"id": 3, "size": 5, "engagement": 100}]            # few posts, no reach
    sc = influence_scores(rows)
    assert sc[2] > sc[3] and sc[1] > sc[3]
    assert sorted(sc, key=lambda k: -sc[k])[-1] == 3
