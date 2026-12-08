import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, Item } from "../api";
import Chart from "../components/Chart";
import { useEvidence } from "../components/Evidence";
import { useInv } from "../components/Layout";
import {
  Card, Empty, ErrorBox, EvidenceTag, Info, InfoTip, Loading, PlatformBadge, fmtLag, fmtTime, useAsync,
} from "../components/ui";
import { INK, PLATFORM_COLOR, PLATFORM_LABEL, SPIKE, STATUS, baseAxis, tooltipBase } from "../theme";

type Edge = { from_item_id: number; to_item_id: number; relation: string; evidence_level: string; basis: string; lag_seconds: number };

export default function Propagation() {
  const { inv, version } = useInv();
  const [sp, setSp] = useSearchParams();
  const [propRows, setPropRows] = useState(15);       // long investigations: largest narratives first, all on request
  const nid = Number(sp.get("narrative") ?? 0) || null;
  const { data, loading, error } = useAsync(() => api.propagation(inv.id), [inv.id, version]);
  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!data) return null;
  const rows = data.narratives as { narrative_id: number; title: string; size: number; earliest: any; started_before_window?: boolean; first_by_platform: Record<string, { id: number; published_at: string; account: string }> }[]; // eslint-disable-line @typescript-eslint/no-explicit-any
  const counts: Record<string, number> = {};
  (data.edge_counts ?? []).forEach((e: { relation: string; evidence_level: string; n: number }) => { counts[`${e.relation}/${e.evidence_level}`] = e.n; });
  const confirmed = Object.entries(counts).filter(([k]) => k.endsWith("confirmed")).reduce((s, [, v]) => s + v, 0);
  const inferred = Object.entries(counts).filter(([k]) => k.endsWith("inferred")).reduce((s, [, v]) => s + v, 0);

  return (
    <div className="stack">
      <Info><b>Earliest observed</b> means the earliest item in the collected data — the true originator may be outside the collection
        (earlier posts, private groups, deleted content, other platforms). <b>Confirmed</b> links come from explicit platform evidence
        (Telegram forward headers, links to another collected post or video). <b>Inferred</b> links rest on text similarity and timing only.
        <span className="ml">Links in this investigation: <b>{confirmed}</b> confirmed · <b>{inferred}</b> inferred.</span><InfoTip k="prop.intro" /></Info>
      <Card info="prop.table" title="Cross-platform appearance by narrative" subtitle="Select a narrative to trace its propagation">
        <div className="tbl-scroll"><table className="tbl">
          <thead><tr><th>Narrative<InfoTip k="nav.narratives" /></th><th className="num">Items<InfoTip k="col.items" /></th><th>Earliest observed<InfoTip k="prop.earliest" /></th><th>First on Telegram<InfoTip k="prop.first_tg" /></th><th>First on YouTube<InfoTip k="prop.first_yt" /></th><th>Cross-platform lag<InfoTip k="prop.lag" /></th></tr></thead>
          <tbody>{rows.slice(0, propRows).map((r) => {
            const t = r.first_by_platform.telegram, y = r.first_by_platform.youtube;
            const lag = t && y ? (new Date(y.published_at).getTime() - new Date(t.published_at).getTime()) / 1000 : null;
            return (
              <tr key={r.narrative_id} className={`clickable ${nid === r.narrative_id ? "selected" : ""}`} onClick={() => setSp({ narrative: String(r.narrative_id) })}>
                <td dir="auto">{r.title}</td><td className="num">{r.size}</td>
                <td className="small">{r.earliest ? <>{fmtTime(r.earliest.published_at)}<br /><PlatformBadge p={r.earliest.platform} /> <span dir="auto">{r.earliest.display_name}</span>
                  {r.started_before_window && <div><span className="tag tag-edge" title="The earliest collected post is within 6 hours of the start of the date range: the narrative was probably already circulating before it. Widen the date range to find where it began.">began before the date range?<InfoTip k="prop.edge" /></span></div>}</> : "–"}</td>
                <td className="small">{t ? <>{fmtTime(t.published_at)}<br /><span dir="auto">{t.account}</span></> : <span className="muted">not observed</span>}</td>
                <td className="small">{y ? <>{fmtTime(y.published_at)}<br /><span dir="auto">{y.account}</span></> : <span className="muted">not observed</span>}</td>
                <td className="small">{lag === null ? "–" : `${lag >= 0 ? "Telegram → YouTube" : "YouTube → Telegram"} after ${fmtLag(lag)}`}</td>
              </tr>);
          })}</tbody>
        </table></div>
        {rows.length > propRows && <button className="link show-more" onClick={() => setPropRows(rows.length)}>
          Show all {rows.length} narratives ({rows.length - propRows} more)</button>}
      </Card>
      {nid ? <NarrativePropagation nid={nid} /> : <Empty>Select a narrative above.</Empty>}
    </div>
  );
}

