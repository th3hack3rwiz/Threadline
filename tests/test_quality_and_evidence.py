"""Spam/hashtag-hijacking filter, coordination behavioural rule, news corroboration and query building."""
from socmint import investigations
from socmint.analysis.claims import decide, search_query_for
from socmint.db import connect, one, rows
from socmint.store import upsert_account, upsert_item

SRC = ["Google Fact Check Tools API", "GDELT global news index"]


def test_hashtag_input_is_split():
    t = investigations.normalize_topic({"hashtags": ["chinesespy #JensenHuang", "#a,#b"], "keywords": [" x "]})
    assert t["hashtags"] == ["chinesespy", "JensenHuang", "a", "b"] and t["keywords"] == ["x"]


def _corpus(posts, topic):
    from socmint.analysis.corpus import Corpus
    iid = investigations.create(name="q", topic=topic, start_date="2026-11-25", end_date="2026-12-02",
                                platforms=["telegram"], mode="live")
    conn = connect()
    for k, (acc, text) in enumerate(posts):
        a = upsert_account(conn, iid, "telegram", acc, kind="tg_channel", display_name=acc)
        upsert_item(conn, iid, "telegram", "tg_message", f"{acc}/{k}", text=text, account_id=a, container_id=a,
                    published_at=f"2026-11-26T{k % 24:02d}:{k % 60:02d}:00Z")
    conn.commit()
    return conn, Corpus.load(conn, one(conn, "SELECT * FROM investigations WHERE id=?", (iid,)), None)


def test_spam_filter_flags_hijacking_but_not_foreign_news():
    from socmint.analysis import quality
    ad = "31 years old, married nurse, financially independent, looking for mature gentlemen. #JensenHuang #random"
    posts = [("spam1", ad)] * 3 + [("spam2", ad)] * 3 + [
        ("bot", "#jensenhuang #umfrage #contentcreation #gbpusd"),
        ("ru_news", "Дженсен Хуанг вернулся на пост CEO Nvidia после отставки #JensenHuang #Nvidia"),
        ("en_news", "Nvidia board reinstated Jensen Huang as CEO after his brief resignation #Nvidia"),
    ]
    conn, c = _corpus(posts, {"entities": ["Jensen Huang"], "hashtags": ["JensenHuang"]})
    meta = quality.run(conn, c, None, "Jensen Huang")
    flags = {r["text"][:12]: r["quality_flag"] for r in rows(conn, "SELECT text, quality_flag FROM items WHERE investigation_id=?",
                                                             (c.inv["id"],))}
    assert flags[ad[:12]] == "hashtag_hijack"            # topic only in a hashtag + mass-duplicated
    assert flags["#jensenhuang"] == "hashtag_only"
    assert flags["Дженсен Хуан"] is None                  # foreign-language news is NOT spam
    assert flags["Nvidia board"] is None
    assert meta["flagged"] == 7
    assert all(i not in c.texts for i in [x["id"] for x in c.items if flags.get((x["text"] or "")[:12])])
    assert len(c.all_texts) == 9                         # coordination still sees spam


def test_metadata_only_pairs_are_not_flagged():
    from socmint.analysis import coordination
    from socmint.analysis.corpus import Corpus
    iid = investigations.create(name="c", topic={"keywords": ["x"]}, start_date="2026-11-25", end_date="2026-12-02",
                                platforms=["telegram"], mode="live")
    conn = connect()
    for k, name in enumerate(["chan_a", "chan_b"]):
        a = upsert_account(conn, iid, "telegram", name, kind="tg_channel", display_name=name,
                           created_at="2026-11-01T00:00:00Z", avatar_hash="f0f0f0f0f0f0f0f0")
        upsert_item(conn, iid, "telegram", "tg_message", f"{name}/1", text=f"Completely different text number {k} about x"
                    + (" and markets" if k else " and weather"), account_id=a, container_id=a,
                    published_at=f"2026-11-2{6 + 2 * k}T10:00:00Z")
    conn.commit()
    c = Corpus.load(conn, one(conn, "SELECT * FROM investigations WHERE id=?", (iid,)), None)
    meta = coordination.run(conn, c)
    assert meta["pairs_flagged"] == 0 and meta["clusters"] == 0   # same avatar + same creation day only


