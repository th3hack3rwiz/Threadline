import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, AssessmentSource, Item, Narrative, NarrativeAssessment } from "../api";
import Chart from "../components/Chart";
import { ItemCard, useEvidence } from "../components/Evidence";
import { ExportMenu, useInv } from "../components/Layout";
import {
  Card, Empty, ErrorBox, Info, InfoTip, Loading, MethodTag, PlatformBadge, Stat, VerdictPill, fmtNum, fmtTime, useAsync,
} from "../components/ui";
import { BRAND, INK, PLATFORM_COLOR, PLATFORM_LABEL, SPIKE, baseAxis, tooltipBase } from "../theme";

export default function Narratives() {
  const { inv, version } = useInv();
  const { nid } = useParams();
  const nav = useNavigate();
  const { data, loading, error } = useAsync(() => api.narratives(inv.id), [inv.id, version]);
  const [showAudience, setShowAudience] = useState(false);
  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  const all = data ?? [];
  const nAudience = all.filter((n) => n.trend?.kind === "audience").length;
  const ns = showAudience ? all : all.filter((n) => n.trend?.kind !== "audience");
  if (!ns.length) return <Empty>No narratives yet{inv.status !== "completed" ? " — analysis is still running" : ""}.</Empty>;
  const selected = nid ? Number(nid) : null;

  const landscape = {
    grid: { left: 50, right: 30, top: 30, bottom: 36 },
    // each bubble's data is {value: [...], itemStyle}: read p.value (p.data is the wrapper object)
    tooltip: { ...tooltipBase, formatter: (p: { value: [string, number, number, string, boolean, number] }) =>
      `<b>${p.value[3]}</b><br/>${p.value[1]} items · engagement ${fmtNum(p.value[2])}<br/>first seen ${fmtTime(p.value[0])}${p.value[4] ? "<br/><b>Emerging</b>" : ""}` },
    xAxis: { type: "time", ...baseAxis, splitLine: { show: false }, name: "first observed", nameLocation: "middle", nameGap: 24, nameTextStyle: { color: INK.secondary } },
    yAxis: { type: "value", ...baseAxis, name: "items", nameTextStyle: { color: INK.secondary } },
    series: [{
      type: "scatter",
      data: ns.map((n) => ({ value: [n.first_seen, n.size, n.engagement, n.title, n.trend?.emerging, n.id],
        itemStyle: { color: n.trend?.emerging ? BRAND.magenta : BRAND.indigoChart, opacity: n.id === selected ? 1 : 0.75,
          borderColor: n.id === selected ? INK.primary : "#fff", borderWidth: n.id === selected ? 2 : 1 } })),
      symbolSize: (v: number[]) => Math.max(10, Math.min(48, 6 + Math.sqrt(v[2] || 1) / 6)),
    }],
  };

  return (
    <div className="stack">
      <Card info="narr.landscape" title="Narrative landscape" subtitle="Each bubble is a cluster of semantically related content · bubble size = interactions (likes/reactions, forwards, comments) · magenta = emerging on the last observed day">
        <Chart option={landscape as never} height={230} onClick={(p) => nav(`/inv/${inv.id}/narratives/${p.value[5]}`)} ariaLabel="Narratives by first-seen time and size" />
      </Card>
      {nAudience > 0 && <label className="check small"><input type="checkbox" checked={showAudience} onChange={(e) => setShowAudience(e.target.checked)} />
        Show {nAudience} audience discussion{nAudience > 1 ? "s" : ""} (narratives formed only by YouTube comments)<InfoTip k="narr.show_audience" /></label>}
      <div className="split">
        <div className="narr-list">
          {ns.map((n) => <NarrCard key={n.id} n={n} active={n.id === selected} onClick={() => nav(`/inv/${inv.id}/narratives/${n.id}`)} />)}
        </div>
        <div className="narr-detail">
          {selected ? <NarrDetail nid={selected} /> : <Empty>Select a narrative to see its summary, timeline, claims, origin and evidence.</Empty>}
        </div>
      </div>
    </div>
  );
}