function NarrativePropagation({ nid }: { nid: number }) {
  const { inv } = useInv();
  const { open } = useEvidence();
  const { data, loading, error } = useAsync(() => api.propagation(inv.id, nid), [inv.id, nid]);
  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!data) return null;
  const items: Record<string, Item> = data.items;
  const edges: Edge[] = data.edges;
  const origin = data.origin.earliest_observed?.[0];
  // Lanes: accounts grouped by platform (Telegram first), ordered by first appearance
  const its = Object.values(items).sort((a, b) => a.published_at.localeCompare(b.published_at));
  if (origin && !items[origin.id]) its.unshift({ ...origin, account_name: origin.display_name } as Item);
  const laneKey = (i: Item) => `${i.platform}|${i.account_name ?? "unknown"}`;
  const lanes: string[] = [];
  for (const p of ["telegram", "youtube"]) its.filter((i) => i.platform === p).forEach((i) => { if (!lanes.includes(laneKey(i))) lanes.push(laneKey(i)); });
  const lanesShown = lanes.slice(0, 40);
  const y = (i: Item) => lanesShown.indexOf(laneKey(i));
  const pos = (id: number) => { const i = items[id]; return i && y(i) >= 0 ? [i.published_at, y(i)] : null; };
  const lineData = (level: string) => edges.filter((e) => e.evidence_level === level).map((e) => {
    const a = pos(e.from_item_id), b = pos(e.to_item_id);
    return a && b ? { coords: [a, b], edge: e } : null;
  }).filter(Boolean);

  const map = {
    grid: { left: 190, right: 20, top: 30, bottom: 50 },
    legend: { top: 0, left: 190, itemGap: 22, itemWidth: 14, textStyle: { color: INK.secondary }, data: ["Telegram", "YouTube", "Confirmed link", "Inferred link"] },
    tooltip: { ...tooltipBase },
    xAxis: { type: "time", ...baseAxis },
    yAxis: { type: "category", data: lanesShown.map((l) => { const [p, n] = l.split("|"); return `${p === "telegram" ? "●" : "■"} ${n.slice(0, 24)}`; }),
      ...baseAxis, axisLabel: { color: INK.secondary, fontSize: 10 }, splitLine: { show: true, lineStyle: { color: "#f2f4f7" } } },
    dataZoom: [{ type: "inside", xAxisIndex: 0 }, { type: "slider", xAxisIndex: 0, height: 14, bottom: 8 }],
    series: [
      { name: "Confirmed link", type: "lines", coordinateSystem: "cartesian2d", z: 2,
        lineStyle: { color: "#344054", width: 1.6, opacity: 0.85 }, symbol: ["none", "arrow"], symbolSize: 7,
        data: lineData("confirmed"), tooltip: { formatter: (p: { data: { edge: Edge } }) => `<b>Confirmed ${p.data.edge.relation}</b><br/>${p.data.edge.basis}<br/>lag ${fmtLag(p.data.edge.lag_seconds)}` } },
      { name: "Inferred link", type: "lines", coordinateSystem: "cartesian2d", z: 1,
        lineStyle: { color: "#98a2b3", width: 1, type: "dashed", opacity: 0.7 }, symbol: ["none", "arrow"], symbolSize: 6,
        data: lineData("inferred"), tooltip: { formatter: (p: { data: { edge: Edge } }) => `<b>Inferred (${p.data.edge.relation.replace("_", " ")})</b><br/>${p.data.edge.basis}` } },
      ...["telegram", "youtube"].map((p) => ({
        name: PLATFORM_LABEL[p], type: "scatter", z: 3, symbol: p === "telegram" ? "circle" : "roundRect", symbolSize: 10,
        itemStyle: { color: PLATFORM_COLOR[p], borderColor: "#fff", borderWidth: 1 },
        data: its.filter((i) => i.platform === p && y(i) >= 0).map((i) => ({ value: [i.published_at, y(i)], id: i.id, txt: (i.title || i.text || "(forward)").slice(0, 120),
          itemStyle: origin && i.id === origin.id ? { color: STATUS.critical, borderColor: INK.primary, borderWidth: 2 } : undefined, symbolSize: origin && i.id === origin.id ? 16 : 10 })),
        tooltip: { formatter: (q: { data: { value: [string, number]; txt: string; id: number } }) => `${fmtTime(q.data.value[0])}${origin && q.data.id === origin.id ? " · <b>earliest observed</b>" : ""}<br/>${q.data.txt}` },
      })),
    ],
  };
  const timeline = {
    grid: { left: 40, right: 16, top: 30, bottom: 28 },
    legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: INK.secondary } },
    tooltip: { ...tooltipBase, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "time", ...baseAxis, splitLine: { show: false } },
    yAxis: { type: "value", ...baseAxis, minInterval: 1 },
    series: [...["telegram", "youtube"].map((p) => ({ name: PLATFORM_LABEL[p], type: "bar", stack: "t", barMaxWidth: 14,
      itemStyle: { color: PLATFORM_COLOR[p], borderColor: "#fff", borderWidth: 1 },
      data: data.timeline_hourly.map((h: Record<string, number | string>) => [h.t, h[p] ?? 0]) })),
      ...(data.spikes.length ? [{ name: "Spike", type: "scatter", symbol: "triangle", symbolSize: 11, itemStyle: { color: SPIKE },
        data: data.spikes.map((s: { bucket_start: string; count: number }) => [s.bucket_start, s.count]) }] : [])],
  };
  const sorted = [...edges].sort((a, b) => (a.evidence_level === b.evidence_level ? a.lag_seconds - b.lag_seconds : a.evidence_level === "confirmed" ? -1 : 1));
  return (
    <div className="stack">
      <div className="grid-2">
        <Card info="prop.origin_card" title="Earliest observed item" subtitle="Earliest in the collected data — not necessarily the original creator">
          {origin ? <button className="origin-box" onClick={() => open(origin.id)}>
            <div className="small muted">{fmtTime(origin.published_at)} · <PlatformBadge p={origin.platform} /></div>
            <div><b dir="auto">{origin.display_name}</b>{origin.created_at && <span className="muted small"> · account created {origin.created_at.slice(0, 10)}</span>}</div>
            <div dir="auto">{origin.title ? <b>{origin.title} </b> : null}{origin.text}</div>
            {origin.url && <div className="small"><a href={origin.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>{origin.url}</a></div>}
          </button> : <Empty>No items.</Empty>}
          {data.origin.started_before_window && <div className="callout mt small">⚠ This post is within 6 hours of the start of the
            date range, so the narrative was probably <b>already circulating before the range began</b>. Its true starting point is
            earlier than the collected data — widen the date range (Re-collect) to trace where it began.</div>}
          {data.origin.earliest_observed.length > 1 && <div className="small muted mt">Next earliest<InfoTip k="prop.earliest" />: {data.origin.earliest_observed.slice(1).map((e: { id: number; published_at: string; display_name: string }) => (
            <button key={e.id} className="link" onClick={() => open(e.id)}>{fmtTime(e.published_at)} · {e.display_name}</button>))}</div>}
        </Card>
        <Card info="prop.volume" title="Volume and spikes" subtitle="Items per hour · ▲ significant spike">
          <Chart option={timeline as never} height={200} ariaLabel="Hourly volume" />
        </Card>
      </div>
      <Card info="prop.map" title="Propagation map" subtitle="Each row is an account (● Telegram, ■ YouTube); red marker = earliest observed item; solid arrows = confirmed, dashed = inferred. Click a point for the evidence record.">
        {edges.length || its.length ? <Chart option={map as never} height={Math.max(260, lanesShown.length * 20 + 90)} ariaLabel="Propagation map"
          onClick={(p) => { if (p.data?.id) open(p.data.id); }} /> : <Empty>No propagation links.</Empty>}
        {lanes.length > lanesShown.length && <div className="muted small">Showing the first {lanesShown.length} of {lanes.length} accounts.</div>}
      </Card>
      <Card info="prop.links" title={`Propagation links (${edges.length})`}>
        <table className="tbl"><thead><tr><th>Evidence<InfoTip k="prop.evidence" /></th><th>Relation<InfoTip k="prop.relation" /></th><th>From<InfoTip k="prop.from_to" /></th><th>To<InfoTip k="prop.from_to" /></th><th>Lag<InfoTip k="prop.lag_col" /></th><th>Basis<InfoTip k="prop.basis" /></th></tr></thead>
          <tbody>{sorted.slice(0, 80).map((e, k) => {
            const f = items[e.from_item_id], t = items[e.to_item_id];
            return (<tr key={k}><td><EvidenceTag level={e.evidence_level} /></td><td>{e.relation.replace("_", " ")}</td>
              <td className="small"><button className="link" onClick={() => open(e.from_item_id)}>{f ? <><PlatformBadge p={f.platform} /> {f.account_name}</> : `#${e.from_item_id}`}</button></td>
              <td className="small"><button className="link" onClick={() => open(e.to_item_id)}>{t ? <><PlatformBadge p={t.platform} /> {t.account_name}</> : `#${e.to_item_id}`}</button></td>
              <td>{fmtLag(e.lag_seconds)}</td><td className="small">{e.basis}</td></tr>);
          })}</tbody></table>
        {sorted.length > 80 && <div className="muted small">+{sorted.length - 80} more in the CSV export (propagation.csv).</div>}
      </Card>
    </div>
  );
}