def news(stance, domain, method="llm:nvidia/test-model (headline quote verified)"):
    return {"kind": "news_report", "stance": stance, "source_name": domain, "stance_method": method}


def test_news_corroboration_needs_two_independent_outlets():
    v, c, x = decide([news("supports", "apnews.com"), news("supports", "reuters.com")], True, SRC)
    assert v == "Supported" and "2 news outlets" in x and c <= 0.7          # never High from news alone
    v, _, x = decide([news("supports", "apnews.com"), news("supports", "apnews.com")], True, SRC)
    assert v == "Insufficient Information" and "Only one news outlet (Associated Press)" in x
    v, _, x = decide([news("contradicts", "bbc.co.uk")], True, SRC)
    assert v == "Insufficient Information" and "Only one news outlet (BBC News)" in x and "low reliability" in x       # one headline never contradicts
    v, _, _ = decide([news("contradicts", "bbc.co.uk"), news("contradicts", "reuters.com")], True, SRC)
    assert v == "Contradicted"
    v, _, _ = decide([news("mentions", "cnn.com"), news("mentions", "nbc.com")], True, SRC)
    assert v == "Insufficient Information"                                                 # allegations/denials don't decide
    fc = {"kind": "fact_check", "stance": "contradicts", "stance_method": "published fact-check rating"}
    v, _, _ = decide([fc, news("supports", "a.com"), news("supports", "b.com")], True, SRC)
    assert v == "Contradicted"                                               # fact-check outranks headlines


def test_search_queries_are_short():
    q = search_query_for("Nvidia's board reinstated Jensen Huang as CEO following his brief resignation")
    assert 2 <= len(q.split()) <= 6 and "Jensen Huang" in q
    assert search_query_for("anything", "Nvidia board reinstates Huang") == "Nvidia board reinstates Huang"


def test_gdelt_results_are_parsed_and_deduplicated():
    from datetime import datetime, timezone

    from socmint.analysis.news import GdeltNews

    class FakeHttp:
        def get_json(self, url, params, use_cache=True):
            assert "sourcelang:english" in params["query"] and params["startdatetime"].startswith("2026")
            return {"articles": [
                {"title": "Nvidia board reinstates Huang", "url": "https://a.example/1", "domain": "a.example",
                 "seendate": "20261124T200000Z", "language": "English"},
                {"title": "Nvidia board reinstates Huang", "url": "https://a.example/2", "domain": "a.example",
                 "seendate": "20261124T210000Z", "language": "English"},
                {"title": "Huang returns as CEO", "url": "https://b.example/1", "domain": "b.example",
                 "seendate": "20261125T080000Z", "language": "English"}]}, True

    g = GdeltNews(connect(), datetime(2026, 11, 24, 20, tzinfo=timezone.utc), datetime(2026, 12, 2, tzinfo=timezone.utc))
    g.http = FakeHttp()
    arts = g.search("Nvidia Huang reinstated")
    assert [a["domain"] for a in arts] == ["a.example", "b.example"]
    assert arts[0]["date"] == "2026-11-24T20:00:00Z"


def test_same_outlet_on_two_channels_counts_once():
    from socmint.analysis.outlets import account_outlet, canonical
    assert canonical("cnn.com") == canonical("CNN") == canonical("edition.cnn.com") == "CNN"
    assert account_outlet({"display_name": "Forbes Breaking News"}) == "Forbes"
    assert canonical("cgtn.com") is None and canonical("Random Blog") is None   # state-run / unknown: not trusted
    v, _, x = decide([news("supports", "CNN"), news("supports", "cnn.com")], True, SRC)
    assert v == "Insufficient Information" and "Only one news outlet (CNN)" in x


