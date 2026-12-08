import { createContext, ReactNode, useContext, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate, useParams } from "react-router-dom";
import { api, DatesChange, exportUrls, Investigation } from "../api";
import { EvidenceProvider } from "./Evidence";
import { ErrorBox, InfoTip, Loading, Modal, PlatformBadge, Progress, TZ, TZ_LABEL, fmtTime } from "./ui";
import { RunClockInline } from "./RunClock";

/** Brand mark: three threads converging on a single origin point. */
export function ThreadMark({ size = 28 }: { size?: number }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size}>
      <rect width="32" height="32" rx="8" fill="#ffffff" fillOpacity="0.08" />
      <path d="M4 9 C 12 9, 14 16, 22 16" fill="none" stroke="#ffffff" strokeWidth="2" strokeLinecap="round" opacity="0.55" />
      <path d="M4 16 L 22 16" fill="none" stroke="#ffffff" strokeWidth="2" strokeLinecap="round" opacity="0.8" />
      <path d="M4 23 C 12 23, 14 16, 22 16" fill="none" stroke="#ffffff" strokeWidth="2" strokeLinecap="round" opacity="0.55" />
      <circle cx="24" cy="16" r="4" fill="#e40e53" />
    </svg>
  );
}

const InvCtx = createContext<{ inv: Investigation; refresh: () => void; version: number } | null>(null);
export function useInv() {
  const c = useContext(InvCtx);
  if (!c) throw new Error("useInv outside investigation");
  return c;
}

const NAV = [
  { to: "overview", label: "Investigation Overview", icon: "▦", info: "nav.overview" },
  { to: "content", label: "Content Explorer", icon: "☰", info: "nav.content" },
  { to: "narratives", label: "Narrative Intelligence", icon: "◆", info: "nav.narratives" },
  { to: "claims", label: "Misinformation Analysis", icon: "⚑", info: "nav.claims" },
  { to: "coordination", label: "Coordination Analysis", icon: "⌘", info: "nav.coordination" },
  { to: "propagation", label: "Origin & Propagation", icon: "➚", info: "nav.propagation" },
];

