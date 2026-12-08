import { FormEvent, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Investigation } from "../api";
import { Card, ErrorBox, Info, InfoTip, Loading, PlatformBadge, Progress, TZ, fmtDuration, fmtTime } from "../components/ui";

const split = (s: string) => s.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);
// The single search box: commas, semicolons or new lines separate terms; "#a #b" are two hashtags.
const splitTerms = (s: string) => {
  const out: string[] = [];
  for (const t of s.split(/[,;\n،]+/).map((x) => x.trim()).filter(Boolean))
    if (t.startsWith("#")) out.push(...t.split(/[\s#]+/).filter(Boolean).map((h) => "#" + h));
    else out.push(t);
  return [...new Set(out)];
};
/** Local calendar date (the user's time zone), not the UTC date. */
const localDay = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const today = () => localDay(new Date());
const daysAgo = (n: number) => { const d = new Date(); d.setDate(d.getDate() - n); return localDay(d); };

export default function Home() {
  const [list, setList] = useState<Investigation[] | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const load = () => api.list().then(setList).catch(setErr);
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!list?.some((i) => i.running)) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [list]);

  return (
    <div className="page">
      <div className="page-h">
        <div>
          <h1>Home</h1>
          <p className="lead"><b>Follow every narrative to its first thread.</b> Monitor Telegram and YouTube for a topic, identify
            narratives, assess claims against evidence, detect coordinated accounts and trace how narratives spread.</p>
        </div>
      </div>
      <div className="grid-home">
        <div>
          <NewInvestigation onCreated={load} />
          <Card info="home.prev" title="Previous investigations" subtitle="Open to revisit results; runs continue in the background">
            {err ? <ErrorBox error={err} /> : null}
            {!list ? <Loading /> : list.length === 0 ? <div className="empty">No investigations yet. Start one above.</div> : (
              <table className="tbl inv-table">
                <thead><tr><th>Investigation<InfoTip k="hdr.topic" /></th><th>Period<InfoTip k="hdr.window" /></th><th>Platforms<InfoTip k="home.platforms" /></th><th>Status<InfoTip k="home.status" /></th><th className="num">Time elapsed<InfoTip k="home.elapsed" /></th><th className="num">Items<InfoTip k="ov.items" /></th><th className="num">Narratives<InfoTip k="ov.narratives" /></th><th className="num">Clusters<InfoTip k="ov.clusters" /></th><th /></tr></thead>
                <tbody>{list.map((i) => <InvRow key={i.id} i={i} onChange={load} />)}</tbody>
              </table>
            )}
          </Card>
        </div>
        <div>
          <SystemCard />
        </div>
      </div>
    </div>
  );
}

function InvRow({ i, onChange }: { i: Investigation; onChange: () => void }) {
  const running = i.running || ["queued", "collecting", "analyzing"].includes(i.status);
  return (
    <tr>
      <td><Link to={`/inv/${i.id}/overview`} className="strong" dir="auto">{i.name}</Link>
        {i.mode === "demo" && <span className="tag tag-synthetic">SYNTHETIC<InfoTip k="tag.synthetic" /></span>}
        <div className="muted small">{[...i.topic.keywords, ...i.topic.entities, ...i.topic.hashtags.map((h) => "#" + h)].join(", ").slice(0, 90)}</div></td>
      <td className="small">{i.start_date} → {i.end_date}</td>
      <td>{i.platforms.map((p) => <PlatformBadge key={p} p={p} />)}</td>
      <td>{running ? <div className="small"><span className="spinner" /> {i.stage ?? i.status}<Progress value={i.progress} /></div>
        : i.status === "failed" ? <span className="pill tone-critical" title={i.error ?? ""}>✕ Failed<InfoTip k="home.status" /></span>
        : <span className="pill tone-good">✓ Completed<InfoTip k="home.status" /></span>}<div className="muted small">{fmtTime(i.created_at)}</div></td>
      <td className="num small"><Elapsed i={i} running={running} /></td>
      <td className="num">{i.items}</td><td className="num">{i.narratives}</td><td className="num">{i.clusters}</td>
      <td><button className="icon-btn" title="Delete investigation" disabled={running}
        onClick={async () => { if (confirm(`Delete "${i.name}" and all its collected data?`)) { await api.remove(i.id); onChange(); } }}>🗑</button></td>
    </tr>
  );
}

function Elapsed({ i, running }: { i: Investigation; running: boolean }) {
  const r = i.run;
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);
  if (running && r?.started_at && !r.finished_at) return <span title="running">{fmtDuration((now - new Date(r.started_at).getTime()) / 1000)}</span>;
  if (!r || r.elapsed_s === undefined) return <span className="muted" title="Not recorded for this run">–</span>;
  const detail = r.collection_s !== undefined
    ? `Collection ${fmtDuration(r.collection_s)} + analysis ${fmtDuration(r.analysis_s)}`
    : r.approx ? "Analysis steps of an earlier run (collection time was not recorded)" : `Latest run: ${r.kind}`;
  return <span className="elapsed" title={detail}><b>{r.approx ? "≈ " : ""}{fmtDuration(r.elapsed_s)}</b>
    <span className="muted">{r.collection_s !== undefined ? "collect + analyse" : r.approx ? "analysis" : r.kind}</span></span>;
}