def test_invented_numbers_and_vague_claims():
    from socmint.analysis.claims import is_vague, ungrounded_numbers
    assert ungrounded_numbers("Board reinstated Huang on November 23, 2023", ["reinstated on November 23"]) == ["2023"]
    assert ungrounded_numbers("Over 300 people were hospitalised", ["over 300 people in hospital"]) == []
    assert is_vague("His return was celebrated by some people") and not is_vague("Nvidia's board reinstated Huang")


def test_engagement_breakdown_uses_only_reported_metrics():
    from socmint.analysis.narratives import engagement_breakdown
    e = engagement_breakdown([{"views": 100, "likes": 5, "forwards": None, "comment_count": 2},
                              {"views": None, "likes": 3, "forwards": 4, "reply_count": 1}])
    assert e == {"views": 100, "likes_reactions": 8, "forwards": 4, "comments_replies": 3, "items_with_metrics": 2,
                 "interactions": 15}
    assert engagement_breakdown([{"text": "x"}])["views"] is None        # not reported -> None, never 0


def test_opinions_are_not_checkable():
    from socmint.analysis.claims import is_vague
    assert is_vague("Trump had better not try to pardon a traitor") and is_vague("Democrats need to deliver results")
    assert not is_vague("Nvidia's board reinstated Jensen Huang as CEO")


def test_outlet_keys_respect_second_level_domains():
    from socmint.analysis.outlets import outlet_key
    assert outlet_key("home.nzcity.co.nz") == "nzcity.co.nz" != outlet_key("www.stuff.co.nz")
    assert outlet_key("news.example.com") == "example.com"


def test_allegation_headlines_never_count_as_fact():
    from socmint.analysis import claims as C

    class FakeLLM:
        model_name = last_model = "fake"

        def structured(self, task, system, user, schema, max_tokens=0):
            return schema.model_validate({"items": [{"n": 1, "stance": "reports_as_fact", "quote": "suspected Chinese spy"}]})

    ev = C.news_evidence("Alice Huang is a spy", [{"title": "Nvidia CEO's affair with suspected Chinese spy", "url": "u",
                                                   "domain": "cnn.com", "date": None}], FakeLLM())
    assert ev and ev[0]["stance"] == "mentions"


def test_misattribution_needs_two_outlets_and_gives_potentially_misleading():
    v, _, x = decide([news("misattributed", "cnn.com"), news("misattributed", "usatoday.com")], True, SRC)
    assert v == "Potentially Misleading" and "different person" in x
    v, _, x = decide([news("misattributed", "cnn.com")], True, SRC)
    assert v == "Insufficient Information" and "Only one news outlet (CNN)" in x


def test_gdelt_stops_after_repeated_rate_limits(monkeypatch):
    from datetime import datetime, timezone

    from socmint.analysis.news import GdeltNews
    from socmint.collectors.http import ApiError

    class Throttled:
        calls = 0

        def get_json(self, url, params, use_cache=True):
            Throttled.calls += 1
            raise ApiError(429, "429", "Please limit requests")

    g = GdeltNews(connect(), datetime(2026, 11, 24, tzinfo=timezone.utc), datetime(2026, 12, 2, tzinfo=timezone.utc))
    g.http = Throttled()
    import socmint.analysis.news as N
    monkeypatch.setattr(N.time, "sleep", lambda s: None)   # no real waiting in the test
    for _ in range(5):
        g.search("Jensen Huang spy")
    assert g.disabled and Throttled.calls == 3 and "rate limited" in g.errors[-1]


