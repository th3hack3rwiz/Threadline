"""Investigation lifecycle: collect (live or synthetic) -> analyse. Runs in a background thread."""
from __future__ import annotations

import json
import threading
import time
import traceback
from collections import Counter

from .analysis import claims, coordination, narratives, propagation, quality
from .analysis.corpus import Corpus
from .config import settings
from .db import connect, dumps, log, one, rows, set_progress, utcnow
from .llm import LLMGateway
from .store import clear_analysis

_running: dict[int, threading.Thread] = {}
_lock = threading.Lock()


def ground_truth_path(inv_id: int):
    return settings.data_dir / f"ground_truth_{inv_id}.json"


def active_elsewhere(conn, inv_id: int, minutes: int = 15) -> bool:
    """A run started by another process (e.g. a maintenance script) that is still reporting progress."""
    r = one(conn, "SELECT status, updated_at FROM investigations WHERE id=?", (inv_id,))
    if not r or r["status"] not in ("queued", "collecting", "analyzing") or not r["updated_at"]:
        return False
    from datetime import datetime, timedelta, timezone
    try:
        t = datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
    except ValueError:
        return False
    return datetime.now(timezone.utc) - t < timedelta(minutes=minutes)


def is_running(inv_id: int) -> bool:
    t = _running.get(inv_id)
    return bool(t and t.is_alive())


def start(inv_id: int, collect: bool = True, note: str | None = None, resume: bool = False,
          recheck: bool = False) -> bool:
    with _lock:
        if is_running(inv_id):
            return False
        t = threading.Thread(target=_run, args=(inv_id, collect, note, resume, recheck), daemon=True,
                             name=f"investigation-{inv_id}")
        _running[inv_id] = t
        t.start()
        return True


def _topic_desc(topic: dict) -> str:
    parts = [", ".join(topic.get(k, [])) for k in ("keywords", "entities") if topic.get(k)]
    if topic.get("hashtags"):
        parts.append(" ".join("#" + h.lstrip("#") for h in topic["hashtags"]))
    return "; ".join(p for p in parts if p)


RESUMABLE = {"coordination": ["narratives", "claims"], "propagation": ["narratives", "claims"],
             "claims": ["narratives"]}


def resume_point(conn, inv_id: int) -> dict | None:
    """A failed analysis can continue from the step that failed when the steps before it stored their results:
    narratives (and claims) are kept and only the remaining steps run. None if there is nothing to resume."""
    inv = one(conn, "SELECT status, stats FROM investigations WHERE id=?", (inv_id,))
    if not inv or inv["status"] != "failed":
        return None
    stats = inv["stats"] if isinstance(inv["stats"], dict) else json.loads(inv["stats"] or "{}")
    live = (stats.get("run") or {}).get("live") or {}
    count = lambda t: conn.execute(f"SELECT count(*) FROM {t} WHERE investigation_id=?", (inv_id,)).fetchone()[0]
    if not count("narratives"):
        return None
    stage = live.get("stage")
    if stage not in RESUMABLE:     # older runs did not keep the step that failed: infer it from what was stored
        stage = "coordination" if count("claims") else "claims"
    skip = RESUMABLE[stage]
    if "claims" in skip and not count("claims"):
        stage, skip = "claims", ["narratives"]
    return {"from": stage, "skip": skip, "live": live}


def recheck_point(conn, inv_id: int) -> dict | None:
    """Re-check claims: keep the stored narratives (and their AI titles) and redo claims, evidence and verdicts.
    Coordination and propagation do not use claims: their stored results are kept when the previous run finished
    them. For a finished or failed analysis that has narratives."""
    inv = one(conn, "SELECT status FROM investigations WHERE id=?", (inv_id,))
    if not inv or inv["status"] not in ("completed", "failed"):
        return None
    if not conn.execute("SELECT count(*) FROM narratives WHERE investigation_id=?", (inv_id,)).fetchone()[0]:
        return None
    meta = json.loads(conn.execute("SELECT analysis_meta FROM investigations WHERE id=?", (inv_id,)).fetchone()[0]
                      or "{}")
    skip = ["narratives"] + [k for k in ("coordination", "propagation") if meta.get(k) is not None]
    return {"from": "claims", "skip": skip, "live": {}, "recheck": True}