function NewInvestigation({ onCreated }: { onCreated: () => void }) {
  const nav = useNavigate();
  const [f, setF] = useState({
    name: "", terms: "", start: daysAgo(7), end: today(),
    telegram: true, youtube: true, seeds: "", refs: "", ytMax: 150, ytBudget: 2500, tgMaxCh: 25, useLlm: true, syncWin: 10, coverage: 90, aiTitles: 40,
  });
  const [adv, setAdv] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const set = (k: string, v: unknown) => setF((s) => ({ ...s, [k]: v }));
  const terms = splitTerms(f.terms);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api.create({
        name: f.name || terms.slice(0, 3).join(", ") || "Investigation",
        topic: { terms },
        start_date: f.start, end_date: f.end,
        platforms: [f.telegram && "telegram", f.youtube && "youtube"].filter(Boolean),
        options: { timezone: TZ, telegram_channels: split(f.seeds), reference_sources: split(f.refs), youtube_max_videos: f.ytMax,
          youtube_quota_budget: f.ytBudget, telegram_max_channels: f.tgMaxCh, use_llm: f.useLlm,
          coordination: { sync_window_minutes: f.syncWin },
          claim_coverage: f.coverage / 100, ai_label_narratives: f.aiTitles },
      });
      onCreated();
      nav(`/inv/${r.id}/overview`);
    } catch (ex) { setErr(ex); } finally { setBusy(false); }
  };

  return (
    <Card info="home.terms" title="New investigation" subtitle="Live collection from the platform APIs using the credentials in .env">
      <form className="form" onSubmit={submit}>
        <div className="form-row">
          <label><span>Investigation name<InfoTip k="home.name" /></span><input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="e.g. Port strike rumours" /></label>
        </div>
        <div className="form-row">
          <label><span>What to search for<InfoTip k="home.terms" /></span>
            <textarea rows={3} value={f.terms} onChange={(e) => set("terms", e.target.value)} required
              placeholder="Comma-separated, any mix, any language: keywords or phrases, #hashtags, people, brands, organisations, events. e.g. Artex AI, state-sponsored hackers, #agenticattack, Lazarus Group" />
          </label>
          {terms.length > 0 && <div className="term-chips">
            {terms.map((t) => <span key={t} className={`tag ${t.startsWith("#") ? "tag-news" : ""}`}>{t}</span>)}
            <span className="muted small">{terms.length} term{terms.length > 1 ? "s" : ""}, each searched on every selected platform:
              YouTube search; Telegram hashtag search (phrases also as #hashtags), channel discovery and search inside channels.</span>
          </div>}
        </div>
        <div className="form-row three">
          <label><span>Start date<InfoTip k="home.dates" /></span><input type="date" value={f.start} onChange={(e) => set("start", e.target.value)} required /></label>
          <label><span>End date<InfoTip k="home.dates" /></span><input type="date" value={f.end} onChange={(e) => set("end", e.target.value)} required /></label>
          <fieldset><legend>Platforms<InfoTip k="home.platforms" /></legend>
            <label className="check"><input type="checkbox" checked={f.telegram} onChange={(e) => set("telegram", e.target.checked)} /> Telegram (MTProto)<InfoTip k="home.tg" /></label>
            <label className="check"><input type="checkbox" checked={f.youtube} onChange={(e) => set("youtube", e.target.checked)} /> YouTube (Data API v3)<InfoTip k="home.yt" /></label>
          </fieldset>
        </div>
        <button type="button" className="link" onClick={() => setAdv((a) => !a)}>{adv ? "▾" : "▸"} Advanced options</button>
        {adv && (<div className="advanced">
          <div className="form-row two">
            <label><span>Telegram channels to include (optional)<InfoTip k="home.seeds" /></span><textarea rows={2} value={f.seeds} onChange={(e) => set("seeds", e.target.value)} placeholder="@channel or https://t.me/channel" /></label>
            <label><span>Reference sources (official / authoritative accounts)<InfoTip k="home.refs" /></span><textarea rows={2} value={f.refs} onChange={(e) => set("refs", e.target.value)} placeholder="@official_channel, YouTube channel ID" /></label>
          </div>
          <Info>Telegram: listing the public channels you expect to carry the topic gives the most complete coverage. Without a
            Telegram Premium collector account, Telegram does not allow keyword search across all channels; the platform then uses
            hashtag search across Telegram, channel discovery, forward/link following and keyword search inside every channel found.</Info>
          <Info>Reference sources are used as evidence when assessing claims, and their content is excluded from coordination signals (outlets republishing an official statement are not treated as coordinated).</Info>
          <div className="form-row four">
            <label><span>YouTube max videos<InfoTip k="home.ytmax" /></span><input type="number" min={5} max={500} value={f.ytMax} onChange={(e) => set("ytMax", +e.target.value)} /></label>
            <label><span>YouTube quota budget (units)<InfoTip k="home.ytbudget" /></span><input type="number" min={200} max={9000} value={f.ytBudget} onChange={(e) => set("ytBudget", +e.target.value)} /></label>
            <label><span>Telegram max channels<InfoTip k="home.tgmax" /></span><input type="number" min={1} max={100} value={f.tgMaxCh} onChange={(e) => set("tgMaxCh", +e.target.value)} /></label>
            <label><span>Sync window (minutes)<InfoTip k="home.sync" /></span><input type="number" min={1} max={120} value={f.syncWin} onChange={(e) => set("syncWin", +e.target.value)} /></label>
          </div>
          <div className="form-row four">
            <label><span>Fact-check coverage (% of narrative posts)<InfoTip k="home.coverage" /></span><input type="number" min={50} max={100} value={f.coverage} onChange={(e) => set("coverage", +e.target.value)} /></label>
            <label><span>Narratives titled by AI<InfoTip k="home.aititles" /></span><input type="number" min={0} max={200} value={f.aiTitles} onChange={(e) => set("aiTitles", +e.target.value)} /></label>
          </div>
          <label className="check"><input type="checkbox" checked={f.useLlm} onChange={(e) => set("useLlm", e.target.checked)} /> Use the AI model (NVIDIA) for labelling, claim extraction and evidence stance<InfoTip k="home.llm" /></label>
        </div>)}
        {err ? <ErrorBox error={err} /> : null}
        <div className="form-actions"><button className="btn primary" disabled={busy || (!f.telegram && !f.youtube)}>{busy ? "Starting…" : "Start investigation"}</button></div>
      </form>
    </Card>
  );
}