def test_label_applied_to_another_party_is_misattribution():
    from socmint.analysis.claims import _polarity_disagrees, label_applied_elsewhere
    claim = "Jensen Huang is a spy"
    for h in ["What did Nvidia CEO Jensen Huang tell Congress about his affair with a suspected Chinese spy?",
              "Jensen Huang says he doesn't believe he gave sensitive information to alleged China spy",
              "What did Nvidia's CEO Jensen Huang tell a suspected Chinese spy?"]:
        assert label_applied_elsewhere(claim, h), h
    assert not label_applied_elsewhere(claim, "Officials say Jensen Huang is a spy")
    # shared surname is not the same person: the headlines DO call Alice Huang the suspected spy
    assert not label_applied_elsewhere("Alice Huang is a spy",
                                       "Jensen Huang tell Congress about his affair with a suspected Chinese spy")
    assert not label_applied_elsewhere(claim, "Nvidia board reinstates Huang as CEO")
    assert not _polarity_disagrees("Officials found no evidence China orchestrated the affair",
                                   "Officials tell Congress there is no evidence China orchestrated Huang affair")
    assert _polarity_disagrees("China orchestrated the affair", "Officials: no evidence China orchestrated the affair")


def test_misattribution_rule_overrides_model_in_news_evidence():
    from socmint.analysis import claims as C

    class FakeLLM:
        model_name = last_model = "fake"

        def structured(self, task, system, user, schema, max_tokens=0):
            return schema.model_validate({"items": [
                {"n": 1, "stance": "allegation_or_denial", "quote": "suspected Chinese spy"},
                {"n": 2, "stance": "refutes", "quote": "no evidence"}]})

    ev = C.news_evidence("Jensen Huang is a spy", [
        {"title": "Jensen Huang affair with a suspected Chinese spy", "url": "a", "domain": "cnn.com", "date": None},
        {"title": "Officials: no evidence Jensen Huang shared secrets", "url": "b", "domain": "bbc.com", "date": None}],
        FakeLLM())
    st = {e["source_name"]: e["stance"] for e in ev}
    assert st["cnn.com"] == "misattributed"


def test_template_spam_with_changing_numbers_is_flagged():
    """Crypto ticker bots reuse a topic hashtag (#ARTEX is also a coin) and change only prices/timestamps."""
    from socmint.analysis import quality
    def ticker(k, extra=""):
        return (f"Bitcoin (BTC) Current Price: {59000 + k * 7}.{k:02d} Market Cap: 1,187,{k:03d},259 Ethereum (ETH) "
                f"Current Price: {1600 + k}.95 Follow us for daily trading tips{extra} #ICHI #ARTEX #AUDM")
    posts = [(f"bot{k}", ticker(k)) for k in range(6)] + [
        ("bot_variant", ticker(9, " and profits today")),                  # small wording change: still the template
        ("analyst", "AI hacking frameworks exposed online: a new reality for cybersecurity teams #ARTEX"),
        ("news", "State-sponsored hackers used Artex AI agents in 3 intrusions, researchers say #artex"),
    ]
    conn, c = _corpus(posts, {"entities": ["Artex AI", "state-sponsored"], "hashtags": ["artex"]})
    quality.run(conn, c, None, "Artex AI")
    flags = {r["external_id"].split("/")[0]: r["quality_flag"] for r in
             rows(conn, "SELECT external_id, quality_flag FROM items WHERE investigation_id=?", (c.inv["id"],))}
    assert all(flags[f"bot{k}"] == "hashtag_hijack" for k in range(6))
    assert flags["bot_variant"] == "hashtag_hijack"
    assert flags["analyst"] is None                                     # unique text: never flagged as a flood
    assert flags["news"] is None                                        # topic in the text itself


def test_single_search_box_terms_are_sorted_into_topic_fields():
    t = investigations.normalize_topic({"terms": [
        "Artex AI, #agenticattack #statesponsored; Lazarus Group\n"
        "Nation state-sponsored threat actors are leveraging Artex AI for agentic attacks, artex ai"]})
    assert t["hashtags"] == ["agenticattack", "statesponsored"]
    assert t["entities"] == ["Artex AI", "Lazarus Group", "artex ai"]
    assert t["keywords"] == ["Nation state-sponsored threat actors are leveraging Artex AI for agentic attacks"]
    from socmint.collectors import search_terms
    assert search_terms(t)[:1] == ["Nation state-sponsored threat actors are leveraging Artex AI for agentic attacks"]
    assert "#agenticattack" in search_terms(t) and sum(x.lower() == "artex ai" for x in search_terms(t)) == 1