def log_start(conn, inv_id: int) -> int:
    """Where the log shown in the app begins for a new run. It starts afresh only after a run that completed with
    no errors; after a failed, interrupted or error-reporting run it keeps everything since that run began, so the
    history of a problem stays visible until a clean run replaces it."""
    new = conn.execute("SELECT coalesce(max(id), 0) FROM collection_log").fetchone()[0]
    r = one(conn, "SELECT status, json_extract(stats, '$.run.log_from') AS f FROM investigations WHERE id=?", (inv_id,))
    if not r or r["f"] is None:
        return new
    errors = conn.execute("SELECT count(*) FROM collection_log WHERE investigation_id=? AND id>? AND level='error'",
                          (inv_id, r["f"])).fetchone()[0]
    return new if (r["status"] == "completed" and not errors) else int(r["f"])


def _run(inv_id: int, collect: bool, note: str | None = None, resume: bool = False, recheck: bool = False) -> None:
    conn = connect()
    t0 = time.time()
    # read before the new run replaces the old run's state
    rp = resume_point(conn, inv_id) if resume else (recheck_point(conn, inv_id) if recheck else None)
    log_from = log_start(conn, inv_id)
    run = {"started_at": utcnow(), "kind": "collection + analysis" if collect else "re-analysis", "log_from": log_from}
    _set_run(conn, inv_id, run)
    try:
        inv = one(conn, "SELECT * FROM investigations WHERE id=?", (inv_id,))
        if note:
            log(conn, inv_id, note)
        plats = ", ".join(p.title() for p in json.loads(inv["platforms"]) if p) if isinstance(inv["platforms"], str)             else ", ".join(p.title() for p in inv["platforms"])
        if rp and rp.get("recheck"):
            run["kind"] = "claims re-check"
            _set_run(conn, inv_id, run)
            log(conn, inv_id, "Started: re-check of claims - the stored narratives"
                              + (", coordination and spread" if "coordination" in rp["skip"] else "")
                              + " are kept; claims, evidence and verdicts are made again (stored text vectors are "
                              "reused).")
        elif rp:
            run["kind"] = "resumed analysis"
            _set_run(conn, inv_id, run)
            log(conn, inv_id, f"Resumed: the {' and '.join(rp['skip'])} of the failed run are kept; continuing from "
                              f"the {rp['from']} step (the text index is rebuilt first).")
        else:
            log(conn, inv_id, (f"Started: collect {plats} for {inv['start_date']} to {inv['end_date']}, then analyse"
                               if collect else "Started: re-analysis of the stored records (nothing is collected)"))
        if collect and not rp:
            _collect(conn, inv)
            run["collection_s"] = round(time.time() - t0)
        analyse(conn, inv_id, resume=rp)
    except Exception as e:  # report, never crash the server
        log(conn, inv_id, f"Failed: {e}", "error")
        log(conn, inv_id, traceback.format_exc()[-1500:], "debug")
        set_progress(conn, inv_id, status="failed", stage="failed", error=str(e)[:500])
    finally:
        run.update(finished_at=utcnow(), elapsed_s=round(time.time() - t0))
        prev = one(conn, "SELECT json_extract(stats, '$.run.live') AS l FROM investigations WHERE id=?", (inv_id,))
        if prev and prev["l"]:       # keep the step reached (and its results' summaries) so a failed run can resume
            run["live"] = json.loads(prev["l"])
        if "collection_s" in run:
            run["analysis_s"] = run["elapsed_s"] - run["collection_s"]
        _set_run(conn, inv_id, run)
        conn.close()


def _set_run(conn, inv_id: int, run: dict) -> None:
    """Timing of the latest run (shown as elapsed time on the Home page)."""
    conn.execute("UPDATE investigations SET stats=json_set(stats, '$.run', json(?)) WHERE id=?", (dumps(run), inv_id))
    conn.commit()


def _live(conn, inv_id: int, live: dict) -> None:
    """Live analysis state for the elapsed / remaining-time display: current stage, its start, finished stages."""
    conn.execute("UPDATE investigations SET stats=json_set(coalesce(stats, '{}'), '$.run.live', json(?)) WHERE id=?",
                 (dumps(live), inv_id))
    conn.commit()