export function Shell({ children }: { children?: ReactNode }) {
  const { id } = useParams();
  return (
    <div className="shell">
      <aside className="sidebar">
        <Link to="/" className="brand">
          <span className="logo" aria-hidden><ThreadMark size={30} /></span>
          <span><b>Thread<i>line</i></b><small>Narrative & influence intelligence</small></span>
        </Link>
        <nav>
          <NavLink to="/" end className="nav-top">⌂ Home<InfoTip k="nav.home" /></NavLink>
          {id && <div className="nav-group">Investigation #{id}</div>}
          {id && NAV.map((n) => (
            <NavLink key={n.to} to={`/inv/${id}/${n.to}`}><span className="ni">{n.icon}</span>{n.label}<InfoTip k={n.info} /></NavLink>
          ))}
          <div className="nav-group">Platform</div>
          <NavLink to={id ? `/inv/${id}/walkthrough` : "/walkthrough"}><span className="ni">⚙</span>Technical Walkthrough<InfoTip k="nav.walkthrough" /></NavLink>
        </nav>
        <div className="sidebar-foot">Times shown in your time zone: {TZ_LABEL}<InfoTip k="tz" /></div>
      </aside>
      <main className="main">{children ?? <Outlet />}</main>
    </div>
  );
}

export function InvestigationLayout() {
  const { id } = useParams();
  const invId = Number(id);
  const [inv, setInv] = useState<Investigation | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const prevStatus = useRef<string | null>(null);

  const load = () => api.get(invId).then((i) => {
    setInv(i);
    if (prevStatus.current && prevStatus.current !== "completed" && i.status === "completed") setVersion((v) => v + 1);
    prevStatus.current = i.status;
  }).catch(setErr);

  useEffect(() => { prevStatus.current = null; setInv(null); load(); }, [invId]); // eslint-disable-line
  useEffect(() => {
    if (!inv || !(inv.running || ["queued", "collecting", "analyzing"].includes(inv.status))) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [inv?.status, inv?.running]); // eslint-disable-line

  if (err) return <Shell><div className="page"><ErrorBox error={err} /></div></Shell>;
  if (!inv) return <Shell><div className="page"><Loading /></div></Shell>;
  return (
    <InvCtx.Provider value={{ inv, refresh: load, version }}>
      <EvidenceProvider invId={invId}>
        <Shell>
          {inv.mode === "demo" && (
            <div className="synthetic-banner">SYNTHETIC DEMONSTRATION DATA — the organisation, event, accounts, posts, metrics and fact-checks are fictional.</div>
          )}
          <InvHeader />
          <div className="page"><Outlet /></div>
        </Shell>
      </EvidenceProvider>
    </InvCtx.Provider>
  );
}

function InvHeader() {
  const { inv, refresh } = useInv();
  const nav = useNavigate();
  const running = inv.running || ["queued", "collecting", "analyzing"].includes(inv.status);
  const engine = inv.analysis_meta?.engine;
  const [resumable, setResumable] = useState<{ from: string | null; kept: string[] | null } | null>(null);
  useEffect(() => {
    setResumable(null);
    if (inv.status !== "failed" || running) return;
    api.canResume(inv.id).then((r) => setResumable(r.resumable ? r : null)).catch(() => setResumable(null));
  }, [inv.id, inv.status, running]);
  return (
    <header className="inv-header">
      <div className="inv-title">
        <h1 dir="auto">{inv.name}</h1>
        <div className="inv-sub">
          {[...inv.topic.keywords, ...inv.topic.entities].join(", ")}
          {inv.topic.hashtags.length > 0 && <> · {inv.topic.hashtags.map((h) => `#${h.replace(/^#/, "")}`).join(" ")}</>}<InfoTip k="hdr.topic" />
          <span className="sep">|</span>{inv.start_date} → {inv.end_date}<InfoTip k="hdr.window" />
          <span className="sep">|</span>{inv.platforms.map((p) => <PlatformBadge key={p} p={p} />)}
          {engine && <><span className="sep">|</span><span title="Analysis engine">{engine.llm_provider ? `AI: ${String(engine.llm_model).replace(/^nvidia\//, "NVIDIA ")}` : "Deterministic analysis"} · {String(engine.vector_method).split(":")[0] === "embeddings" ? `embeddings: ${engine.embedding_model}` : "TF-IDF similarity"}</span><InfoTip k="hdr.engine" /></>}
        </div>
      </div>
      <div className="inv-actions">
        {running ? (
          <div className="run-state"><span className="spinner" /> <span>{inv.stage ?? inv.status}</span><Progress value={inv.progress} /><RunClockInline inv={inv} /><InfoTip k="run.left" /></div>
        ) : inv.status === "failed" ? (
          <span className="pill tone-critical" title={inv.error ?? ""}>✕ Failed: {inv.error?.slice(0, 80)}</span>
        ) : (
          <span className="muted small">Completed {fmtTime(inv.updated_at)}<InfoTip k="hdr.status" /></span>
        )}
        {!running && resumable && <button className="btn" onClick={async () => { await api.resume(inv.id); refresh(); }} title={`Continue from the ${resumable.from} step, keeping the ${(resumable.kept ?? []).join(" and ")} already made`}>▶ Resume</button>}
        {!running && resumable && <InfoTip k="hdr.resume" />}
        {!running && <button className="btn ghost" onClick={async () => { await api.rerun(inv.id, {}); refresh(); }} title="Re-run the analysis on the stored records">↻ Re-analyse</button>}
        {!running && <InfoTip k="hdr.reanalyse" />}
        {!running && inv.mode === "live" && <button className="btn ghost" onClick={async () => { await api.recheckClaims(inv.id); refresh(); }} title="Keep the narratives; redo claims, evidence and verdicts">⚖ Re-check claims</button>}
        {!running && inv.mode === "live" && <InfoTip k="hdr.recheck" />}
        {!running && inv.mode === "live" && <button className="btn ghost" onClick={async () => {
          const r = await api.redecide(inv.id);
          alert(`Verdict rules re-applied (no searches, no AI): ${r.changed.length} of ${r.claims} claims changed.`);
          refresh();
        }} title="Re-apply the verdict rules to the stored evidence - seconds, no searches, no AI">⟳ Re-decide verdicts</button>}
        {!running && inv.mode === "live" && <InfoTip k="hdr.redecide" />}
        {!running && inv.mode === "live" && <button className="btn ghost" onClick={async () => { await api.rerun(inv.id, { collect: true }); refresh(); }} title="Collect again from the platforms, then analyse">⟳ Re-collect</button>}
        {!running && inv.mode === "live" && <InfoTip k="hdr.recollect" />}
        {!running && inv.mode === "live" && <DatesButton />}
        <ExportMenu invId={inv.id} /><InfoTip k="hdr.export" />
        <button className="btn ghost" onClick={() => nav("/")}>All investigations</button>
      </div>
    </header>
  );
}

export function ExportMenu({ invId, scope, label = "Export" }: { invId: number; scope?: string; label?: string }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const u = exportUrls(invId);
  const s = scope ?? "full";
  // close on a click outside the menu (not on mouse-leave: the ⓘ explanations open outside it)
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => {
      const t = e.target as HTMLElement;
      if (!wrap.current?.contains(t) && !t.closest?.(".info-pop")) setOpen(false);
    };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  return (
    <div className="menu-wrap" ref={wrap}>
      <button className="btn" onClick={() => setOpen((o) => !o)}>⇩ {label}</button>
      {open && (
        <div className="menu">
          <a href={u.report(s)} target="_blank" rel="noreferrer">HTML intelligence report (view)<InfoTip k="export.html" /></a>
          <a href={u.report(s, true)}>HTML intelligence report (download)</a>
          <a href={u.json(s)}>JSON {scope ? "(this finding)" : "(complete investigation)"}<InfoTip k="export.json" /></a>
          {!scope && <>
            <div className="menu-sep">CSV tables<InfoTip k="export.csv" /></div>
            {["items", "accounts", "narratives", "claims", "coordination_pairs", "coordination_clusters", "propagation"].map((t) => (
              <a key={t} href={u.csv(t)}>{t.replace("_", " ")}.csv</a>))}
          </>}
        </div>
      )}
    </div>
  );
}

/** Change the date range of this investigation, see what it means, then re-collect or re-analyse. */
/** An older server process (started before this feature) answers 405/404: say so plainly. */
function datesError(e: any): string {
  const m = String(e?.message ?? e);
  return /Method Not Allowed|Not Found/i.test(m)
    ? "Threadline needs a restart to use this: close the Threadline window and open the shortcut again (the running server was started before this feature was added)."
    : m;
}

function DatesButton() {
  const { inv, refresh } = useInv();
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState(inv.start_date);
  const [end, setEnd] = useState(inv.end_date);
  const [prev, setPrev] = useState<DatesChange | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (open) { setStart(inv.start_date); setEnd(inv.end_date); } }, [open]); // eslint-disable-line
  useEffect(() => {
    if (!open) return;
    setErr(null); setPrev(null);
    if (!start || !end) return;
    const t = setTimeout(() => api.changeDates(inv.id, { start_date: start, end_date: end, action: "preview", timezone: TZ })
      .then(setPrev).catch((e) => setErr(datesError(e))), 250);
    return () => clearTimeout(t);
  }, [open, start, end]); // eslint-disable-line
  const go = async (action: "recollect" | "reanalyse") => {
    setBusy(true); setErr(null);
    try { await api.changeDates(inv.id, { start_date: start, end_date: end, action, timezone: TZ }); setOpen(false); refresh(); }
    catch (e: any) { setErr(datesError(e)); } finally { setBusy(false); }
  };
  const now = new Date(); const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;     // local day
  return (
    <>
      <button className="btn ghost" onClick={() => setOpen(true)} title="Change the date range, then collect or analyse again">📅 Change dates</button>
      <InfoTip k="hdr.dates" />
      {open && <Modal open onClose={() => setOpen(false)} title={<>Change the date range<InfoTip k="hdr.dates" /></>}>
        <div className="dates-form">
          <label>From<input type="date" value={start} max={end || today} onChange={(e) => setStart(e.target.value)} /></label>
          <label>To<input type="date" value={end} min={start} max={today} onChange={(e) => setEnd(e.target.value)} /></label>
        </div>
        <div className="small muted">Currently {inv.start_date} → {inv.end_date}. Dates are whole days in your time zone ({TZ_LABEL}).</div>
        {err && <div className="error-box mt">{err}</div>}
        {prev && prev.changed && <div className="dates-impact">
          {prev.widens
            ? <p>The new range includes days that were never collected. <b>Re-collect</b> searches Telegram and YouTube for the whole new range, then analyses everything again.</p>
            : <p>The new range is inside the collected one, so <b>Re-analyse</b> is enough: nothing new needs collecting.</p>}
          {prev.outside > 0
            ? <p className="warn-note">{prev.outside.toLocaleString()} of {prev.total.toLocaleString()} stored records ({prev.outside_top.toLocaleString()} posts/videos and their comments and replies) are outside the new range and will be <b>removed from this investigation</b>. Comments count by the date of the video they belong to.</p>
            : <p className="muted small">No stored records fall outside the new range.</p>}
        </div>}
        {prev && !prev.changed && <div className="muted small mt">Pick a different start or end date.</div>}
        <div className="row-line mt">
          <button className="btn primary" disabled={busy || !prev?.changed} onClick={() => go("recollect")}>Save & re-collect</button>
          <button className="btn" disabled={busy || !prev?.changed || prev.widens} onClick={() => go("reanalyse")}
            title={prev?.widens ? "The new range has days that were never collected" : "Analyse the stored records again"}>Save & re-analyse</button>
          <button className="btn ghost" onClick={() => setOpen(false)}>Cancel</button>
        </div>
      </Modal>}
    </>
  );
}