def test_label_as_modifier_is_not_misattribution():
    from socmint.analysis.claims import label_applied_elsewhere, label_applied_to_subject
    claim = "Alice Huang is a spy"
    # "spy" only modifies "agency": not a person labelled a spy
    assert not label_applied_elsewhere(claim, "Alice Huang in touch with Chinese spy agency during affair, NYT says")
    assert label_applied_to_subject(claim, "Alice Huang, Suspected China Spy, Spent Years in Nvidia's Orbit")
    assert label_applied_to_subject(claim, "Is Alice Huang a spy or not?")
    # the real misattribution case still works
    assert label_applied_elsewhere("Jensen Huang is a spy",
                                   "Nvidia's Jensen Huang faces scrutiny over alleged affair with Chinese spy")
    assert not label_applied_to_subject("Jensen Huang is a spy",
                                        "Nvidia's Jensen Huang faces scrutiny over alleged affair with Chinese spy")


def test_allegation_about_subject_is_unverified_not_misleading():
    from socmint.analysis.claims import decide, demote_misattribution
    def doc(title, outlet, stance):
        return {"kind": "news_report", "title": title, "source_name": outlet, "outlet": outlet.lower() + ".com",
                "stance": stance, "stance_method": "llm:test"}
    ev = [doc("Alice Huang, the suspected Chinese spy at the center of the controversy", "ElPais", "mentions"),
          doc("Is Alice Huang a Chinese Spy?", "Dispatch", "mentions"),
          doc("Alice Huang in touch with Chinese spy agency during affair", "Reuters", "misattributed"),
          doc("U.S. tracked Alice Huang's contacts with China spy agency", "NYT", "misattributed")]
    demote_misattribution("Alice Huang is a spy", ev)
    v, _, x = decide(ev, True, ["news"])
    assert v == "Insufficient Information"
    assert "allegation" in x and "4 news outlets" in x


def test_claim_tidy_and_vague_and_reaction_guards():
    from socmint.analysis.claims import REACTION, is_vague, tidy_claim
    assert tidy_claim("J: Jensen is the boss", ["x"]) == "Jensen is the boss"
    assert tidy_claim("compromised in June 2:025", ["compromised in June 2025"]) == "compromised in June 2025"
    assert tidy_claim("Meeting at 10:30", ["meeting at 10:30"]) == "Meeting at 10:30"
    assert is_vague("Jensen Huang revealed everything") and not is_vague("Alice Huang is a spy")
    assert REACTION.search("'Bro took a break to play GTA 6': Memes fly as Huang returns")
    assert not REACTION.search("Nvidia board reinstates Jensen Huang as CEO")


def test_reported_speech_and_figurative_claims():
    from socmint.analysis.claims import REPORTED_SPEECH, SPEECH_DENIAL, is_vague
    claim = "Trump stated that a review found the Jensen Huang situation poses no threat to national security"
    assert REPORTED_SPEECH.search(claim)
    assert not SPEECH_DENIAL.search("'This is a serious national security issue.' GOP bucks Trump on Nvidia")
    assert SPEECH_DENIAL.search("White House denies Trump said review cleared Huang")
    assert is_vague("Jensen is the boss") and not is_vague("Jensen is the CEO")


