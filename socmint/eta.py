"""Elapsed / remaining time of a running investigation.

A PLAN (seconds per analysis step) is fixed once when the analysis starts and stored in `$.run.live.plan`:
  - re-analysing the same data: this investigation's own previous step timings - the latest run with warm caches
    when re-analysed within 24 h, else the latest cold-cache run - by far the best predictor;
  - otherwise: completed runs on this machine (per-item steps scale with the item count; AI steps use the median),
    or conservative defaults.
Without such a record the plan is built from what the logs say about this machine (Update 2026-12-07):
  - llm_calls: the latest AI call latencies per task (title, claim extraction, judge) give the cost of each AI unit,
    so a month of data with 135 narratives is planned as ~25 AI calls x their current speed, not as "like last time";
  - collection_log: past collections (first platform line .. "collection finished") give seconds per day of window;
  - per-item steps use the per-item rate of recent runs plus a fixed start-up cost.
Steps without unit progress count down from the plan. Steps that report units of work (narrative k of N, claim k
of N) start from the plan's per-unit cost and time profile and move to this run's observed pace as units complete.
The UI shows a ticking countdown and a finish time, gliding towards each new estimate.
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import datetime, timedelta, timezone

STAGES = ["setup", "vectorise", "spam_filter", "narratives", "claims", "coordination", "propagation"]
LABELS = {"collection": "Collecting", "setup": "Preparing", "vectorise": "Vectorising content",
          "spam_filter": "Filtering spam", "narratives": "Building narratives", "claims": "Checking claims",
          "coordination": "Coordination", "propagation": "Propagation"}
PER_ITEM = {"vectorise", "spam_filter", "coordination", "propagation"}
DEFAULTS = {"setup": 10.0, "vectorise": 0.04, "spam_filter": 0.003, "narratives": 200.0, "claims": 300.0,
            "coordination": 0.01, "propagation": 0.001}      # per-item stages: seconds per item
COORD_V = 2   # coordination timings before 2026-12-08 (no shingle cache) were ~10x slower: not used for predictions
# progress ranges that stages report into (pipeline.py), for the within-stage pace
RANGES = {"collection": (0.02, 0.47), "narratives": (0.55, 0.7), "claims": (0.7, 0.9)}
DEFAULT_COLLECTION_S = 180.0


def _solo() -> int:
    from .analysis import narratives as narr_mod
    return narr_mod.AI_LABEL_SOLO


def _ts(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def _json(v) -> dict:
    if isinstance(v, dict):
        return v
    try:
        return json.loads(v or "{}") or {}
    except ValueError:
        return {}


def _history(conn, exclude_id: int) -> tuple[dict[str, float], float | None, int]:
    """Per-stage prediction parameters from completed runs, median collection time, number of runs used."""
    samples: dict[str, list[float]] = {k: [] for k in STAGES}
    pooled: dict[str, list[float]] = {k: [0.0, 0.0] for k in PER_ITEM}     # seconds, items
    collection: list[float] = []
    n = 0
    for r in conn.execute("SELECT id, analysis_meta, stats, (SELECT count(*) FROM items WHERE investigation_id=v.id) "
                          "FROM investigations v WHERE status='completed' AND id<>?", (exclude_id,)):
        t = dict(_json(r[1]).get("timings_s") or {})
        if (_json(r[1]).get("timings_v") or {}).get("coordination", 1) < COORD_V:
            t.pop("coordination", None)
        run = _json(r[2]).get("run") or {}
        items = r[3] or 0
        if not t or items < 20:
            continue
        n += 1
        for k, v in t.items():
            if k in PER_ITEM:          # pooled rate: large runs dominate, small runs' start-up costs do not
                if items < 500:
                    continue
                pooled[k][0] += max(0.0, v - FIXED_S.get(k, 0.0))
                pooled[k][1] += items
            elif k in samples:
                samples[k].append(v)
        if run.get("collection_s"):
            collection.append(float(run["collection_s"]))
    params = {k: (statistics.median(v) if v else DEFAULTS[k]) for k, v in samples.items()}
    for k, (secs, n_items) in pooled.items():
        if n_items:
            params[k] = secs / n_items
    return params, (statistics.median(collection) if collection else None), n


# ---------- parallel claims step (socmint/parallel.py) ----------
UNITS_V = 2      # 2: "claims.news" units count every search (claims + denials + narrative titles); 1 = claim searches only
AI_PHASES = ("claims.extract", "claims.checkability", "claims.evidence")
NEWS_SEARCH_S = 2.6   # one search, Google (1.5 s pacing) then Bing (1 s), measured on the Artex log (92 searches, 4 min)
NEWS_SPEEDUP = 1.7    # 3 searches in flight: Google and Bing are queried at the same time, each still paced


def speedup(workers: int) -> float:
    """Wall-clock gain of running AI calls `workers` at a time. Not `workers`: the 1.6 s global pacing, Bing look-ups
    and per-host article waits do not overlap fully (estimate; runs measured with the same worker count replace it)."""
    return 1.0 + 0.6 * (max(1, int(workers or 1)) - 1)


def rescale(detail: dict, rec: dict) -> dict:
    """A recorded run's per-phase costs translated to the current settings: AI phases by the change in parallel
    workers; news searches recorded before every search was counted (units_v 1) are dropped (different unit)."""
    from .config import settings
    f = speedup(rec.get("ai_workers", 1)) / speedup(settings.nvidia_workers)
    out = {}
    for k, d in (detail or {}).items():
        if k == "claims.news" and rec.get("units_v", 1) < UNITS_V:
            continue
        d = dict(d)
        if k in AI_PHASES and abs(f - 1.0) > 1e-6 and "s" in d:
            d["s"] = round(d["s"] * f, 2)
        elif k == "claims.news" and rec.get("ai_workers", 1) == 1 and settings.nvidia_workers > 1 and "s" in d:
            d["s"] = round(d["s"] / NEWS_SPEEDUP, 2)
        out[k] = d
    return out


def _completed_meta(conn, exclude_id: int | None = None) -> list[dict]:
    try:
        return [_json(r[0]) for r in conn.execute("SELECT analysis_meta FROM investigations WHERE status='completed' "
                                                  "AND id<>?", (exclude_id or -1,))]
    except Exception:
        return []


def pooled_unit_costs(conn, exclude_id: int | None = None) -> dict[str, float]:
    """Measured seconds per unit for the claims phases across all investigations' first (cold-cache) runs, at the
    current parallel setting. The AI call log alone under-estimated a claim 2-3x: besides the stance call a claim
    makes fact-check matching and conflict calls, Bing look-ups, article reads and 429 waits (Artex: 35 s per claim
    measured vs 14 s predicted)."""
    vals: dict[str, list[float]] = {}
    for m in _completed_meta(conn, exclude_id):
        rec = (m.get("timing_runs") or {}).get("cold")
        if not rec:
            continue
        for k, d in rescale(rec.get("timings_detail") or {}, rec).items():
            if k.startswith("claims.") and d.get("units") and d.get("s") is not None and d["units"] >= 5:
                vals.setdefault(k, []).append(d["s"] / d["units"])
    return {k: round(statistics.median(v), 2) for k, v in vals.items()}


def claim_counts(conn, n_narratives: int) -> dict[str, float]:
    """How many narratives get fact-checked, claims checked and searches made, from earlier runs' records
    (Artex: 22 narratives -> 44 claims, 92 searches; Jensen: 117 -> 79 checked -> 109 claims)."""
    from .analysis import claims as claims_mod
    sel_share, per_sel, searches = [], [], []
    for m in _completed_meta(conn):
        c = m.get("claims") or {}
        sel = c.get("selection") or {}
        if sel.get("narratives_total") and sel.get("narratives_checked") and c.get("claims"):
            sel_share.append(sel["narratives_checked"] / sel["narratives_total"])
            per_sel.append(c["claims"] / sel["narratives_checked"])
            extra = (c.get("challenge_searches") or {}).get("queries", 0) + (c.get("narrative_searches") or {}).get("queries", 0)
            if extra:
                searches.append(1.0 + extra / c["claims"])
    share = statistics.median(sel_share) if sel_share else 0.5
    n_sel = min(n_narratives, max(min(n_narratives, claims_mod.MIN_NARRATIVES), round(share * n_narratives)),
                claims_mod.MAX_NARRATIVES)
    return {"narratives": n_sel, "claims": claims_for(n_sel, statistics.median(per_sel) if per_sel else 1.6),
            "searches_per_claim": statistics.median(searches) if searches else 2.1}


def claims_for(n_selected: int, per_narrative: float = 1.6) -> int:
    """Claims checked for n selected narratives: about per_narrative found each, capped at 2 per narrative (60..150)."""
    from .analysis import claims as claims_mod
    cap = max(claims_mod.MAX_CLAIMS, min(claims_mod.MAX_CLAIMS_CEILING, claims_mod.CLAIMS_PER_NARRATIVE * n_selected))
    return max(1, min(cap, round(per_narrative * n_selected)))


# ---------- what the logs say about this machine ----------
AI_RECENT = 25            # latest uncached calls per task used for its typical latency
DEFAULT_UNIT = {"narratives.label": 12.0, "narratives.label_batch": 30.0, "claims.extract": 20.0,
                "claims.checkability": 10.0, "claims.news": 3.0, "claims.evidence": 6.0}


def _latency(conn, tasks: tuple[str, ...], provider: str | None = None) -> float | None:
    """Median seconds of the latest uncached, successful AI calls for these tasks (None if never seen)."""
    q = (f"SELECT latency_ms FROM llm_calls WHERE cached=0 AND ok=1 AND task IN ({','.join('?' * len(tasks))})"
         + (" AND provider=?" if provider else "") + " ORDER BY id DESC LIMIT ?")
    try:
        vals = [r[0] / 1000 for r in conn.execute(q, (*tasks, *((provider,) if provider else ()), AI_RECENT))]
    except Exception:            # older databases / tests without the table
        return None
    return statistics.median(vals) if vals else None


def unit_priors(conn) -> dict[str, float]:
    """Seconds per unit of work for the steps that report units, from the AI call log (current machine speed)."""
    from .analysis import narratives as narr_mod
    pr = dict(DEFAULT_UNIT)
    lab = _latency(conn, ("narrative_label",), "nvidia")
    if lab:
        pr["narratives.label"] = lab
    bat = _latency(conn, ("narrative_label_batch",), "nvidia")
    pr["narratives.label_batch"] = bat or pr["narratives.label"] * 0.5 * narr_mod.LABEL_BATCH
    ext = _latency(conn, ("claim_extraction",), "nvidia")
    if ext:
        pr["claims.extract"] = ext
    judge = _latency(conn, ("news_stance", "factcheck_match", "stance"), "nvidia")
    # per claim without measured runs: a stance call + ~0.5 fact-check matching + ~0.4 conflict calls, plus ~8 s of
    # Bing look-ups and article reads; AI parts overlap when several run at once
    from .config import settings
    sp = speedup(settings.nvidia_workers)
    pr["claims.evidence"] = (8.0 + 1.9 * max(1.6, judge or 12.0)) / sp
    pr["claims.extract"] = pr["claims.extract"] / sp
    pr["claims.news"] = NEWS_SEARCH_S / (NEWS_SPEEDUP if settings.nvidia_workers > 1 else 1.0)
    chk = _latency(conn, ("claim_checkability",), "nvidia")
    if chk:
        pr["claims.checkability"] = chk
    pr.update(pooled_unit_costs(conn))      # measured per-unit costs win over call latencies
    return {k: round(v, 2) for k, v in pr.items()}


def label_calls(n_narratives: int, ai_max: int | None = None) -> tuple[int, int]:
    """(single calls, batch calls) the narrative step will make for n narratives."""
    from .analysis import narratives as narr_mod
    n_ai = min(n_narratives, narr_mod.AI_LABEL_MAX if ai_max is None else ai_max)
    solo = min(n_ai, narr_mod.AI_LABEL_SOLO)
    return solo, -(-(n_ai - solo) // narr_mod.LABEL_BATCH)


def _collection_history(conn, exclude_id: int | None = None) -> list[float]:
    """Seconds per day of the date window of past collections, read from the collection log: a collection is a
    burst of platform lines (gaps < 20 min) ending in "collection finished"."""
    out: list[float] = []
    try:
        invs = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, start_date, end_date FROM investigations")}
        rows_ = conn.execute("SELECT investigation_id, ts, message FROM collection_log WHERE platform IS NOT NULL "
                             "ORDER BY investigation_id, id").fetchall()
    except Exception:
        return out
    from datetime import date as _date
    cur: dict = {}
    for inv_id, ts, msg in rows_:
        t = _ts(ts)
        if t is None or inv_id == exclude_id or inv_id not in invs:
            continue
        c = cur.get(inv_id)
        if c is None or (t - c["last"]).total_seconds() > 1200:
            c = cur[inv_id] = {"first": t, "last": t}
        c["last"] = t
        if "collection finished" in msg:
            c["done"] = t
            s0, e0 = invs[inv_id]
            try:
                days = (_date.fromisoformat(e0) - _date.fromisoformat(s0)).days + 1
            except (TypeError, ValueError):
                continue
            secs = (c["done"] - c["first"]).total_seconds()
            if secs > 5 and days > 0:
                out.append(secs / days)
    return out[-12:]


def collection_plan(conn, inv: dict) -> float:
    from datetime import date as _date
    hist = _collection_history(conn, None)
    try:
        days = (_date.fromisoformat(inv["end_date"]) - _date.fromisoformat(inv["start_date"])).days + 1
    except (TypeError, ValueError, KeyError):
        days = 7
    if hist:
        return max(60.0, statistics.median(hist) * days)
    return DEFAULT_COLLECTION_S


FIXED_S = {"vectorise": 10.0}     # start-up cost (model load) that must not be scaled by the item count


def _predict(params: dict[str, float], stage: str, items: int) -> float:
    return FIXED_S.get(stage, 0.0) + params[stage] * items if stage in PER_ITEM else params[stage]


def plan(conn, inv: dict, items: int, force_cold: bool = False) -> dict:
    """{"stages": {stage: seconds}, "basis": str}, fixed at the start of an analysis."""
    from .config import settings
    params, _, n = _history(conn, inv["id"])
    stages = {s: round(_predict(params, s, items), 1) for s in STAGES}
    basis = f"{n} earlier run{'s' if n != 1 else ''} on this machine" if n else "default estimates"
    priors = unit_priors(conn)
    # AI steps from the number of AI calls this much data will need x the current speed of each call
    opts = _json(inv.get("options"))
    n_narr = max(5, round(_narratives_per_sqrt_item(conn) * math.sqrt(items)))
    solo, batches = label_calls(n_narr, opts.get("ai_label_narratives"))
    stages["narratives"] = round(0.001 * items + solo * priors["narratives.label"]
                                 + batches * priors["narratives.label_batch"], 1)
    cc = claim_counts(conn, n_narr)
    n_sel, n_claims = cc["narratives"], cc["claims"]
    stages["claims"] = round(n_sel * priors["claims.extract"] + -(-n_claims // 15) * priors["claims.checkability"]
                             + n_claims * cc["searches_per_claim"] * priors["claims.news"]
                             + n_claims * priors["claims.evidence"], 1)
    if n:
        basis += " + current AI speed from the AI call log"
    meta = _json(inv.get("analysis_meta"))
    prev_items = sum((_json(inv.get("stats")).get("items") or {}).values())
    rec, kind = _previous_record(meta, items, prev_items, force_cold)
    detail: dict = {}
    if rec:
        n_prev = rec.get("items") or prev_items
        for s, v in (rec.get("timings_s") or {}).items():
            if s == "coordination" and rec.get("coord_v", 1) < COORD_V:
                continue                      # measured before the shingle cache: ~10x too slow
            if s in stages:
                stages[s] = round(v * (items / n_prev) if s in PER_ITEM else v, 1)
        warm_rec = kind.startswith("re-analysis")       # answers cached: parallel calls change little
        detail = (rec.get("timings_detail") or {}) if warm_rec else rescale(rec.get("timings_detail") or {}, rec)
        if not warm_rec and "claims" in stages and rec.get("ai_workers", 1) != settings.nvidia_workers:
            stages["claims"] = round(stages["claims"] * speedup(rec.get("ai_workers", 1)) / speedup(settings.nvidia_workers), 1)
        basis = f"the previous {kind}run of this investigation"
    return {"stages": stages, "basis": basis, "detail": detail, "unit_priors": priors,
            "claims_plan": {"narratives": n_sel, "claims": n_claims, "searches_per_claim": cc["searches_per_claim"]}}


def _narratives_per_sqrt_item(conn) -> float:
    """Narratives / sqrt(items) in past runs: more items give more narratives, but much less than linearly
    (739 items -> 33, 3,766 -> 34, 15,513 -> 107 on this machine)."""
    vals = []
    try:
        for n_items, n_narr in conn.execute(
                "SELECT (SELECT count(*) FROM items WHERE investigation_id=v.id), (SELECT count(*) FROM narratives "
                "WHERE investigation_id=v.id) FROM investigations v WHERE status='completed'"):
            if n_items and n_items >= 500 and n_narr:
                vals.append(n_narr / math.sqrt(n_items))
    except Exception:
        pass
    return statistics.median(vals) if vals else 0.8


WARM_HOURS = 24      # news searches are cached for 24 h; AI answers for good


def _previous_record(meta: dict, items: int, prev_items: int, force_cold: bool = False) -> tuple[dict | None, str]:
    """This investigation's earlier timings that best match the coming run. Runs with warm caches (AI answers and
    news searches stored) take a fraction of a first run, so: same data re-analysed within 24 h -> the latest
    warm-cache run if there is one; otherwise (or after new data) the latest cold-cache run."""
    if not prev_items or abs(items - prev_items) > 0.25 * prev_items or not meta.get("timings_s"):
        return None, ""
    runs = meta.get("timing_runs") or {}
    done = _ts(meta.get("completed_at"))
    recent = bool(done) and (datetime.now(timezone.utc) - done) < timedelta(hours=WARM_HOURS)
    if recent and items == prev_items and not force_cold:
        if runs.get("warm"):
            return runs["warm"], "re-analysis "
        latest = {"timings_s": meta["timings_s"], "timings_detail": meta.get("timings_detail") or {},
                  "items": prev_items}
        return latest, ""
    if runs.get("cold"):
        return runs["cold"], ""
    return {"timings_s": meta["timings_s"], "timings_detail": meta.get("timings_detail") or {}, "items": prev_items}, ""


# Steps that report units of work ("claim 12 of 60") and the sub-phases they go through, with the share of the
# step's time each sub-phase takes when no measured breakdown exists yet.
PHASES = {"narratives": ["label"], "claims": ["extract", "checkability", "news", "evidence"]}
DEFAULT_SHARE = {"narratives.label": 0.9, "claims.extract": 0.3, "claims.checkability": 0.05, "claims.news": 0.0,
                 "claims.evidence": 0.65}
OFF_PLAN = 3.0           # a plan off by more than 3x after OFF_PLAN_UNITS units is dropped for this run's own pace
OFF_PLAN_UNITS = 3
PRIOR_UNITS = 10         # weight of the planned per-unit cost, in units, against the units observed in this run
                         # (replay of a real run: 10 halves the worst error of 3; early units are the noisiest)


def _stage_left(planned: float, elapsed: float) -> float:
    """Steps without unit progress: plan minus time spent; past the plan, a small stable allowance."""
    return max(planned - elapsed, min(30.0, 0.1 * planned) if planned > 0 else 0.0)


def _unit_left(stage: str, planned_step: float, unit: dict, detail: dict, now: datetime,
               priors: dict | None = None, claims_plan: dict | None = None) -> float:
    """Remaining seconds of a step that reports units. The cost per unit starts from the plan (the previous run's
    measured cost) and moves to this run's observed pace as units complete:
        per_unit = (planned_per_unit * K + seconds_spent) / (K + units_done)
    so the estimate is right early when the plan is good, and self-corrects quickly when it is not."""
    phase, done, total = unit["phase"], int(unit.get("done") or 0), int(unit.get("total") or 0)
    spent = max(0.0, (now - (_ts(unit.get("started_at")) or now)).total_seconds())
    key = f"{stage}.{phase}"
    d = detail.get(key) or {}
    prof = d.get("profile")
    if d.get("units") and prof and len(prof) == 10 and total:
        # the previous run's time profile: early units are often slower (largest narratives, cold caches)
        prior_total = d["s"] * total / d["units"]
        curve = [0.0] + list(prof)                             # share of time spent at 0 %, 10 % ... 100 % of units
        x = min(10.0, 10 * done / total)                       # position on the curve, 0..10
        i = min(9, int(x))
        f = curve[i] + (curve[i + 1] - curve[i]) * (x - i)     # expected share of the phase's time spent so far
        expected_spent = f * prior_total
        w = done / (PRIOR_UNITS + done)                          # trust in this run's speed relative to the plan
        ratio = (spent / expected_spent) if expected_spent > 1 else (spent / 1.0 if done >= OFF_PLAN_UNITS else 1.0)
        speed = 1.0 + w * (max(0.2, min(5.0, ratio)) - 1.0)
        left = (1.0 - f) * prior_total * speed
        if done >= OFF_PLAN_UNITS and (ratio > OFF_PLAN or ratio < 1 / OFF_PLAN):
            # the plan is not this run (cache state or settings changed): this run's own pace only
            left = spent / done * (total - done)
        if done == 0:
            left = max(0.0, prior_total - spent)
    else:
        if d.get("units"):
            prior = d["s"] / d["units"]
        elif priors and key == "narratives.label" and total:
            solo = min(total, _solo())
            prior = (solo * priors["narratives.label"] + (total - solo) * priors["narratives.label_batch"]) / total
        elif priors and key in priors:
            prior = priors[key]
        else:
            prior = planned_step * DEFAULT_SHARE.get(key, 0.5) / max(1, total)
        per_unit = (prior * PRIOR_UNITS + spent) / (PRIOR_UNITS + done)
        if done >= OFF_PLAN_UNITS and prior > 0 and not (1 / OFF_PLAN <= (spent / done) / prior <= OFF_PLAN):
            per_unit = spent / done                     # the plan is not this run: its own pace only
        left = per_unit * max(0, total - done)
        if done < total:                   # the unit in progress is partly done already (at most ~90 %)
            partial = max(0.0, spent - per_unit * done)
            left -= min(partial, 0.9 * per_unit)
    phases = PHASES.get(stage, [])
    later = phases[phases.index(phase) + 1:] if phase in phases else []
    if priors and stage == "claims" and phase == "extract" and "evidence" in later and not detail.get("claims.evidence"):
        # the claims to check follow from the narratives being read (learned claims per narrative, capped 60..150);
        # every claim also brings ~2 news searches (claim, denials, narrative title) - missing before 2026-12-08
        cp = claims_plan or {}
        per = (cp["claims"] / cp["narratives"]) if cp.get("narratives") else 1.6
        n_claims = claims_for(total, per)
        return (left + -(-n_claims // 15) * priors.get("claims.checkability", 10)
                + n_claims * cp.get("searches_per_claim", 2.1) * priors.get("claims.news", NEWS_SEARCH_S)
                + n_claims * priors["claims.evidence"])
    for ph in later:
        dd = detail.get(f"{stage}.{ph}") or {}
        if "s" in dd:
            left += dd["s"]
        elif stage == "claims" and ph == "news" and priors:
            # no measured search phase (older records counted only claim searches): claims x searches per claim
            n_claims = (detail.get("claims.evidence") or {}).get("units") or (claims_plan or {}).get("claims") or 60
            left += n_claims * (claims_plan or {}).get("searches_per_claim", 2.1) * priors.get("claims.news", NEWS_SEARCH_S)
        else:
            left += planned_step * DEFAULT_SHARE.get(f"{stage}.{ph}", 0.0)
    return left


def _answers_reused(conn, inv: dict, live: dict) -> bool:
    """True unless this run has made >= 5 AI calls and fewer than half were answered from the cache."""
    try:
        r = conn.execute("SELECT count(*), coalesce(sum(cached), 0) FROM llm_calls WHERE investigation_id=? AND ts>=?",
                         (inv["id"], live.get("analysis_started_at") or "")).fetchone()
    except Exception:
        return True
    return not r or r[0] < 5 or r[1] >= 0.5 * r[0]


def estimate(conn, inv: dict) -> dict | None:
    """Running investigation -> {elapsed_s, remaining_s, finish_at, phase, basis, steps}."""
    stats = _json(inv.get("stats"))
    run = stats.get("run") or {}
    started = _ts(run.get("started_at"))
    if not started or run.get("finished_at") or inv.get("status") not in ("queued", "collecting", "analyzing"):
        return None
    now = datetime.now(timezone.utc)
    progress = float(inv.get("progress") or 0)
    live = run.get("live") or {}
    steps: list[dict] = []

    if inv["status"] in ("queued", "collecting") or not live:
        _, coll_median, _ = _history(conn, inv["id"])
        items_now = conn.execute("SELECT count(*) FROM items WHERE investigation_id=?", (inv["id"],)).fetchone()[0]
        lo, hi = RANGES["collection"]
        frac = max(0.0, min(1.0, (progress - lo) / (hi - lo)))
        elapsed_c = (now - started).total_seconds()
        planned_c = collection_plan(conn, inv) if not coll_median else coll_median
        if frac >= 0.15 and elapsed_c > 10:       # collection reports its share of the work: use its pace
            w = min(1.0, frac * 2)
            rem_c = (1 - w) * _stage_left(planned_c, elapsed_c) + w * elapsed_c * (1 - frac) / frac
        else:
            rem_c = _stage_left(planned_c, elapsed_c)
        items = int(items_now / frac) if frac >= 0.15 else max(items_now, 500)
        p = plan(conn, inv, items)
        rem = rem_c + sum(p["stages"].values())
        phase, basis = "collection", p["basis"]
        steps.append({"key": "collection", "label": LABELS["collection"], "state": "current",
                      "planned_s": round(planned_c), "elapsed_s": round(elapsed_c)})
        steps += [{"key": s, "label": LABELS[s], "state": "upcoming", "planned_s": round(p["stages"][s])} for s in STAGES]
    else:
        items = int(live.get("items") or 0)
        p = live.get("plan") or plan(conn, inv, items)
        if str(p.get("basis", "")).startswith("the previous re-analysis") and not _answers_reused(conn, inv, live):
            # The plan assumed stored AI answers (same data re-analysed within 24 h), but this run's calls are new -
            # e.g. after a code or prompt change. A warm record (claims 20 s) against a cold run (claims 17 min) left
            # the estimate near zero for the whole step. Use the first-run record for what is left.
            cold = plan(conn, inv, items, force_cold=True)
            for s_ in STAGES:
                if p["stages"].get(s_) == 0.0:                # skipped by Re-check / Resume
                    cold["stages"][s_] = 0.0
            p = cold
        planned = dict(p["stages"])
        detail = {**(p.get("detail") or {})}
        done = live.get("timings") or {}
        # (no carry-over of one step's speed to the next: narrative labels are often cached when claim checks are not)
        stage = live.get("stage") or "setup"
        st = _ts(live.get("stage_started_at")) or now
        elapsed_s = (now - st).total_seconds()
        unit = live.get("unit") if (live.get("unit") or {}).get("step") == stage else None
        if unit:
            rem = _unit_left(stage, planned.get(stage, 0.0), unit, detail, now, p.get("unit_priors"), p.get("claims_plan"))
        else:
            rem = _stage_left(planned.get(stage, 0.0), elapsed_s)
        idx = STAGES.index(stage) if stage in STAGES else 0
        rem += sum(planned.get(s, 0.0) for s in STAGES[idx + 1:])
        for k, s in enumerate(STAGES):
            if k < idx:
                steps.append({"key": s, "label": LABELS[s], "state": "done", "actual_s": done.get(s)})
            elif k == idx:
                cur = {"key": s, "label": LABELS[s], "state": "current", "planned_s": round(planned.get(s, 0)),
                       "elapsed_s": round(elapsed_s), "left_s": round(rem - sum(planned.get(x, 0.0) for x in STAGES[idx + 1:]))}
                if unit:
                    cur["unit"] = {"phase": unit["phase"], "done": unit.get("done"), "total": unit.get("total")}
                steps.append(cur)
            else:
                steps.append({"key": s, "label": LABELS[s], "state": "upcoming", "planned_s": round(planned.get(s, 0))})
        phase, basis = stage, p["basis"]
    rem = max(0.0, rem)
    return {"elapsed_s": round((now - started).total_seconds()), "remaining_s": round(rem),
            "finish_at": (now + timedelta(seconds=rem)).isoformat().replace("+00:00", "Z"), "phase": phase,
            "basis": basis, "steps": steps}
