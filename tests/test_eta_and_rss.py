"""Remaining-time estimate and the Google/Bing News RSS parser (no network)."""
import json
from datetime import datetime, timedelta, timezone

from socmint import eta
from socmint.analysis.news import _parse_rss
from socmint.analysis.outlets import outlet_key
from socmint.db import connect


def _z(dt):
    return dt.isoformat().replace("+00:00", "Z")


def test_eta_counts_down_a_fixed_plan_and_lists_steps():
    conn = connect()
    now = datetime.now(timezone.utc)
    plan = {"stages": {"setup": 5, "vectorise": 30, "spam_filter": 3, "narratives": 20, "claims": 300,
                       "coordination": 20, "propagation": 1}, "basis": "the previous run of this investigation",
            "detail": {}}
    live = {"analysis_started_at": _z(now - timedelta(seconds=100)), "items": 1000, "stage": "coordination",
            "stage_started_at": _z(now - timedelta(seconds=5)), "plan": plan,
            "timings": {"setup": 4, "vectorise": 30, "spam_filter": 3, "narratives": 20, "claims": 290}}
    inv = {"id": 999999, "status": "analyzing", "progress": 0.92,
           "stats": json.dumps({"run": {"started_at": _z(now - timedelta(seconds=300)), "live": live}})}
    e = eta.estimate(conn, inv)
    assert e["phase"] == "coordination" and 295 <= e["elapsed_s"] <= 305
    assert abs(e["remaining_s"] - (20 - 5 + 1)) <= 2            # plan minus time spent, plus later steps
    assert [s["state"] for s in e["steps"]] == ["done"] * 5 + ["current", "upcoming"]
    assert e["steps"][0]["actual_s"] == 4 and e["basis"] == plan["basis"]
    live["stage_started_at"] = _z(now - timedelta(seconds=60))      # over plan: small stable allowance
    inv["stats"] = json.dumps({"run": {"started_at": _z(now - timedelta(seconds=360)), "live": live}})
    assert abs(eta.estimate(conn, inv)["remaining_s"] - (2 + 1)) <= 1   # 10 % of the planned 20 s
    assert eta.estimate(conn, {**inv, "status": "completed"}) is None


def test_eta_per_unit_pace_moves_from_plan_to_observed():
    conn = connect()
    now = datetime.now(timezone.utc)
    # previous run: evidence for 60 claims took 120 s (2 s per claim); this run is 3x slower (6 s per claim)
    plan = {"stages": {"setup": 5, "vectorise": 30, "spam_filter": 3, "narratives": 20, "claims": 200,
                       "coordination": 20, "propagation": 1}, "basis": "the previous run of this investigation",
            "detail": {"claims.extract": {"s": 60, "units": 30}, "claims.evidence": {"s": 120, "units": 60}}}

    def est(done, spent):
        live = {"items": 1000, "stage": "claims", "stage_started_at": _z(now - timedelta(seconds=100 + spent)),
                "plan": plan, "timings": {"narratives": 20},
                "unit": {"step": "claims", "phase": "evidence", "done": done, "total": 60,
                         "started_at": _z(now - timedelta(seconds=spent))}}
        inv = {"id": 999999, "status": "analyzing", "progress": 0.8,
               "stats": json.dumps({"run": {"started_at": _z(now - timedelta(seconds=500)), "live": live}})}
        return eta.estimate(conn, inv)["remaining_s"] - 21          # minus coordination + propagation
    assert abs(est(0, 0) - 120) <= 3                                 # nothing observed yet: the plan (2 s/claim)
    early, late = est(5, 30), est(40, 240)                           # observed 6 s/claim
    assert 120 < early < 330                                          # moving towards 55 x 6 = 330
    per_unit = (2 * eta.PRIOR_UNITS + 240) / (eta.PRIOR_UNITS + 40)
    assert abs(late - (20 * per_unit - min(240 - 40 * per_unit, 0.9 * per_unit))) <= 3   # observed pace dominates

    # with a recorded time profile (first half of the claims took 70 % of the time), a slow start is expected
    plan["detail"]["claims.evidence"]["profile"] = [0.2, 0.35, 0.47, 0.58, 0.7, 0.77, 0.84, 0.9, 0.95, 1.0]
    assert abs(est(30, 84) - 36) <= 3            # 70 % of the 120 s spent at half-way, on plan -> 36 s left
    assert est(30, 168) > 36 * 1.5                # running 2x slower than the profile -> clearly more time left


def test_plan_prefers_this_investigations_previous_run():
    conn = connect()
    inv = {"id": 999999, "analysis_meta": {"timings_s": {"claims": 123.0, "vectorise": 50.0}},
           "stats": {"items": {"youtube:yt_video": 1000}}}
    p = eta.plan(conn, inv, 1100)
    assert p["basis"] == "the previous run of this investigation"
    # the record has no ai_workers: it ran one claim at a time, so the claims step is scaled to the current workers
    from socmint.config import settings
    assert p["stages"]["claims"] == round(123.0 * eta.speedup(1) / eta.speedup(settings.nvidia_workers), 1)
    assert p["stages"]["vectorise"] == 55.0
    assert eta.plan(conn, inv, 5000)["basis"] != "the previous run of this investigation"   # different data