def test_opinions_naming_a_person_are_not_checkable():
    from socmint.analysis.claims import checkability_reason
    for t in ["Jensen has a heavy accent", "Jensen's ego is critical to his success", "Jensen Huang speaks true",
              "Huang lacks class and is full of himself"]:
        assert checkability_reason(t).startswith("it is an opinion"), t
    for t in ["Jensen Huang is a spy", "NVIDIA's board reinstated Jensen Huang as CEO 11 days after his resignation",
              "Trump called Huang brilliant"]:
        assert checkability_reason(t) == "", t


def test_situation_that_changed_is_outdated_not_conflict():
    from socmint.analysis.claims import decide

    def news(outlet, stance, date):
        return {"kind": "news_report", "source_name": outlet, "outlet": outlet.lower(), "stance": stance,
                "date": date, "title": "t", "stance_method": "llm:nvidia/test-model (headline quote verified)"}
    ev = [news("WIRED", "supports", "2026-11-17T08:00:00Z"), news("NYT", "supports", "2026-11-18T08:00:00Z"),
          news("Fortune", "contradicts", "2026-12-02T16:00:00Z"), news("CNBC", "contradicts", "2026-11-24T08:00:00Z")]
    later_posts = ["2026-11-25T10:00:00Z", "2026-11-30T10:00:00Z", "2026-12-01T10:00:00Z"]
    v, c, x = decide([dict(e) for e in ev], True, ["news"], post_dates=later_posts)
    assert v == "Potentially Misleading" and x.startswith("Outdated") and "24 Nov 2026" in x
    early_posts = ["2026-11-17T10:00:00Z", "2026-11-18T10:00:00Z"]
    v, c, x = decide([dict(e) for e in ev], True, ["news"], post_dates=early_posts)
    assert v == "Supported" and x.startswith("Accurate when posted")
    # overlapping dates: a genuine conflict stays Unverified
    ev[2]["date"] = "2026-11-17T09:00:00Z"
    v, c, x = decide([dict(e) for e in ev], True, ["news"], post_dates=later_posts)
    assert v == "Insufficient Information" and "conflicts" in x


def test_narrative_assessment_buckets_and_reasons():
    from socmint.analysis.assessment import narrative_assessment

    def claim(i, verdict, cw=True, ev=()):
        return {"id": i, "text": f"claim {i}", "verdict": verdict, "check_worthy": cw, "item_ids": [1],
                "explanation": f"why {i}", "confidence_label": "Low", "evidence": list(ev)}
    bbc = {"kind": "news_report", "source_name": "BBC", "stance": "supports", "decisive": True, "title": "h", "url": "u"}
    a = narrative_assessment([claim(1, "Supported", ev=[bbc]), claim(2, "Insufficient Information", cw=False)])
    assert a["bucket"] == "supported" and "BBC" in a["summary"] and "opinion" in a["summary"]
    assert a["points"][0]["sources"][0]["name"] == "BBC"
    a = narrative_assessment([claim(1, "Supported", ev=[bbc]), claim(3, "Potentially Misleading")])
    assert a["bucket"] == "misleading" and "mixes accurate and misleading" in a["summary"]
    assert narrative_assessment([claim(1, "Supported"), claim(2, "Unverified")])["bucket"] == "partly"
    assert narrative_assessment([claim(2, "Unverified")])["bucket"] == "unverified"
    assert narrative_assessment([claim(2, "Insufficient Information", cw=False)])["bucket"] == "opinion"
    assert narrative_assessment([])["bucket"] == "none"


def test_single_unverified_claim_summary_says_not_confirmed():
    from socmint.analysis.assessment import narrative_assessment
    c = {"id": 1, "text": "Microsoft Perception detects ARTEX attacks", "verdict": "Unverified", "check_worthy": 1,
         "confidence_label": "Low", "explanation": "", "item_ids": [1],
         "evidence": [{"kind": "news", "outlet": "Business Standard", "stance": "supports", "title": "x", "url": "u"}]}
    a = narrative_assessment([c])
    assert a["bucket"] == "unverified"
    assert "is not confirmed or refuted" in a["summary"]
    assert "Only one outlet reports it (Business Standard)" in a["summary"]
