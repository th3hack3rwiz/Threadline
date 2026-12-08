import { Fragment, useMemo } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Investigation } from "../api";
import Chart from "../components/Chart";
import { RunClock } from "../components/RunClock";
import { useInv } from "../components/Layout";
import {
  Card, Empty, ErrorBox, InfoTip, LevelPill, Loading, MethodTag, PlatformBadge, Stat, VerdictPill, fmtNum, fmtTime, useAsync,
} from "../components/ui";
import { INK, OTHER, PLATFORM_COLOR, PLATFORM_LABEL, SERIES, VERDICT, VERDICT_ORDER, baseAxis, tooltipBase } from "../theme";
import { NarrativeAssessment } from "../api";
import { AssessmentTag } from "./Narratives";

export default function Overview() {
  const { inv, version } = useInv();
  const { data: ov, loading, error } = useAsync(() => api.overview(inv.id), [inv.id, version, inv.status === "completed"]);
  const nav = useNavigate();

  const days = useMemo(() => {
    if (!ov) return [] as string[];
    return Array.from(new Set<string>(ov.daily.map((d: { day: string }) => d.day))).sort();
  }, [ov]);

  if (loading && !ov) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!ov) return null;
  const running = ["queued", "collecting", "analyzing"].includes(inv.status);

  const byPlatform: Record<string, number> = {};
  ov.items_by_type.forEach((b: { platform: string; n: number }) => { byPlatform[b.platform] = (byPlatform[b.platform] ?? 0) + b.n; });
  const accounts = ov.accounts.reduce((s: number, a: { n: number }) => s + a.n, 0);
  const misleading = (ov.verdicts["Contradicted"] ?? 0) + (ov.verdicts["Potentially Misleading"] ?? 0);
  const totalClaims = Object.values(ov.verdicts).reduce((s: number, n) => s + (n as number), 0);
  const emerging = ov.narratives.filter((n: { trend: { emerging: boolean } }) => n.trend?.emerging).length;
  const high = ov.clusters.filter((c: { level: string }) => c.level === "High").length;
  const meta = inv.analysis_meta ?? {};

  const volumeOpt = {
    grid: { left: 44, right: 16, top: 36, bottom: 28 },
    legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: INK.secondary } },
    tooltip: { ...tooltipBase, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "category", data: days, ...baseAxis, splitLine: { show: false } },
    yAxis: { type: "value", ...baseAxis, minInterval: 1 },
    series: inv.platforms.map((p) => ({
      name: PLATFORM_LABEL[p], type: "bar", stack: "v", barMaxWidth: 36,
      itemStyle: { color: PLATFORM_COLOR[p], borderColor: "#fff", borderWidth: 1 },
      data: days.map((d) => ov.daily.find((x: { day: string; platform: string }) => x.day === d && x.platform === p)?.n ?? 0),
    })),
  };

  // Colour follows the narrative: slots assigned once by size over the full (unfiltered) list
  const narrIds = ov.narratives.filter((n: { trend?: { kind?: string } }) => n.trend?.kind !== "audience").map((n: { id: number }) => n.id);
  const isAudience = (n: { trend?: { kind?: string } }) => n.trend?.kind === "audience";
  const storylines = ov.narratives.filter((n: { trend?: { kind?: string } }) => !isAudience(n));
  const topN = storylines.slice(0, 7);
  const narrOpt = {
    grid: { left: 40, right: 16, top: 10, bottom: 28 },
    tooltip: { ...tooltipBase, trigger: "axis", order: "valueDesc" },   // busiest narrative of the day first
    xAxis: { type: "category", data: days, boundaryGap: false, ...baseAxis, splitLine: { show: false } },
    yAxis: { type: "value", ...baseAxis, minInterval: 1 },
    series: topN.map((n: { id: number; title: string; trend: { daily: Record<string, number> } }) => ({
      name: n.title.length > 48 ? n.title.slice(0, 46) + "…" : n.title, type: "line", smooth: false, symbolSize: 7,
      lineStyle: { width: 2 }, itemStyle: { color: SERIES[narrIds.indexOf(n.id)] ?? OTHER },
      data: days.map((d) => n.trend?.daily?.[d] ?? 0),
    })),
  };

  const vOrder = VERDICT_ORDER.filter((v) => v !== "Unverified" || ov.verdicts[v]);
  const verdictOpt = {
    grid: { left: 150, right: 40, top: 6, bottom: 6 },
    tooltip: { ...tooltipBase, trigger: "item" },
    xAxis: { type: "value", show: false },
    yAxis: { type: "category", inverse: true, data: vOrder, ...baseAxis, axisLine: { show: false }, splitLine: { show: false },
      axisLabel: { color: INK.primary, fontSize: 12 } },
    series: [{ type: "bar", barWidth: 16, data: vOrder.map((v) => ({ value: ov.verdicts[v] ?? 0, itemStyle: { color: VERDICT[v].color, borderRadius: [0, 4, 4, 0] } })),
      label: { show: true, position: "right", color: INK.primary, fontWeight: 600 } }],
  };

  return (
    <div className="stack">
      {running && <RunClock inv={inv} />}
      {running && <div className="info-note">Collection/analysis in progress — figures update automatically when the run completes.</div>}
      {running && <RunLog inv={inv} rows={inv.log ?? []} meta={meta} running />}
      {meta.warnings?.length > 0 && <div className="warn-note">{meta.warnings.map((w: string) => <div key={w}>⚠ {w}</div>)}</div>}

      <div className="stats">
        <Stat label="Items collected" info="ov.items" value={fmtNum(ov.total_items)} to="../content" hint="Browse every collected item"
          sub={Object.entries(byPlatform).map(([p, n]) => `${PLATFORM_LABEL[p]} ${fmtNum(n)}`).join(" · ")} />
        <Stat label="First observed" info="ov.first_observed" value={<span className="first-obs">{inv.platforms.map((p) => {
          const firsts = ov.items_by_type.filter((b: { platform: string; item_type: string }) => b.platform === p && ["tg_message", "yt_video"].includes(b.item_type)).map((b: { first: string }) => b.first);
          return <span key={p}>{PLATFORM_LABEL[p]}: <b>{firsts.length ? fmtTime(firsts.sort()[0]) : "–"}</b></span>;
        })}</span>} sub="earliest post / video found in the window (your time zone)" to="../content?sort=time_asc" hint="Collected content, oldest first" />
        <Stat label="Accounts / sources" info="ov.accounts" value={fmtNum(accounts)} hint="Most active accounts (below)"
          onClick={() => document.getElementById("top-accounts")?.scrollIntoView({ behavior: "smooth", block: "center" })} sub={`${ov.accounts.filter((a: { kind: string }) => a.kind.includes("channel") || a.kind === "tg_group").reduce((s: number, a: { n: number }) => s + a.n, 0)} channels & groups`} />
        {ov.spam?.total > 0 && <Stat label="Spam & hashtag hijacking" info="ov.spam" value={fmtNum(ov.spam.total)} tone="serious" to="../content?quality=spam"
          sub={`${ov.spam.accounts} accounts · excluded from narratives & claims`} hint="The excluded items" />}
        <Stat label="Narratives" info="ov.narratives" value={ov.narratives.length} to="../narratives" hint="All narratives" sub={emerging ? `${emerging} emerging on the last day` : "none emerging"} />
        {meta.claims?.selection && <Stat label="Fact-checked narratives" info="ov.factchecked" to="../claims" hint="The claims and their evidence"
          value={`${meta.claims.selection.narratives_checked} of ${meta.claims.selection.narratives_total}`}
          sub={`${Math.round(100 * meta.claims.selection.items_share_checked)} % of narrative posts · ${meta.claims.selection.claim_cap ?? "–"} claims max`} />}
        <Stat label="False or misleading claims" info="ov.misleading" value={misleading} tone={misleading ? "critical" : undefined}
          sub={`of ${totalClaims} claims checked · Contradicted or Potentially Misleading`} hint="The claims and their evidence"
          to={misleading ? `../claims?verdict=${encodeURIComponent("Contradicted,Potentially Misleading")}` : "../claims"} />
        <Stat label="Coordination clusters" info="ov.clusters" value={ov.clusters.length} tone={high ? "critical" : undefined} to="../coordination" hint="Clusters and their indicators"
          sub={ov.clusters.length ? `${high} high · ${ov.clusters.reduce((s: number, c: { size: number }) => s + c.size, 0)} accounts` : "no cluster met the criteria"} />
      </div>

      <div className="grid-2">
        <Card info="ov.volume" title="Collection volume by day" subtitle="Items per day by platform (UTC days)">
          {days.length ? <Chart option={volumeOpt as never} height={240} ariaLabel="Items per day by platform" /> : <Empty>No items collected.</Empty>}
        </Card>
        <Card info="ov.verdicts" title="Claim verdicts" subtitle="Rules over retrieved evidence — an LLM opinion is never treated as proof"
          actions={<Link to="../claims" className="link">Details →</Link>}>
          {totalClaims ? <Chart option={verdictOpt as never} height={200} ariaLabel="Claims by verdict"
            onClick={(p) => nav(`../claims?verdict=${encodeURIComponent(p.name)}`)} /> : <Empty>No claims assessed yet.</Empty>}
        </Card>
      </div>

      <Card info="ov.narr_activity" title="Narrative activity" subtitle="Items per day for the largest narratives" actions={<Link to="../narratives" className="link">All narratives →</Link>}>
        {topN.length ? <>
          <Chart option={narrOpt as never} height={250} ariaLabel="Narrative activity over time" />
          <div className="legend-list">
            {topN.map((n: { id: number; title: string }) => (
              <Link key={n.id} to={`../narratives/${n.id}`} className="legend-item"><i style={{ background: SERIES[narrIds.indexOf(n.id)] ?? OTHER }} /><span dir="auto">{n.title}</span></Link>))}
          </div></> : <Empty>No narratives identified.</Empty>}
      </Card>

      <Card info="ov.top_narratives" title="Top narratives" subtitle={`Storylines by volume · engagement = metrics reported by the platforms (– = not reported)${ov.narratives.length > storylines.length ? ` · ${ov.narratives.length - storylines.length} comment-only audience discussions listed under Narratives` : ""}`}>
          <div className="tbl-scroll"><table className="tbl top-narr">
            <thead><tr><th>Verdict<InfoTip k="col.narrative_verdict" /></th><th>Narrative<InfoTip k="nav.narratives" /></th><th className="num">Items<InfoTip k="col.items" /></th><th className="num">Views<InfoTip k="col.views" /></th><th className="num">Likes / reactions<InfoTip k="col.likes" /></th><th className="num">Forwards<InfoTip k="col.forwards" /></th><th className="num">Comments / replies<InfoTip k="col.comments" /></th><th>Platforms<InfoTip k="col.platforms" /></th></tr></thead>
            <tbody>{storylines.slice(0, 8).map((n: { id: number; title: string; category: string; size: number; platforms: Record<string, number>; method: string; trend: { emerging: boolean; engagement?: Record<string, number | null> }; assessment?: NarrativeAssessment }) => {
              const e = n.trend?.engagement ?? {};
              const cell = (k: string) => <td className="num">{e[k] === null || e[k] === undefined ? "–" : fmtNum(e[k] as number)}</td>;
              return (
              <tr key={n.id} className="clickable" onClick={() => nav(`../narratives/${n.id}`)}>
                <td>{n.assessment && <AssessmentTag a={n.assessment} />}</td>
                <td dir="auto">{n.title}{n.trend?.emerging && <span className="tag tag-emerging">emerging<InfoTip k="tag.emerging" /></span>}
                  <div className="small muted">{n.category}<InfoTip k="tag.category" /> · <MethodTag method={n.method} /></div></td>
                <td className="num">{n.size}</td>{cell("views")}{cell("likes_reactions")}{cell("forwards")}{cell("comments_replies")}
                <td>{Object.keys(n.platforms).map((p) => <PlatformBadge key={p} p={p} />)}</td></tr>);
            })}</tbody>
          </table></div>
        </Card>
      <div className="grid-2">
        <Card info="ov.coord_card" title="Coordination indicators" actions={<Link to="../coordination" className="link">Network →</Link>}>
          {ov.clusters.length === 0 ? <Empty>No account cluster showed two or more independent coordination indicators.</Empty> :
            <table className="tbl"><thead><tr><th>Cluster<InfoTip k="coord.cluster" /></th><th>Level<InfoTip k="col.level" /></th><th className="num">Accounts<InfoTip k="col.cluster_accounts" /></th></tr></thead>
              <tbody>{ov.clusters.map((c: { id: number; level: string; score: number; size: number }) => (
                <tr key={c.id} className="clickable" onClick={() => nav(`../coordination?cluster=${c.id}`)}>
                  <td>Cluster #{c.id}</td><td><LevelPill level={c.level} score={c.score} /></td><td className="num">{c.size}</td></tr>))}</tbody></table>}
          {ov.spikes.length > 0 && <>
            <h4 className="mt">Activity spikes<InfoTip k="ov.spikes" /></h4>
            <ul className="plain small">{ov.spikes.slice(0, 5).map((s: { narrative_id: number | null; bucket_start: string; count: number; score: number }, k: number) => (
              <li key={k}>{fmtTime(s.bucket_start)} · {s.count} items in one hour (robust z {s.score}){s.narrative_id && <> · <Link to={`../narratives/${s.narrative_id}`}>narrative</Link></>}</li>))}</ul></>}
        </Card>
        <div id="top-accounts"><Card info="ov.top_accounts" title="Most active accounts" subtitle="click an account to see its items">
          <table className="tbl"><thead><tr><th>Account<InfoTip k="col.account" /></th><th>Platform<InfoTip k="col.platform" /></th><th className="num">Items<InfoTip k="col.account_items" /></th></tr></thead>
            <tbody>{ov.top_accounts.map((a: { id: number; display_name: string; platform: string; is_reference: number; n: number }) => (
              <tr key={a.id} className="clickable" onClick={() => nav(`../content?account_id=${a.id}`)}>
                <td dir="auto">{a.display_name}{a.is_reference ? <span className="tag tag-ref">Reference<InfoTip k="tag.reference" /></span> : null}</td>
                <td><PlatformBadge p={a.platform} /></td><td className="num">{a.n}</td></tr>))}</tbody></table>
        </Card></div>
      </div>
      {!running && <RunLog inv={inv} rows={ov.log} meta={meta} running={false} />}
      {Object.keys(ov.verdicts).length > 0 && <div className="muted small">Verdict legend<InfoTip k="legend.verdicts" />: {VERDICT_ORDER.filter((v) => v !== "Unverified" || ov.verdicts[v]).map((v) => <VerdictPill key={v} v={v} />)}</div>}
    </div>
  );
}

type LogRow = { ts: string; level: string; platform: string | null; message: string; earlier?: number };

/** Messages of the latest run, newest first, then the earlier runs' messages under a divider. While a run is
 * going, the current step is pinned on top and the list updates every 1.5 s. */
function RunLog({ inv, rows, meta, running }: { inv: Investigation; rows: LogRow[]; meta: any; running: boolean }) {
  const run = (inv.stats as any)?.run ?? {};
  const sub = running
    ? `${run.kind === "re-analysis" ? "Re-analysis" : "Collection + analysis"} started ${run.started_at ? fmtTime(run.started_at) : ""} · updates live`
    : [run.kind ? `Latest run: ${run.kind}${run.started_at ? `, ${fmtTime(run.started_at)}` : ""}` : null,
       meta.engine ? `${meta.engine.llm_provider ? `LLM ${meta.engine.llm_model}` : "Deterministic"} · ${meta.engine.vector_method} · ${meta.llm_calls?.total ?? 0} LLM calls (${meta.llm_calls?.cached ?? 0} cached)` : null]
      .filter(Boolean).join(" · ");
  return (
    <Card info="ov.log" title="Collection & analysis log" subtitle={sub}>
      {running && <div className="log-now"><span className="spinner" /> <b>Now:</b> <span dir="auto">{inv.stage ?? inv.status}</span></div>}
      <div className="log">{rows.length === 0 ? <div className="muted">No messages yet.</div> : rows.map((l, k) => (<Fragment key={k}>
        {l.earlier && !rows[k - 1]?.earlier && <div className="log-divider">Earlier runs (collection and previous analyses)</div>}
        <div className={`log-${l.level}${l.earlier ? " log-earlier" : ""}`}><span className="muted">{fmtTime(l.ts)}</span> {l.platform && <b>{l.platform}</b>} {l.message}</div></Fragment>))}</div>
    </Card>
  );
}