def test_plan_uses_warm_cache_timings_for_a_quick_reanalysis():
    from datetime import datetime, timedelta, timezone
    conn = connect()
    from socmint.config import settings
    cold = {"timings_s": {"claims": 400.0}, "items": 1000, "ai_workers": settings.nvidia_workers}
    warm = {"timings_s": {"claims": 130.0}, "items": 1000}
    now = datetime.now(timezone.utc)
    meta = {"timings_s": {"claims": 130.0}, "timing_runs": {"cold": cold, "warm": warm},
            "completed_at": (now - timedelta(hours=1)).isoformat()}
    inv = {"id": 999999, "analysis_meta": meta, "stats": {"items": {"youtube:yt_video": 1000}}}
    assert eta.plan(conn, inv, 1000)["stages"]["claims"] == 130.0          # same data, an hour later: caches warm
    meta["completed_at"] = (now - timedelta(hours=30)).isoformat()
    assert eta.plan(conn, inv, 1000)["stages"]["claims"] == 400.0          # news cache expired
    meta["completed_at"] = (now - timedelta(hours=1)).isoformat()
    assert eta.plan(conn, inv, 1050)["stages"]["claims"] == 400.0          # new items: new AI calls


def test_rss_parsing_names_outlets_and_unwraps_links():
    google = b"""<rss><channel><item><title>FBI warns ARTEX AI hacking tool is powering global cyberattacks - BleepingComputer</title>
      <link>https://news.google.com/rss/articles/abc</link><pubDate>Sun, 15 Nov 2026 08:00:00 GMT</pubDate>
      <source url="https://www.bleepingcomputer.com">BleepingComputer</source></item></channel></rss>"""
    g = _parse_rss("Google News", google)[0]
    assert g["title"] == "FBI warns ARTEX AI hacking tool is powering global cyberattacks"
    assert g["domain"] == "bleepingcomputer.com" and g["outlet_name"] == "BleepingComputer"
    bing = b"""<rss xmlns:News="https://www.bing.com/news/search?q=x&amp;format=rss"><channel><item>
      <title>FBI issues warning on ARTEX</title>
      <link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3a%2f%2fwww.msn.com%2fen-us%2fnews%2fx</link>
      <description>The FBI warned about an AI tool.</description><pubDate>Wed, 18 Nov 2026 08:09:33 GMT</pubDate>
      <News:Source>Newsweek</News:Source></item></channel></rss>"""
    b = _parse_rss("Bing News", bing)[0]
    assert b["url"] == "https://www.msn.com/en-us/news/x"
    assert b["domain"] == "Newsweek"              # syndicated on msn.com: counts as the original outlet
    assert b["snippet"] == "The FBI warned about an AI tool."
    assert outlet_key(g["domain"]) != outlet_key(b["domain"])     # two independent outlets
    assert outlet_key("newsweek.com") == outlet_key("Newsweek")   # same outlet whichever feed names it


def test_rescale_parallel_and_news_units():
    from socmint.config import settings
    detail = {"claims.evidence": {"s": 280.0, "units": 10}, "claims.news": {"s": 50.0, "units": 10},
              "narratives.label": {"s": 100.0, "units": 10}}
    old = eta.rescale(detail, {"ai_workers": 1})          # sequential run, news units counted claim searches only
    assert "claims.news" not in old
    assert old["narratives.label"]["s"] == 100.0           # titles are not parallel
    assert old["claims.evidence"]["s"] == round(280.0 / eta.speedup(settings.nvidia_workers), 2)
    same = eta.rescale(detail, {"ai_workers": settings.nvidia_workers, "units_v": eta.UNITS_V})
    assert same["claims.evidence"]["s"] == 280.0 and same["claims.news"]["s"] == 50.0


def test_claims_for_caps_at_two_per_narrative():
    assert eta.claims_for(22, 2.0) == 44
    assert eta.claims_for(79, 1.4) == 111
    assert eta.claims_for(10, 5.0) == 50           # cap is 60 here (minimum); 50 found
    assert eta.claims_for(100, 3.0) == 150


def test_unit_estimate_drops_a_plan_that_is_far_off():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    # plan from a cached re-run: 60 claims in 8.5 s; this run took 300 s for the first 7 of 41 claims
    detail = {"claims.evidence": {"s": 8.53, "units": 60,
                                  "profile": [0.019, 0.035, 0.055, 0.071, 0.091, 0.921, 0.942, 0.965, 0.98, 0.998]}}
    unit = {"phase": "evidence", "done": 7, "total": 41,
            "started_at": (now - timedelta(seconds=300)).isoformat().replace("+00:00", "Z")}
    left = eta._unit_left("claims", 20.0, unit, detail, now)
    assert 900 < left < 2500          # ~43 s per claim x 34 claims left, not "a few seconds"


def test_warm_plan_replaced_when_answers_are_not_reused():
    from datetime import datetime, timezone
    from socmint.db import utcnow
    conn = connect()
    inv_id = 424242
    start = utcnow()
    conn.executemany("INSERT INTO llm_calls(ts, investigation_id, provider, model, task, prompt_hash, latency_ms, cached, ok)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", [(start, inv_id, "nvidia", "m", "claim_extraction", "h", 9000, 0, 1)] * 6)
    conn.commit()
    assert not eta._answers_reused(conn, {"id": inv_id}, {"analysis_started_at": start})
    assert eta._answers_reused(conn, {"id": inv_id + 1}, {"analysis_started_at": start})     # no calls yet