def _collect(conn, inv: dict) -> None:
    inv_id = inv["id"]
    set_progress(conn, inv_id, status="collecting", stage="Collecting", progress=0.02)
    if inv["mode"] == "demo":
        from .demo.generator import build_demo
        log(conn, inv_id, "Demonstration mode: generating the deterministic SYNTHETIC dataset (no network access).")
        gt = build_demo(conn, inv_id)
        ground_truth_path(inv_id).write_text(json.dumps(gt, ensure_ascii=False, indent=1), encoding="utf-8")
        log(conn, inv_id, f"Synthetic dataset ready: {len(gt['narrative_labels'])} records.")
        set_progress(conn, inv_id, progress=0.45)
        return
    # YouTube first: its video titles tell the Telegram collector which kinds of channels cover the topic
    platforms = sorted(inv["platforms"], key=lambda p: 0 if p == "youtube" else 1)
    stats = {}
    share = 0.45 / max(1, len(platforms))
    for n, p in enumerate(platforms):
        base = 0.02 + n * share

        def prog(frac: float, msg: str, base=base) -> None:
            set_progress(conn, inv_id, stage=msg, progress=round(base + share * min(1.0, frac), 3))

        try:
            if p == "youtube":
                if not settings.youtube_configured:
                    raise RuntimeError("YOUTUBE_API_KEY is not set in .env")
                from .collectors.youtube import YouTubeCollector
                stats[p] = YouTubeCollector(conn, inv, prog).run()
            elif p == "telegram":
                from .collectors.telegram import TelegramCollector
                stats[p] = TelegramCollector(conn, inv, prog).run()
            log(conn, inv_id, f"{p}: collection finished {stats[p]}", platform=p)
        except Exception as e:
            stats[p] = {"error": str(e)[:300]}
            log(conn, inv_id, f"{p}: collection failed - {e}", "error", p)
        conn.commit()
    # mark analyst-designated reference sources
    for ref in (inv.get("options") or {}).get("reference_sources", []):
        r = ref.strip().lstrip("@").split("t.me/")[-1].split("/")[0].lower()
        if r:
            n = conn.execute("UPDATE accounts SET is_reference=1 WHERE investigation_id=? AND "
                             "(lower(handle)=? OR lower(handle)=? OR lower(external_id)=? OR lower(display_name)=?)",
                             (inv_id, r, "@" + r, r, ref.strip().lower())).rowcount
            log(conn, inv_id, f"Reference source '{ref}': {'matched' if n else 'not found in collected data'}")
    conn.execute("UPDATE investigations SET stats=json_set(?, '$.run', json(coalesce(json_extract(stats, '$.run'), '{}'))) "
                 "WHERE id=?", (dumps({"collection": stats}), inv_id))
    conn.commit()


def _claims_meta_from_rows(conn, inv_id: int) -> dict:
    """Summary of stored claims when the failed run did not keep its own (runs before resume support)."""
    ids = [r["narrative_id"] for r in rows(conn, "SELECT DISTINCT narrative_id FROM claims WHERE investigation_id=? "
                                                 "AND narrative_id IS NOT NULL ORDER BY narrative_id", (inv_id,))]
    total = conn.execute("SELECT count(*) FROM narratives WHERE investigation_id=?", (inv_id,)).fetchone()[0]
    items = lambda where, args=(): conn.execute(
        f"SELECT coalesce(sum(size), 0) FROM narratives WHERE investigation_id=? {where}",
        (inv_id, *args)).fetchone()[0]
    all_items = items("") or 1
    marks = ",".join("?" * len(ids)) or "NULL"
    n_claims = conn.execute("SELECT count(*) FROM claims WHERE investigation_id=?", (inv_id,)).fetchone()[0]
    return {"claims": n_claims, "selection": {
        "narratives_total": total, "narratives_checked": len(ids), "narrative_ids": ids,
        "items_share_checked": round(items(f"AND id IN ({marks})", ids) / all_items, 3),
        "claims_found": n_claims, "rebuilt_from_stored_claims": True}}


