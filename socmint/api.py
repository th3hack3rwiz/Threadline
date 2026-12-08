"""HTTP API + static dashboard. Binds to 127.0.0.1 by default (see cli.py)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, evaluation, investigations, pipeline, queries, reports
from .collectors.http import purge_old_cache
from .config import ROOT, settings
from .db import connect, one, rows
from .llm import LLMGateway

WEB_DIST = ROOT / "web" / "dist"

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "demo_assets").mkdir(parents=True, exist_ok=True)
    connect().close()
    pipeline.recover_interrupted()
    purge_old_cache(settings.youtube_data_max_age_days)
    yield


app = FastAPI(title="Threadline API", version=__version__, lifespan=_lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


def _conn():
    return connect()


def _inv_or_404(conn, inv_id: int) -> dict:
    inv = queries.investigation(conn, inv_id)
    if not inv:
        raise HTTPException(404, "Investigation not found")
    return inv


# ---------------------------------------------------------------- system
@app.get("/api/system/status")
def system_status():
    llm = LLMGateway()
    st = llm.status(refresh=True)
    llm.close()
    return {"version": __version__, "config": settings.public_status(), "llm": st}


@app.get("/api/system/ai-check")
def ai_check():
    """Sends ONE tiny request to the NVIDIA model to confirm the key and model work."""
    from pydantic import BaseModel

    from . import nvidia

    class Pong(BaseModel):
        ok: bool

    if not nvidia.configured():
        return {"ok": False, "model": settings.nvidia_model, "detail": "NVIDIA_API_KEY is not set in .env"}
    import time as _t
    t0 = _t.perf_counter()
    try:
        r = nvidia.NvidiaJudge(settings.nvidia_model).generate("Reply with JSON.", 'Return {"ok": true}.', Pong,
                                                               max_tokens=64)
        return {"ok": bool(r.ok), "model": settings.nvidia_model,
                "detail": f"{settings.nvidia_model} answered in {_t.perf_counter() - t0:.1f} s"}
    except Exception as e:
        return {"ok": False, "model": settings.nvidia_model, "detail": str(e)[:300]}


@app.get("/api/system/telegram-check")
async def telegram_check():
    """Connects to Telegram to confirm the collector session is authorised (no data collected)."""
    if not settings.telegram_configured:
        return {"ok": False, "detail": "TELEGRAM_API_ID / TELEGRAM_API_HASH not set"}
    from .collectors.telegram import telegram_status
    try:
        res = await asyncio.wait_for(telegram_status(), timeout=25)
        return {"ok": res["authorized"], **res}
    except Exception as e:
        return {"ok": False, "detail": f"{type(e).__name__}: {str(e)[:200]}"}


@app.get("/api/system/youtube-check")
def youtube_check():
    """One cheap call (videos.list = 1 quota unit) to confirm the key works."""
    if not settings.youtube_configured:
        return {"ok": False, "detail": "YOUTUBE_API_KEY not set"}
    import httpx
    try:
        r = httpx.get("https://www.googleapis.com/youtube/v3/videoCategories",
                      params={"part": "id", "regionCode": "AE", "key": settings.youtube_api_key}, timeout=15)
        return {"ok": r.status_code == 200, "status": r.status_code,
                "detail": None if r.status_code == 200 else r.json().get("error", {}).get("message", "")[:200].split("key=")[0]}
    except Exception as e:
        return {"ok": False, "detail": f"{type(e).__name__}"}


@app.get("/api/system/llm-calls")
def llm_calls(investigation_id: int | None = None, limit: int = 200):
    conn = _conn()
    try:
        return queries.llm_calls(conn, investigation_id, limit)
    finally:
        conn.close()


# ---------------------------------------------------------------- investigations
class TopicIn(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    terms: list[str] = Field(default_factory=list)   # the single search box: anything, comma-separated


class InvestigationIn(BaseModel):
    name: str
    topic: TopicIn
    start_date: str
    end_date: str
    platforms: list[str]
    options: dict = Field(default_factory=dict)


@app.get("/api/investigations")
def list_investigations():
    conn = _conn()
    try:
        out = queries.list_investigations(conn)
        for i in out:
            i["running"] = pipeline.is_running(i["id"]) or pipeline.active_elsewhere(conn, i["id"])
        return out
    finally:
        conn.close()


@app.post("/api/investigations", status_code=201)
def create_investigation(body: InvestigationIn):
    try:
        inv_id = investigations.create(name=body.name, topic=body.topic.model_dump(), start_date=body.start_date,
                                       end_date=body.end_date, platforms=body.platforms, mode="live",
                                       options=body.options)
    except investigations.InvalidInput as e:
        raise HTTPException(422, str(e))
    pipeline.start(inv_id)
    return {"id": inv_id}


@app.post("/api/investigations/demo", status_code=201)
def create_demo(use_llm: bool = True):
    inv_id = investigations.create_demo(use_llm=use_llm)
    pipeline.start(inv_id)
    return {"id": inv_id}


@app.get("/api/investigations/{inv_id}")
def get_investigation(inv_id: int):
    conn = _conn()
    try:
        inv = _inv_or_404(conn, inv_id)
        inv["running"] = pipeline.is_running(inv_id) or pipeline.active_elsewhere(conn, inv_id)
        from .queries import run_log
        inv["log"] = run_log(conn, inv_id)
        inv["has_ground_truth"] = pipeline.ground_truth_path(inv_id).exists()
        from . import eta
        inv["eta"] = eta.estimate(conn, inv) if inv["running"] else None
        return inv
    finally:
        conn.close()


@app.post("/api/investigations/{inv_id}/resume")
def resume(inv_id: int):
    """Continue a failed analysis from the step that failed, keeping the narratives and claims already stored."""
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        if pipeline.is_running(inv_id):
            raise HTTPException(409, "Already running")
        rp = pipeline.resume_point(conn, inv_id)
    finally:
        conn.close()
    if not rp:
        raise HTTPException(400, "Nothing to resume: use Re-analyse.")
    pipeline.start(inv_id, collect=False, resume=True)
    return {"ok": True, "from": rp["from"], "kept": rp["skip"]}


@app.post("/api/investigations/{inv_id}/redecide")
def redecide_verdicts(inv_id: int):
    """Re-apply the verdict rules to the stored claims and evidence: no searches, no AI calls (seconds). Use after a
    rule change; a judge change or new evidence needs Re-check claims."""
    from .analysis.redecide import redecide
    from .db import log
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        if pipeline.is_running(inv_id):
            raise HTTPException(409, "Already running")
        res = redecide(conn, inv_id, write=True)
        log(conn, inv_id, f"Re-decided verdicts with the current rules (no searches, no AI): "
                          f"{len(res['changed'])} of {res['claims']} claims changed.")
        return {"ok": True, "claims": res["claims"], "changed": res["changed"]}
    finally:
        conn.close()


@app.post("/api/investigations/{inv_id}/recheck-claims")
def recheck_claims(inv_id: int):
    """Redo claims, evidence and verdicts, keeping the stored narratives (and coordination/spread when present)."""
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        if pipeline.is_running(inv_id):
            raise HTTPException(409, "Already running")
        rp = pipeline.recheck_point(conn, inv_id)
    finally:
        conn.close()
    if not rp:
        raise HTTPException(400, "No narratives to re-check: use Re-analyse.")
    pipeline.start(inv_id, collect=False, recheck=True)
    return {"ok": True}


@app.get("/api/investigations/{inv_id}/resume")
def can_resume(inv_id: int):
    conn = _conn()
    try:
        rp = pipeline.resume_point(conn, inv_id)
    finally:
        conn.close()
    return {"resumable": bool(rp), "from": rp and rp["from"], "kept": rp and rp["skip"]}


@app.post("/api/investigations/{inv_id}/rerun")
def rerun(inv_id: int, collect: bool = False, use_llm: bool | None = None):
    conn = _conn()
    try:
        inv = _inv_or_404(conn, inv_id)
        if pipeline.is_running(inv_id):
            raise HTTPException(409, "Already running")
        if use_llm is not None:
            opts = inv.get("options") or {}
            opts["use_llm"] = use_llm
            from .db import dumps
            conn.execute("UPDATE investigations SET options=? WHERE id=?", (dumps(opts), inv_id))
            conn.commit()
        if collect and inv["mode"] == "demo":
            collect = False  # synthetic data is already complete and deterministic
    finally:
        conn.close()
    pipeline.start(inv_id, collect=collect)
    return {"ok": True}


class DatesIn(BaseModel):
    start_date: str
    end_date: str
    action: Literal["preview", "recollect", "reanalyse"] = "preview"
    timezone: str | None = None          # the browser's IANA time zone: the dates are the user's days


@app.post("/api/investigations/{inv_id}/dates")
def change_dates(inv_id: int, body: DatesIn):
    """Change the date range of an existing investigation. preview -> what changes; recollect -> save, collect the
    new range, analyse; reanalyse -> save and analyse the stored records (only when the range does not widen).
    Records outside a narrowed range are removed only after the user confirmed the preview."""
    if pipeline.is_running(inv_id):
        raise HTTPException(409, "Investigation is running")
    try:
        result = investigations.change_dates(inv_id, body.start_date, body.end_date, apply=False, tz=body.timezone)
        if result is None:
            raise HTTPException(404, "Investigation not found")
        if body.action == "preview":
            return result
        if body.action == "reanalyse" and result["widens"]:
            raise HTTPException(400, "The new range includes days that were never collected: use Re-collect.")
        result = investigations.change_dates(inv_id, body.start_date, body.end_date, apply=True, tz=body.timezone)
    except investigations.InvalidInput as e:
        raise HTTPException(400, str(e))
    pipeline.start(inv_id, collect=body.action == "recollect", note=result["note"])
    return result


@app.delete("/api/investigations/{inv_id}")
def delete_investigation(inv_id: int):
    if pipeline.is_running(inv_id):
        raise HTTPException(409, "Investigation is running")
    if not investigations.delete(inv_id):
        raise HTTPException(404, "Investigation not found")
    pipeline.ground_truth_path(inv_id).unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/investigations/{inv_id}/overview")
def overview(inv_id: int):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        return queries.overview(conn, inv_id)
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/items")
def items(inv_id: int, q: str | None = None, platform: str | None = None, item_type: str | None = None,
          account_id: int | None = None, narrative_id: str | None = None, start: str | None = None,
          end: str | None = None, sort: str = "time_desc", page: int = 1, page_size: int = Query(50, le=2000),
          account_ids: str | None = None, quality: str | None = None):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        acc = [int(x) for x in account_ids.split(",") if x.strip().isdigit()] if account_ids else None
        return queries.search_items(conn, inv_id, q=q, platform=platform, item_type=item_type, account_id=account_id,
                                    narrative_id=narrative_id, start=start, end=end, sort=sort, page=page,
                                    page_size=page_size, account_ids=acc, quality=quality)
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/items/{item_id}")
def item(inv_id: int, item_id: int):
    conn = _conn()
    try:
        it = queries.item_detail(conn, inv_id, item_id)
        if not it:
            raise HTTPException(404, "Item not found")
        return it
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/accounts")
def accounts(inv_id: int, q: str | None = None, platform: str | None = None, limit: int = 200):
    conn = _conn()
    try:
        return queries.accounts_list(conn, inv_id, q, platform, limit)
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/narratives")
def narratives(inv_id: int):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        return queries.narratives_list(conn, inv_id)
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/narratives/{nid}")
def narrative(inv_id: int, nid: int):
    conn = _conn()
    try:
        d = queries.narrative_detail(conn, inv_id, nid)
        if not d:
            raise HTTPException(404, "Narrative not found")
        return d
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/claims")
def claims(inv_id: int, verdict: str | None = None):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        return queries.claims_list(conn, inv_id, verdict)
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/claims/{cid}")
def claim(inv_id: int, cid: int):
    conn = _conn()
    try:
        d = queries.claim_detail(conn, inv_id, cid)
        if not d:
            raise HTTPException(404, "Claim not found")
        return d
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/coordination")
def coordination(inv_id: int):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        return queries.coordination(conn, inv_id)
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/coordination/pair")
def coordination_pair(inv_id: int, a: int, b: int):
    conn = _conn()
    try:
        d = queries.pair_detail(conn, inv_id, a, b)
        if not d:
            raise HTTPException(404, "Pair not found")
        return d
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/propagation")
def propagation(inv_id: int, narrative_id: int | None = None):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        res = queries.propagation(conn, inv_id, narrative_id)
        if res is None:
            raise HTTPException(404, "Narrative not found in this investigation")
        return res
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/evaluation")
def evaluation_view(inv_id: int):
    conn = _conn()
    try:
        _inv_or_404(conn, inv_id)
        res = evaluation.evaluate(conn, inv_id)
        if res is None:
            raise HTTPException(404, "No ground truth for this investigation (only synthetic demo runs have one)")
        return res
    finally:
        conn.close()


# ---------------------------------------------------------------- exports
def _fname(inv: dict, ext: str, scope: str = "full") -> str:
    tag = "SYNTHETIC-" if inv["mode"] == "demo" else ""
    return f"{tag}threadline-inv{inv['id']}-{scope.replace(':', '-')}.{ext}"


@app.get("/api/investigations/{inv_id}/export.json")
def export_json(inv_id: int, scope: str = "full", include_raw: bool = False):
    conn = _conn()
    try:
        inv = _inv_or_404(conn, inv_id)
        try:
            data = reports.export_json(conn, inv_id, scope, include_raw)
        except reports.ScopeError as e:
            raise HTTPException(400, str(e))
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{_fname(inv, "json", scope)}"'})
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/export.csv")
def export_csv(inv_id: int, table: str = "items"):
    conn = _conn()
    try:
        inv = _inv_or_404(conn, inv_id)
        try:
            data = reports.export_csv(conn, inv_id, table)
        except reports.ScopeError as e:
            raise HTTPException(400, str(e))
        return Response(data, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{_fname(inv, "csv", table)}"'})
    finally:
        conn.close()


@app.get("/api/investigations/{inv_id}/report.html")
def report(inv_id: int, scope: str = "full", download: bool = False):
    conn = _conn()
    try:
        inv = _inv_or_404(conn, inv_id)
        try:
            html = reports.html_report(conn, inv_id, scope)
        except reports.ScopeError as e:
            raise HTTPException(400, str(e))
        headers = {"Content-Disposition": f'attachment; filename="{_fname(inv, "html", scope)}"'} if download else {}
        return HTMLResponse(html, headers=headers)
    finally:
        conn.close()


# ---------------------------------------------------------------- static
class _DemoAssets(StaticFiles):
    pass


app.mount("/demo-assets", _DemoAssets(directory=str(settings.data_dir / "demo_assets"), check_dir=False),
          name="demo-assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    f = (WEB_DIST / path).resolve()
    if path and f.is_file() and WEB_DIST.resolve() in f.parents:
        # hashed bundles (assets/index-<hash>.js) never change; everything else must be revalidated
        immutable = path.startswith("assets/")
        return FileResponse(f, headers={"Cache-Control": "public, max-age=31536000, immutable" if immutable
                                        else "no-cache"})
    index = WEB_DIST / "index.html"
    if index.exists():
        # never serve a cached index.html after a UI rebuild: it would point to bundles that no longer exist
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return HTMLResponse("<h1>Threadline API is running</h1><p>The dashboard has not been built yet. Run "
                        "<code>python setup.py</code> or double-click <code>Install Threadline.cmd</code> "
                        "(or <code>npm --prefix web run build</code>).</p>"
                        "<p><a href='/docs'>API documentation</a></p>")