function SystemCard() {
  const [st, setSt] = useState<any>(null); // eslint-disable-line @typescript-eslint/no-explicit-any
  const [tg, setTg] = useState<any>(null); // eslint-disable-line @typescript-eslint/no-explicit-any
  const [yt, setYt] = useState<any>(null); // eslint-disable-line @typescript-eslint/no-explicit-any
  const [ai, setAi] = useState<any>(null); // eslint-disable-line @typescript-eslint/no-explicit-any
  useEffect(() => { api.status().then(setSt).catch(() => setSt({ error: true })); }, []);
  if (!st) return <Card title="System status" info="sys.status"><Loading /></Card>;
  if (st.error) return <Card title="System status"><ErrorBox error="API not reachable" /></Card>;
  const ok = (b: boolean) => <span className={b ? "ok" : "bad"}>{b ? "✓" : "✕"}</span>;
  return (
    <Card title="System status" info="sys.status" subtitle={`v${st.version}`}>
      <ul className="status-list">
        <li>{ai?.ok ? <span className="ok">✓</span> : ai && !ai.checking ? <span className="bad">✕</span> : st.config.nvidia_configured ? <span className="ok">✓</span> : <span className="bad">✕</span>} AI model<InfoTip k="sys.ai_engine" />{" "}
          <code>{String(st.config.nvidia_model).replace(/^nvidia\//, "NVIDIA ")}</code> {st.config.nvidia_configured ? "" : "(NVIDIA_API_KEY not set)"}
          <button className="link" onClick={() => { setAi({ checking: true }); api.aiCheck().then(setAi).catch(() => setAi({ ok: false, detail: "check failed" })); }}>test (1 call)</button>
          {ai && <span className="small"> {ai.checking ? "testing…" : ai.ok ? `✓ ${ai.detail}` : `✕ ${ai.detail}`}</span>}</li>
        <li>{ok(st.llm.ollama_reachable)} Ollama {st.llm.ollama_reachable ? "running" : "not reachable"}<InfoTip k="sys.ollama" /> · {ok(st.llm.embeddings_available)} embeddings <code>{st.llm.embedding_model}</code> {st.llm.embeddings_available ? "installed" : "not installed"}<InfoTip k="sys.embeddings" /></li>
        <li>{ok(st.config.telegram_configured)} Telegram API credentials<InfoTip k="sys.telegram" /> · {ok(st.config.telegram_session_present)} session file
          <button className="link" onClick={() => { setTg({ checking: true }); api.telegramCheck().then(setTg); }}>check login</button>
          {tg && <span className="small"> {tg.checking ? "checking…" : tg.ok ? "✓ authorised" : `✕ ${tg.detail ?? "not authorised"}`}</span>}</li>
        <li>{ok(st.config.youtube_configured)} YouTube Data API key<InfoTip k="sys.youtube" />
          <button className="link" onClick={() => { setYt({ checking: true }); api.youtubeCheck().then(setYt); }}>test key (1 quota unit)</button>
          {yt && <span className="small"> {yt.checking ? "checking…" : yt.ok ? "✓ valid" : `✕ ${yt.detail ?? yt.status}`}</span>}</li>
        <li>{ok(st.config.factcheck_configured)} Google Fact Check Tools API key<InfoTip k="sys.factcheck" /></li>
      </ul>
      {!st.llm.ollama_reachable && <Info>Start Ollama for meaning-based (cross-language) similarity. Without it, Threadline uses TF-IDF word similarity, clearly labelled.</Info>}
    </Card>
  );
}