function NarrCard({ n, active, onClick }: { n: Narrative; active: boolean; onClick: () => void }) {
  return (
    <button className={`narr-card ${active ? "active" : ""}`} onClick={onClick}>
      <div className="narr-card-t" dir="auto">{n.title}</div>
      <div className="narr-card-m">
        {n.assessment && <AssessmentTag a={n.assessment} />}
        <span className="tag">{n.category}<InfoTip k="tag.category" /></span>
        {n.trend?.emerging && <span className="tag tag-emerging">emerging<InfoTip k="tag.emerging" /></span>}
        <span className="muted small">{n.size} items · {n.accounts} accounts{n.trend?.engagement?.views ? ` · ${fmtNum(n.trend.engagement.views)} views` : ""}<InfoTip k="narr.card_meta" /></span>
      </div>
      <div className="narr-card-m">{Object.keys(n.platforms).map((p) => <PlatformBadge key={p} p={p} />)}
        <span className="muted small">{fmtTime(n.first_seen, false)} → {fmtTime(n.last_seen, false)}<InfoTip k="narr.dates" /></span></div>
    </button>
  );
}

function NarrDetail({ nid }: { nid: number }) {
  const { inv } = useInv();
  const { open } = useEvidence();
  const { data: n, loading, error } = useAsync(() => api.narrative(inv.id, nid), [inv.id, nid]);
  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!n) return null;
  const plats = Object.keys(n.platforms);
  const timeline = {
    grid: { left: 40, right: 16, top: 34, bottom: 28 },
    legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: INK.secondary } },
    tooltip: { ...tooltipBase, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "time", ...baseAxis, splitLine: { show: false } },
    yAxis: { type: "value", ...baseAxis, minInterval: 1 },
    series: [
      ...plats.map((p) => ({ name: PLATFORM_LABEL[p], type: "bar", stack: "t", barMaxWidth: 14,
        itemStyle: { color: PLATFORM_COLOR[p], borderColor: "#fff", borderWidth: 1 },
        data: n.timeline_hourly.map((h: Record<string, number | string>) => [h.t, h[p] ?? 0]) })),
      ...(n.spikes.length ? [{ name: "Spike", type: "scatter", symbol: "triangle", symbolSize: 11, itemStyle: { color: SPIKE },
        data: n.spikes.map((s: { bucket_start: string; count: number }) => [s.bucket_start, s.count]),
        tooltip: { formatter: (p: { value: [string, number] }) => `Activity spike: ${p.value[1]} items/hour` } }] : []),
    ],
  };
  const earliest = n.origin.earliest_observed?.[0];
  return (
    <div className="stack">
      <Card info="narr.title" title={<span dir="auto">{n.title}</span>}
        subtitle={<>{n.trend?.kind === "audience" && <span className="tag tag-audience">audience discussion<InfoTip k="tag.audience" /></span>}<span className="tag">{n.category}<InfoTip k="tag.category" /></span> <MethodTag method={n.method} model={n.model} /> {n.trend?.emerging && <span className="tag tag-emerging">emerging<InfoTip k="tag.emerging" /></span>}</>}
        actions={<ExportMenu invId={inv.id} scope={`narrative:${n.id}`} label="Export narrative" />}>
        <p className="summary" dir="auto"><span className="summary-k">Summary<InfoTip k="narr.summary" /></span> {n.summary}</p>
        <div className="stats small-stats">
          <Stat label="Items" info="narr.items" value={n.size} />
          <Stat label="Accounts" info="narr.accounts" value={n.account_count ?? n.top_accounts.length} />
          <Stat label="Views" info="narr.views" value={n.trend?.engagement?.views == null ? "–" : fmtNum(n.trend.engagement.views)} sub="sum of platform-reported views" />
          <Stat label="Interactions" info="narr.interactions" value={fmtNum(n.trend?.engagement?.interactions ?? n.engagement)}
            sub={`likes/reactions ${n.trend?.engagement?.likes_reactions == null ? "–" : fmtNum(n.trend.engagement.likes_reactions)} · forwards ${n.trend?.engagement?.forwards == null ? "–" : fmtNum(n.trend.engagement.forwards)} · comments ${n.trend?.engagement?.comments_replies == null ? "–" : fmtNum(n.trend.engagement.comments_replies)}`} />
          <Stat label="Platforms" info="narr.platforms" value={plats.map((p) => `${PLATFORM_LABEL[p]} ${n.platforms[p]}`).join(" · ")} />
        </div>
        {n.top_terms?.length > 0 && <div className="terms">Distinctive terms<InfoTip k="narr.terms" />: {n.top_terms.map((t: string) => <span key={t} className="term" dir="auto">{t}</span>)}</div>}
        <div className="small muted mt">Topic category “{n.category}” {n.category === "Audience discussion" ? <>was assigned because this narrative is formed only by YouTube comments</> : n.method === "llm" ? <>was chosen by {n.model ?? "the AI model"} from the representative posts only</> : <>was assigned by keyword matching on the posts' distinctive terms</>}.</div>
      </Card>

      {n.assessment && <AssessmentCard a={n.assessment} narrative={n.title} />}

      <Card info="narr.volume" title="Volume over time" subtitle="Items per hour by platform · ▲ = statistically significant spike (robust z ≥ 3.5)">
        <Chart option={timeline as never} height={220} ariaLabel="Narrative volume per hour" />
      </Card>

      <div className="grid-2">
        <Card info="narr.key_claims" title="Key claims" subtitle="Each claim is matched to the posts that contain it; unmatched claims are discarded">
          {n.key_claims.length === 0 ? <Empty>No checkable claims identified.</Empty> :
            <ul className="claims-ul">{n.key_claims.map((c: { text: string; source_item_ids: number[]; grounding_score: number }, k: number) => (
              <li key={k}><span dir="auto">{c.text}</span>
                <div className="small muted">sources: {c.source_item_ids.map((i) => <button key={i} className="link" onClick={() => open(i)}>#{i}</button>)} · match {c.grounding_score.toFixed(2)}<InfoTip k="narr.match" /></div></li>))}</ul>}
          {n.claims.length > 0 && <><h4 className="mt">Assessed claims<InfoTip k="narr.assessed_claims" /></h4>
            {n.claims.map((c: { id: number; text: string; verdict: string; confidence_label: string }) => (
              <div key={c.id} className="row-line"><VerdictPill v={c.verdict} /> <Link to={`/inv/${inv.id}/claims?focus=${c.id}`} dir="auto">{c.text}</Link></div>))}</>}
        </Card>
        <Card info="narr.earliest" title="Earliest observed & top accounts">
          {earliest && <>
            <Info>Earliest item in the <b>collected</b> data — not necessarily the original creator.</Info>
            <button className="origin-box" onClick={() => open(earliest.id)}>
              <div className="small muted">{fmtTime(earliest.published_at)} · <PlatformBadge p={earliest.platform} /></div>
              <div><b dir="auto">{earliest.display_name}</b></div>
              <div className="small clamp" dir="auto">{earliest.title || earliest.text}</div>
            </button>
            <div className="small">First on each platform<InfoTip k="narr.first_by_platform" />: {Object.entries(n.origin.first_by_platform).map(([p, v]) => {
              const it = v as { id: number; published_at: string; display_name: string };
              return <button key={p} className="link" onClick={() => open(it.id)}>{PLATFORM_LABEL[p]} {fmtTime(it.published_at)}</button>;
            })} · <Link to={`/inv/${inv.id}/propagation?narrative=${n.id}`}>propagation →</Link></div>
          </>}
          <table className="tbl mt"><thead><tr><th>Top accounts<InfoTip k="narr.top_accounts" /></th><th className="num">Items<InfoTip k="col.account_items" /></th></tr></thead>
            <tbody>{n.top_accounts.slice(0, 8).map((a: { id: number; name: string; items: number; is_reference: number }) => (
              <tr key={a.id}><td dir="auto"><Link to={`/inv/${inv.id}/content?account_id=${a.id}&narrative_id=${n.id}`}>{a.name}</Link>
                {a.is_reference ? <span className="tag tag-ref">Reference<InfoTip k="tag.reference" /></span> : null}</td><td className="num">{a.items}</td></tr>))}</tbody></table>
        </Card>
      </div>

      <Card info="narr.representatives" title="Representative posts" subtitle="Closest to the cluster centre (distinct texts)"
        actions={<Link className="link" to={`/inv/${inv.id}/content?narrative_id=${n.id}`}>All {n.size} items →</Link>}>
        <div className="item-list">{n.representatives.map((it: Item) => <ItemCard key={it.id} it={it} compact />)}</div>
      </Card>
    </div>
  );
}

const BUCKET_TONE: Record<string, string> = { misleading: "critical", pushback: "good", supported: "good", partly: "partly", unverified: "neutral", opinion: "muted", none: "muted", side: "muted", offtopic: "muted" };

export function AssessmentTag({ a }: { a: NarrativeAssessment }) {
  return <span className={`tag bucket bucket-${a.bucket}`} title={a.summary}>{a.label}<InfoTip k={`bucket.${a.bucket}`} /></span>;
}

function AssessmentCard({ a, narrative }: { a: NarrativeAssessment; narrative?: string }) {
  const { inv } = useInv();
  const { open, openDoc } = useEvidence();
  const points = a.points ?? [];
  const assessed = points.filter((p) => p.check_worthy && p.verdict !== "Insufficient Information");
  const opinions = points.filter((p) => !(p.check_worthy && p.verdict !== "Insufficient Information"));
  // open the document card with the claim's full evidence record (search keywords, judge, role in the verdict)
  const openSource = async (s: AssessmentSource, p: (typeof points)[number]) => {
    const context = { claim: p.text, narrative, verdict: p.verdict };
    try {
      const c = await api.claim(inv.id, p.claim_id);
      const e = c.evidence.find((x) => (s.url && x.url === s.url) || (x.title && x.title === s.title));
      openDoc({ ...s, ...(e ?? {}), name: s.name, recognised: s.recognised, role: s.role,
        context: { ...context, extraction: c.extraction_method, narrative: narrative ?? c.narrative_title } });
    } catch { openDoc({ ...s, context }); }
  };
  const Src = ({ s, p }: { s: AssessmentSource; p: (typeof points)[number] }) => {
    const label = <><b>{s.name}</b>{s.recognised && <span className="tag tag-ref" title="On the recognised-outlet list or a published fact-check">recognised<InfoTip k="tag.recognised" /></span>}
      {s.date && <span className="muted"> · {fmtTime(s.date, false)}</span>}{s.title && <> — <span dir="auto">{s.kind === "fact_check" && s.rating ? `rated “${s.rating}”: ` : ""}{s.title}</span></>}</>;
    // always an in-app card: the collected record, or the document card for news/fact-check results
    return <li className="small"><button className="link" onClick={() => (s.item_id ? open(s.item_id) : openSource(s, p))}>{label}</button></li>;
  };
  return (
    <Card className={`assess-card tone-${BUCKET_TONE[a.bucket]}`} info="narr.why" title={<>Why this assessment: <AssessmentTag a={a} /></>}
      subtitle="Derived only from this narrative's assessed claims and the evidence documents that decided them — never from an AI opinion">
      <p className="assess-summary">{a.summary}</p>
      {assessed.length > 0 && <div className="assess-points">
        {assessed.map((p) => (
          <div key={p.claim_id} className="assess-point">
            <div className="row-line"><VerdictPill v={p.verdict} />{p.confidence_label && <span className="muted small">confidence {p.confidence_label}<InfoTip k="narr.confidence" /></span>}
              <Link to={`/inv/${inv.id}/claims?focus=${p.claim_id}`} dir="auto"><b>{p.text}</b></Link></div>
            <div className="small assess-reason">{p.reason}</div>
            {p.sources.length > 0 && <><div className="small muted">{p.sources[0].role === "decided the verdict" ? "Evidence that decided the verdict:" : "Outlets that discuss it (not as established fact):"}<InfoTip k="claim.evidence" /></div>
              <ul className="assess-src">{p.sources.map((s, k) => <Src key={k} s={s} p={p} />)}</ul></>}
          </div>))}
      </div>}
      {opinions.length > 0 && <div className="small muted mt">Not assessed (opinion, reaction or too vague to check)<InfoTip k="verdict.Insufficient Information" />: {opinions.map((p, k) => <span key={p.claim_id}>{k > 0 && " · "}<span dir="auto">“{p.text}”</span></span>)}</div>}
    </Card>
  );
}