def analyse(conn, inv_id: int, resume: dict | None = None) -> dict:
    inv = one(conn, "SELECT * FROM investigations WHERE id=?", (inv_id,))
    from .investigations import normalize_topic
    inv["topic"] = normalize_topic(inv["topic"])
    set_progress(conn, inv_id, status="analyzing", stage="Preparing analysis", progress=0.5)
    skip = set((resume or {}).get("skip") or [])
    prev_live = (resume or {}).get("live") or {}
    if skip:          # keep the stored narratives (and claims); clear only what is recomputed
        kept_tables = (("propagation_edges", "spikes") if "propagation" in skip else ()) \
            + (("coord_pairs", "coord_clusters") if "coordination" in skip else ())
        for t in ("propagation_edges", "spikes", "coord_pairs", "coord_clusters") + (() if "claims" in skip else ("claims",)):
            if t not in kept_tables:
                conn.execute(f"DELETE FROM {t} WHERE investigation_id=?", (inv_id,))
    else:
        clear_analysis(conn, inv_id)
    conn.commit()
    use_llm = (inv.get("options") or {}).get("use_llm", True)
    n_items = conn.execute("SELECT count(*) FROM items WHERE investigation_id=?", (inv_id,)).fetchone()[0]
    from . import eta
    live = {"analysis_started_at": utcnow(), "items": n_items, "stage": "setup", "stage_started_at": utcnow(),
            "timings": {}, "plan": eta.plan(conn, inv, n_items)}      # fixed once: a stable countdown
    for s_ in skip:
        live["plan"]["stages"][s_] = 0.0
    t_setup = time.perf_counter()
    _live(conn, inv_id, live)
    llm = LLMGateway(inv_id, allow_llm=use_llm, conn=conn)
    st = llm.status(refresh=True)
    timings, warnings = {}, []
    if not use_llm:
        warnings.append("AI disabled for this investigation: deterministic analysis only.")
    elif st["provider"] is None:
        warnings.append("No AI model available (NVIDIA_API_KEY not set): deterministic analysis used.")
    if use_llm and not st["embeddings_available"]:
        warnings.append("Embedding model unavailable: TF-IDF similarity used (no cross-language matching).")

    detail: dict[str, dict] = {}       # "claims.evidence" -> {"s": seconds, "units": n}: per-unit costs for the ETA

    def stage(name: str, lo: float, hi: float, key: str):
        cur: dict = {}

        def close(now: float) -> None:
            if cur:
                total_s = now - cur["t"]
                d = {"s": round(total_s, 2), "units": cur["total"]}
                marks = cur.get("marks") or []
                if cur["total"] >= 5 and total_s > 0 and marks:
                    # share of the phase's time spent when 10 %, 20 % ... 100 % of its units were done
                    d["profile"] = [round(min(1.0, next((t for u, t in marks if u >= cur["total"] * q / 10), total_s)
                                              / total_s), 3) for q in range(1, 11)]
                detail[f"{key}.{cur['phase']}"] = d

        def prog(frac: float, msg: str, unit: tuple | None = None) -> None:
            set_progress(conn, inv_id, stage=f"{name}: {msg}", progress=round(lo + (hi - lo) * frac, 3))
            if unit is None:
                return
            phase, done, total = unit
            now = time.perf_counter()
            if cur.get("phase") != phase:
                close(now)
                cur.clear()
                cur.update(phase=phase, t=now, started_at=utcnow(), marks=[])
            cur.update(done=done, total=total)
            cur["marks"].append((done, now - cur["t"]))
            live["unit"] = {"step": key, "phase": phase, "done": done, "total": total, "started_at": cur["started_at"]}
            live["detail"] = dict(detail)
            _live(conn, inv_id, live)
        prog.close = lambda: close(time.perf_counter())       # type: ignore[attr-defined]
        return prog

    timings["setup"] = round(time.perf_counter() - t_setup, 2)
    live.update(stage="vectorise", stage_started_at=utcnow(), timings=dict(timings))
    _live(conn, inv_id, live)
    t = time.perf_counter()
    set_progress(conn, inv_id, stage="Vectorising content", progress=0.52)
    corpus = Corpus.load(conn, inv, llm if use_llm else None)
    timings["vectorise"] = round(time.perf_counter() - t, 2)
    topic = _topic_desc(inv["topic"])

    live.update(stage="spam_filter", stage_started_at=utcnow(), timings=dict(timings))
    _live(conn, inv_id, live)
    t = time.perf_counter()
    set_progress(conn, inv_id, stage="Filtering spam and hashtag hijacking", progress=0.54)
    qmeta = quality.run(conn, corpus, llm if use_llm else None, topic, keep_off_topic="narratives" in skip)
    timings["spam_filter"] = round(time.perf_counter() - t, 2)

    live.update(stage="narratives", stage_started_at=utcnow(), timings=dict(timings))
    _live(conn, inv_id, live)
    t = time.perf_counter()
    if "narratives" in skip:
        prev_meta = json.loads(inv.get("analysis_meta") or "{}") if isinstance(inv.get("analysis_meta"), (str, type(None)))             else (inv.get("analysis_meta") or {})
        nmeta = prev_live.get("meta_narratives") or (
            prev_meta.get("narratives") if (prev_meta.get("narratives") or {}).get("clusters") else None) or {
            "clusters": conn.execute("SELECT count(*) FROM narratives WHERE investigation_id=?", (inv_id,)).fetchone()[0]}
        nmeta["kept_from_previous_run" if (resume or {}).get("recheck") else "kept_from_failed_run"] = True
        timings["narratives"] = (prev_live.get("timings") or {}).get("narratives", 0.0)
    else:
        prog = stage("Narratives", 0.55, 0.7, "narratives")
        nmeta = narratives.run(conn, corpus, llm if use_llm else None, topic, prog)
        prog.close()
        timings["narratives"] = round(time.perf_counter() - t, 2)
    live["meta_narratives"] = nmeta
    live.update(stage="claims", stage_started_at=utcnow(), timings=dict(timings), unit=None)
    _live(conn, inv_id, live)
    t = time.perf_counter()
    if "claims" in skip:
        cmeta = prev_live.get("meta_claims") or _claims_meta_from_rows(conn, inv_id)
        cmeta["kept_from_failed_run"] = True
        timings["claims"] = (prev_live.get("timings") or {}).get("claims", 0.0)
    else:
        prog = stage("Claims", 0.7, 0.9, "claims")
        cmeta = claims.run(conn, corpus, llm if use_llm else None, prog)
        prog.close()
        timings["claims"] = round(time.perf_counter() - t, 2)
    live["meta_claims"] = cmeta
    live.update(stage="coordination", stage_started_at=utcnow(), timings=dict(timings), unit=None)
    _live(conn, inv_id, live)
    t = time.perf_counter()
    set_progress(conn, inv_id, stage="Coordination analysis", progress=0.92)
    prev_meta_all = inv.get("analysis_meta") if isinstance(inv.get("analysis_meta"), dict) \
        else json.loads(inv.get("analysis_meta") or "{}")
    try:
        if "coordination" in skip:       # re-check: coordination does not use claims - keep the stored result
            cometa = dict(prev_meta_all.get("coordination") or {}, kept_from_previous_run=True)
        else:
            cometa = coordination.run(conn, corpus, (inv.get("options") or {}).get("coordination"))
    except MemoryError as e:
        # a laptop short of memory must not throw away an hour of narratives and claims
        conn.rollback()
        cometa = {"skipped": f"not enough free memory ({str(e)[:120]})"}
        warnings.append("Coordination analysis skipped: not enough free memory on this computer. Close other "
                        "programs and press Re-analyse (AI answers are cached, so it is quick).")
        log(conn, inv_id, warnings[-1], "warning")
    timings["coordination"] = round(time.perf_counter() - t, 2)
    live.update(stage="propagation", stage_started_at=utcnow(), timings=dict(timings))
    _live(conn, inv_id, live)
    t = time.perf_counter()
    set_progress(conn, inv_id, stage="Propagation analysis", progress=0.96)
    pmeta = dict(prev_meta_all.get("propagation") or {}, kept_from_previous_run=True) if "propagation" in skip \
        else propagation.run(conn, corpus)
    timings["propagation"] = round(time.perf_counter() - t, 2)
    warnings += llm.errors
    llm_effective = (llm.successes + llm.cache_hits) > 0
    llm.close()

    calls = rows(conn, "SELECT provider, model, task, cached, ok, latency_ms FROM llm_calls WHERE investigation_id=?",
                 (inv_id,))
    meta = {
        "completed_at": utcnow(),
        "engine": {"llm_provider": st["provider"] if llm_effective else None,
                   "llm_model": (llm.model_name if llm_effective else None),
                   "llm_configured": st["provider"], "llm_successful_calls": llm.successes,
                   "llm_failed_calls": llm.failures, "embedding_model":
                   st["embedding_model"] if corpus.vector_method.startswith("embeddings") else None,
                   "vector_method": corpus.vector_method, "ollama_reachable": st["ollama_reachable"],
                   "judge_model": llm.model_name if llm_effective else None,
                   "judge_provider": st["provider"] if llm_effective else None},
        "spam": qmeta, "narratives": nmeta, "claims": cmeta, "coordination": cometa, "propagation": pmeta,
        "timings_s": timings, "timings_detail": detail, "warnings": warnings,
        "timings_v": {"coordination": eta.COORD_V if "coordination" not in skip else
                      (eta._json(inv.get("analysis_meta")).get("timings_v") or {}).get("coordination", 1)},
        "llm_calls": {"total": len(calls), "cached": sum(c["cached"] for c in calls),
                      "failed": sum(1 for c in calls if not c["ok"]),
                      "by_task": dict(Counter(c["task"] for c in calls))},
    }
    # Keep the step timings of the latest run with cold caches and of the latest with warm caches (AI answers and
    # news searches already cached): a re-analysis soon after a run takes a fraction of the first run's time.
    from . import eta
    this_run = [c for c in rows(conn, "SELECT cached FROM llm_calls WHERE investigation_id=? AND ts>=?",
                                (inv_id, live["analysis_started_at"]))]
    warm = bool(this_run) and sum(c["cached"] for c in this_run) >= 0.5 * len(this_run)
    runs = dict(eta._json(inv.get("analysis_meta")).get("timing_runs") or {})
    rec = {"timings_s": timings, "timings_detail": detail, "items": n_items, "completed_at": meta["completed_at"],
           "ai_workers": settings.nvidia_workers, "units_v": eta.UNITS_V, "coord_v": eta.COORD_V}
    kind = "warm" if warm else "cold"
    if skip:
        # Re-check / Resume: only the steps that ran are measured; the skipped steps keep the earlier record's times
        # (re-checks used to record nothing, so a 105-minute claims step taught the time estimate nothing)
        old = runs.get(kind) or {}
        ran = [s_ for s_ in timings if s_ not in skip]
        rec = {**old, **{k: v for k, v in rec.items() if k not in ("timings_s", "timings_detail")},
               "timings_s": {**(old.get("timings_s") or {}), **{s_: timings[s_] for s_ in ran}},
               "timings_detail": {**{k: v for k, v in (old.get("timings_detail") or {}).items()
                                     if k.split(".")[0] not in ran}, **detail}}
        if "coordination" not in ran:
            rec["coord_v"] = old.get("coord_v", 1)
        if "claims" not in ran:          # ai_workers describes how the claims step ran (the only parallel step)
            rec["ai_workers"] = old.get("ai_workers", 1)
            rec["units_v"] = old.get("units_v", 1)
    runs[kind] = rec
    meta["timing_runs"] = runs
    item_stats = dict(Counter(f"{r['platform']}:{r['item_type']}" for r in
                              rows(conn, "SELECT platform, item_type FROM items WHERE investigation_id=?", (inv_id,))))
    stats = inv.get("stats") or {}
    stats["items"] = item_stats
    conn.execute("UPDATE investigations SET analysis_meta=?, stats=? WHERE id=?", (dumps(meta), dumps(stats), inv_id))
    set_progress(conn, inv_id, status="completed", stage="Completed", progress=1.0)
    conn.execute("UPDATE investigations SET error=NULL WHERE id=?", (inv_id,))   # a resumed run's old failure
    conn.commit()
    log(conn, inv_id, f"Analysis completed in {sum(timings.values()):.1f}s using "
                      f"{st['provider'] or 'deterministic methods'} / {corpus.vector_method}")
    return meta


def recover_interrupted() -> None:
    """On server start, investigations left 'collecting'/'analyzing' by a restart are marked failed."""
    conn = connect()
    try:
        conn.execute("UPDATE investigations SET status='failed', stage='Interrupted by server restart', "
                     "error='Interrupted - use Re-run' WHERE status IN ('collecting','analyzing','queued')")
        conn.commit()
    finally:
        conn.close()
