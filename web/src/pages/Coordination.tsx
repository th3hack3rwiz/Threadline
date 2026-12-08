import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Account, api, Item } from "../api";
import Chart from "../components/Chart";
import { useEvidence } from "../components/Evidence";
import { ExportMenu, useInv } from "../components/Layout";
import {
  Empty, ErrorBox, InfoTip, LevelPill, Loading, Modal, PlatformBadge, Tabs, fmtLag, fmtNum, fmtTime, useAsync,
} from "../components/ui";
import { CLUSTER_COLORS, INK, OTHER, baseAxis, tooltipBase } from "../theme";

const IND_LABEL: Record<string, string> = {
  dup: "Near-identical content", sync: "Synchronised posting", amplify: "Forwarding / linking",
  avatar: "Re-used profile image", created: "Close creation dates", narrative: "Shared narratives",
};
const BEHAVIOURAL = new Set(["dup", "sync", "amplify"]);

type Pair = { account_a: number; account_b: number; score: number; indicators: Record<string, any> }; // eslint-disable-line @typescript-eslint/no-explicit-any
type ClusterT = {
  id: number; level: string; score: number; members: number[]; explanation: string; accounts: Account[]; pairs: Pair[];
  indicator_summary: { indicator_pairs: Record<string, number>; flagged_pairs: number; platforms: Record<string, number>; items: number };
};

export default function Coordination() {
  const { inv, version } = useInv();
  const [sp, setSp] = useSearchParams();
  const { data, loading, error } = useAsync(() => api.coordination(inv.id), [inv.id, version]);
  const [pair, setPair] = useState<[number, number] | null>(null);
  const [showWeak, setShowWeak] = useState(false);
  const [onlySelected, setOnlySelected] = useState(false);
  const clusters: ClusterT[] = data?.clusters ?? [];
  const selectedId = Number(sp.get("cluster") ?? 0) || clusters[0]?.id || null;
  const select = (id: number) => setSp({ cluster: String(id) }, { replace: true });

  const clusterColor = useMemo(() => {
    const m: Record<number, string> = {};
    clusters.forEach((c, i) => { m[c.id] = CLUSTER_COLORS[i] ?? OTHER; });
    return m;
  }, [clusters]);

  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!data) return null;
  const selected = clusters.find((c) => c.id === selectedId) ?? null;
  const nodes: Account[] = data.graph.nodes;
  const inScope = (id: number) => !onlySelected || !selected || selected.members.includes(id);
  const edges = data.graph.edges.filter((e: { flagged: boolean; source: number; target: number }) =>
    (showWeak || e.flagged) && inScope(e.source) && inScope(e.target));
  const used = new Set<number>(edges.flatMap((e: { source: number; target: number }) => [e.source, e.target]));
  const shownNodes = nodes.filter((n) => used.has(n.id));

  const graph = {
    tooltip: { ...tooltipBase, formatter: (p: { dataType: string; data: Record<string, unknown> }) => p.dataType === "edge"
      ? `Pair score <b>${(p.data.score as number).toFixed(2)}</b><br/>${(p.data.strong as string[]).map((s) => IND_LABEL[s]).join("<br/>") || "no strong indicator"}<br/><i>click for the evidence</i>`
      : `<b>${p.data.label_full}</b><br/>${p.data.platform} · ${p.data.items} items<br/>created ${p.data.created ?? "n/a"}${p.data.cluster ? `<br/>Cluster #${p.data.cluster} <i>(click to open)</i>` : ""}` },
    series: [{
      type: "graph", layout: "force", roam: true, draggable: true,
      force: { repulsion: 200, edgeLength: [40, 130], gravity: 0.16 }, zoom: 0.95,  // strong gravity keeps every cluster inside the frame
      label: { show: true, position: "right", fontSize: 10, color: INK.secondary, formatter: (p: { data: { name: string } }) => p.data.name },
      labelLayout: { hideOverlap: true },
      emphasis: { focus: "adjacency", lineStyle: { width: 3 }, label: { show: true, fontWeight: "bold", color: INK.primary } },
      data: shownNodes.map((n) => ({
        id: String(n.id), name: (n.display_name ?? String(n.id)).slice(0, 22), label_full: n.display_name, platform: n.platform,
        items: n.items, created: n.created_at?.slice(0, 10), cluster: n.cluster_id,
        symbol: n.platform === "youtube" ? "roundRect" : "circle",
        symbolSize: Math.max(10, Math.min(34, 8 + Math.sqrt(n.items) * 3)),
        itemStyle: { color: n.cluster_id ? clusterColor[n.cluster_id] : "#c9d1db", borderColor: "#fff", borderWidth: 1.5,
          opacity: selected && n.cluster_id !== selected.id ? 0.25 : 1 },
      })),
      links: edges.map((e: { source: number; target: number; score: number; flagged: boolean; strong: string[] }) => ({
        source: String(e.source), target: String(e.target), score: e.score, strong: e.strong, a: e.source, b: e.target,
        lineStyle: { color: e.flagged ? "#475467" : "#d0d5dd", width: e.flagged ? 1 + e.score * 3 : 1, type: e.flagged ? "solid" : "dashed",
          opacity: selected && !(selected.members.includes(e.source) && selected.members.includes(e.target)) ? 0.15 : 0.8 },
      })),
    }],
  };

  return (
    <div className="stack">
      <div className="coord-intro small"><b>{clusters.length} cluster{clusters.length === 1 ? "" : "s"}</b> · {clusters.reduce((s, c) => s + c.members.length, 0)} accounts.{" "}
        <b>Indicators are observed facts</b> (identical text, timestamps, the same image hash, forward headers, platform-reported creation
        dates). <b>Coordination is an inference</b>: a pair is flagged only when ≥ 2 independent indicators agree (≥ 1 behavioural), and
        republished reference-source content is excluded.<InfoTip k="coord.intro" />
      </div>

      {clusters.length === 0 ? <Empty>No account cluster showed two or more independent coordination indicators.</Empty> : <>
        <div className="cluster-strip" role="tablist" aria-label="Coordination clusters">
          {clusters.map((c) => (
            <button key={c.id} role="tab" aria-selected={c.id === selected?.id}
              className={`cl-chip ${c.id === selected?.id ? "active" : ""}`} onClick={() => select(c.id)}
              style={{ ["--cl" as string]: clusterColor[c.id] }}>
              <div className="row-line"><i className="dot" style={{ background: clusterColor[c.id] }} /><b>Cluster #{c.id}</b><InfoTip k="coord.cluster" />
                <span className="grow" /><LevelPill level={c.level} score={c.score} /></div>
              <div className="small muted">{c.members.length} accounts · {fmtNum(c.indicator_summary.items)} items · {c.indicator_summary.flagged_pairs} flagged pairs<InfoTip k="coord.flagged_pairs" /></div>
              <div className="cl-inds">{Object.entries(c.indicator_summary.indicator_pairs).sort((a, b) => b[1] - a[1]).map(([k]) => (
                <span key={k} className={`ind-chip ${BEHAVIOURAL.has(k) ? "beh" : ""}`} title={IND_LABEL[k]}>{IND_LABEL[k]}<InfoTip k={`ind.${k}`} /></span>))}</div>
            </button>))}
        </div>

        <div className="coord-work">
          <section className="card coord-graph">
            <header className="card-h">
              <div><h3>Account network<InfoTip k="coord.network" /></h3>
                <div className="card-sub">● Telegram · ■ YouTube · colour = cluster · thickness = pair score · click a node to open its cluster, a line for the evidence</div></div>
              <div className="card-actions col nowrap">
                <label className="check small"><input type="checkbox" checked={onlySelected} onChange={(e) => setOnlySelected(e.target.checked)} /> only selected cluster<InfoTip k="coord.only_selected" /></label>
                <label className="check small"><input type="checkbox" checked={showWeak} onChange={(e) => setShowWeak(e.target.checked)} /> show unflagged pairs<InfoTip k="coord.show_weak" /></label>
              </div>
            </header>
            {shownNodes.length ? <Chart option={graph as never} height={560} ariaLabel="Network of accounts with coordination indicators"
              onClick={(p) => {
                if (p.dataType === "edge") setPair([p.data.a, p.data.b]);
                else if (p.data?.cluster) select(p.data.cluster);
              }} /> : <Empty>No account pairs to draw.</Empty>}
          </section>
          {selected && <ClusterPanel key={selected.id} c={selected} color={clusterColor[selected.id]} onPair={(a, b) => setPair([a, b])} />}
        </div>
        {selected && <section className="card coord-timeline" style={{ borderTopColor: clusterColor[selected.id] }}>
          <header className="card-h">
            <div><h3><i className="dot" style={{ background: clusterColor[selected.id] }} /> Posting timeline — Cluster #{selected.id}<InfoTip k="coord.timeline" /></h3>
              <div className="card-sub">One row per member account, one dot per post or comment. Dots lined up vertically = accounts posting in synchrony.
                Scroll or drag the slider to zoom; click a dot to open the post.</div></div>
          </header>
          <Timeline key={selected.id} c={selected} color={clusterColor[selected.id]}
            names={rowNames(selected.accounts)} />
        </section>}
      </>}
      {pair && <PairModal a={pair[0]} b={pair[1]} onClose={() => setPair(null)} />}
    </div>
  );
}

type Tab = "summary" | "accounts" | "pairs";

function ClusterPanel({ c, color, onPair }: { c: ClusterT; color: string; onPair: (a: number, b: number) => void }) {
  const { inv } = useInv();
  const [tab, setTab] = useState<Tab>("summary");
  useEffect(() => setTab("summary"), [c.id]);
  const names = rowNames(c.accounts);
  const pairs = [...c.pairs].sort((x, y) => y.score - x.score);
  const flagged = pairs.filter((p) => p.indicators.flagged);
  const s = c.indicator_summary;
  const created = c.accounts.map((a) => a.created_at).filter(Boolean).sort() as string[];

  return (
    <section className="card coord-panel" style={{ borderTopColor: color }}>
      <header className="card-h">
        <div><h3><i className="dot" style={{ background: color }} /> Cluster #{c.id}<InfoTip k="coord.cluster" /> <LevelPill level={c.level} score={c.score} /></h3>
          <div className="card-sub">{c.members.length} accounts · {Object.entries(s.platforms).map(([p, n]) => `${p} ${n}`).join(", ")} · {fmtNum(s.items)} items</div></div>
        <div className="card-actions"><ExportMenu invId={inv.id} scope={`cluster:${c.id}`} label="Export" /></div>
      </header>
      <Tabs value={tab} onChange={setTab} options={[
        { value: "summary", label: <>Summary<InfoTip k="coord.summary" /></> },
        { value: "accounts", label: <>Accounts <span className="count">{c.accounts.length}</span><InfoTip k="col.cluster_accounts" /></> },
        { value: "pairs", label: <>Pairs <span className="count">{flagged.length}</span><InfoTip k="coord.pairs" /></> },
      ]} />
      <div className="coord-panel-body">
        {tab === "summary" && <>
          <p className="explanation">{c.explanation}</p>
          <div className="mini-stats">
            <div><b>{c.members.length}</b><span>accounts<InfoTip k="col.cluster_accounts" /></span></div>
            <div><b>{s.flagged_pairs}</b><span>flagged pairs<InfoTip k="coord.flagged_pairs" /></span></div>
            <div><b>{fmtNum(s.items)}</b><span>items posted<InfoTip k="coord.items_posted" /></span></div>
            <div><b>{created.length ? `${created[0].slice(0, 10)}` : "–"}</b><span>{created.length ? `oldest creation date (${created.length}/${c.accounts.length} exposed)` : "creation dates not exposed"}<InfoTip k="coord.oldest_created" /></span></div>
          </div>
          <h4>Indicators observed<InfoTip k="coord.indicators" /> <span className="muted small">(share of flagged pairs showing each one)</span></h4>
          <div className="ind-bars">{Object.entries(s.indicator_pairs).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
            <div key={k} className="ind-bar"><span>{IND_LABEL[k]}<InfoTip k={`ind.${k}`} />{BEHAVIOURAL.has(k) && <span className="tag beh-tag" title="Behavioural indicator">behavioural<InfoTip k="coord.behavioural" /></span>}</span>
              <span className="bar"><span style={{ width: `${(v / Math.max(1, s.flagged_pairs)) * 100}%`, background: color }} /></span><b>{v}</b></div>))}</div>
          <h4>Strongest pairs<InfoTip k="coord.pairs" /> <span className="muted small">(click for the evidence)</span></h4>
          <PairTable pairs={pairs.slice(0, 5)} names={names} onPair={onPair} />
          {pairs.length > 5 && <button className="link small" onClick={() => setTab("pairs")}>All {pairs.length} pairs →</button>}
        </>}
        {tab === "accounts" && (
          <table className="tbl"><thead><tr><th /><th>Account<InfoTip k="col.account" /></th><th>Platform<InfoTip k="col.platform" /></th><th>Created<InfoTip k="coord.created_col" /></th><th className="num">Items<InfoTip k="col.account_items" /></th></tr></thead>
            <tbody>{c.accounts.map((a) => (<tr key={a.id}>
              <td>{a.avatar_url ? <img className="avatar sm" src={a.avatar_url} alt="" /> : null}</td>
              <td dir="auto">{a.display_name}{a.url && <div className="small"><a href={a.url} target="_blank" rel="noreferrer">profile ↗</a></div>}</td>
              <td><PlatformBadge p={a.platform} /></td>
              <td className="small" title={a.created_at_source ?? ""}>{a.created_at ? a.created_at.slice(0, 10) : <span className="muted">not exposed</span>}</td>
              <td className="num">{a.items}</td></tr>))}</tbody></table>)}
        {tab === "pairs" && <PairTable pairs={pairs} names={names} onPair={onPair} />}
        <div className="muted small mt">↓ The posting timeline for this cluster is below the network.</div>
      </div>
    </section>
  );
}

function PairTable({ pairs, names, onPair }: { pairs: Pair[]; names: Record<number, string>; onPair: (a: number, b: number) => void }) {
  return (
    <table className="tbl"><thead><tr><th>Pair<InfoTip k="coord.pairs" /></th><th>Indicators<InfoTip k="coord.indicators" /></th><th className="num">Score<InfoTip k="coord.pair_score" /></th></tr></thead>
      <tbody>{pairs.map((p) => (<tr key={`${p.account_a}-${p.account_b}`} className="clickable" onClick={() => onPair(p.account_a, p.account_b)}>
        <td dir="auto" className="small">{names[p.account_a]} ↔ {names[p.account_b]}{!p.indicators.flagged && <div className="muted">not flagged<InfoTip k="coord.flagged" /></div>}</td>
        <td className="small">{(p.indicators.strong_indicators as string[]).map((s) => <span key={s} className={`ind-chip ${BEHAVIOURAL.has(s) ? "beh" : ""}`}>{IND_LABEL[s]}<InfoTip k={`ind.${s}`} /></span>)}</td>
        <td className="num">{p.score.toFixed(2)}</td></tr>))}</tbody></table>
  );
}

/** Row labels that stay distinguishable when several accounts share a display name (common in coordinated sets). */
function rowNames(accounts: Account[]): Record<number, string> {
  const count: Record<string, number> = {};
  accounts.forEach((a) => { const n = a.display_name ?? ""; count[n] = (count[n] ?? 0) + 1; });
  return Object.fromEntries(accounts.map((a) => {
    const n = a.display_name ?? String(a.id);
    if (count[a.display_name ?? ""] < 2) return [a.id, n.slice(0, 28)];
    const tag = a.handle ? `@${String(a.handle).replace(/^@/, "")}` : `#${a.id}`;
    return [a.id, `${n.slice(0, 16)}… ${tag}`.slice(0, 30)];
  }));
}

function Timeline({ c, color, names }: { c: ClusterT; color: string; names: Record<number, string> }) {
  const { inv } = useInv();
  const { open } = useEvidence();
  const { data, loading } = useAsync(() => api.items(inv.id, { page_size: 2000, sort: "time_asc", account_ids: c.members.join(",") }), [inv.id, c.id]);
  if (loading && !data) return <Loading />;
  const members = new Set(c.members);
  const posts = (data?.items ?? []).filter((i: Item) => i.account_id && members.has(i.account_id));
  const order = c.accounts.map((a) => a.id);
  const strip = {
    grid: { left: 190, right: 16, top: 10, bottom: 34 },
    tooltip: { ...tooltipBase, formatter: (p: { data: [string, number, string, number] }) => `${fmtTime(p.data[0])}<br/>${p.data[2]}<br/><i>click to open</i>` },
    xAxis: { type: "time", ...baseAxis },
    yAxis: { type: "category", data: order.map((id) => names[id] ?? String(id)), ...baseAxis, splitLine: { show: true, lineStyle: { color: "#f0f2f5" } } },
    dataZoom: [{ type: "inside", xAxisIndex: 0 }, { type: "slider", xAxisIndex: 0, height: 14, bottom: 4 }],
    series: [{ type: "scatter", symbolSize: 8, itemStyle: { color, opacity: 0.85 },
      data: posts.map((i: Item) => [i.published_at, order.indexOf(i.account_id!), (i.title || i.text || "(forward)").slice(0, 90), i.id]) }],
  };
  if (!posts.length) return <Empty>No posts by these accounts were collected.</Empty>;
  return <Chart option={strip as never} height={Math.max(220, order.length * 26 + 60)} onClick={(p) => open(p.data[3])} ariaLabel="Posting times per account" />;
}

function PairModal({ a, b, onClose }: { a: number; b: number; onClose: () => void }) {
  const { inv } = useInv();
  const { open } = useEvidence();
  const { data: p, loading, error } = useAsync(() => api.pair(inv.id, a, b), [inv.id, a, b]);
  const it = (id: number) => p?.items?.[id] as Item | undefined;
  const Mini = ({ id }: { id: number }) => {
    const x = it(id);
    if (!x) return <span className="muted">item {id}</span>;
    return <button className="mini-item" onClick={() => open(id)}><span className="muted small">{fmtTime(x.published_at)} · {x.account_name}</span><span dir="auto">{(x.title || x.text || "(forward)").slice(0, 160)}</span></button>;
  };
  return (
    <Modal open onClose={onClose} title={<>Account pair — observed indicators<InfoTip k="coord.intro" /></>} wide>
      {loading && <Loading />}
      {error ? <ErrorBox error={error} /> : null}
      {p && (() => {
        const ind = p.indicators;
        const [A, B] = p.accounts;
        return (
          <div className="pair">
            <div className="pair-head">
              {[A, B].map((x: Account) => (
                <div key={x.id} className="pair-acc">
                  {x.avatar_url ? <img className="avatar lg" src={x.avatar_url} alt="" /> : <span className="avatar lg ph">?</span>}
                  <div><b dir="auto">{x.display_name}</b><div className="small"><PlatformBadge p={x.platform} /> created {x.created_at?.slice(0, 10) ?? "n/a"}<InfoTip k="ev.account_created" /></div>
                    <div className="small muted">avatar hash<InfoTip k="ev.avatar_hash" /> <code>{x.avatar_hash ?? "–"}</code></div></div>
                </div>))}
            </div>
            <div className="pair-score">Pair score<InfoTip k="coord.pair_score" /> <b>{p.score.toFixed(2)}</b> · {ind.flagged ? <span className="pill tone-critical">Flagged: {ind.strong_indicators.length} independent indicators<InfoTip k="coord.flagged" /></span> : <span className="pill tone-neutral">Not flagged (rule not met)<InfoTip k="coord.flagged" /></span>}</div>
            <table className="tbl"><thead><tr><th>Indicator<InfoTip k="coord.indicators" /></th><th className="num">Score<InfoTip k="coord.ind_score" /></th><th>Observation<InfoTip k="coord.observation" /></th></tr></thead><tbody>
              {Object.entries(ind.scores as Record<string, number>).map(([k, v]) => (
                <tr key={k}><td>{IND_LABEL[k]}<InfoTip k={`ind.${k}`} /></td><td className="num">{v.toFixed(2)}</td><td className="small">{
                  k === "dup" ? `${ind.dup_count} near-identical post pair(s)` :
                  k === "sync" ? `${ind.sync_events} posts within the sync window on the same narrative; ≈${ind.sync_expected_by_chance} expected by chance` :
                  k === "amplify" ? `${ind.amplification_count} forward(s)/link(s)${ind.reciprocal_amplification ? ", in both directions (reciprocal)" : ""}` :
                  k === "avatar" ? (ind.avatar.length ? `perceptual-hash distance ${ind.avatar[0].hamming} (≤ 6 = same image)` : "different images / not available") :
                  k === "created" ? (ind.creation.length ? `created ${ind.creation[0].gap_days} day(s) apart (${ind.creation[0].a} / ${ind.creation[0].b})${ind.creation[0].both_recent ? ", both recently" : ""}` : "dates not close or not exposed") :
                  `${ind.shared_narratives.length} shared narrative(s)`}</td></tr>))}
            </tbody></table>
            {ind.dup_pairs.length > 0 && <><h4>Near-identical content<InfoTip k="ind.dup" /></h4>
              {ind.dup_pairs.slice(0, 4).map((pr: [number, number], k: number) => <div key={k} className="pair-row"><Mini id={pr[0]} /><Mini id={pr[1]} /></div>)}</>}
            {ind.sync_examples.length > 0 && <><h4>Synchronised posts<InfoTip k="ind.sync" /></h4>
              {ind.sync_examples.slice(0, 4).map((pr: [number, number], k: number) => {
                const x = it(pr[0]), y = it(pr[1]);
                const lag = x && y ? (new Date(y.published_at).getTime() - new Date(x.published_at).getTime()) / 1000 : 0;
                return <div key={k} className="pair-row"><Mini id={pr[0]} /><Mini id={pr[1]} /><span className="lag">Δ {fmtLag(lag)}</span></div>;
              })}</>}
            {ind.amplification.length > 0 && <><h4>Forwarding / linking<InfoTip k="ind.amplify" /></h4>
              {ind.amplification.slice(0, 6).map((x: { kind: string; item_id: number; target_item_id: number | null }, k: number) => (
                <div key={k} className="pair-row"><Mini id={x.item_id} /><span className="small">{x.kind === "forward" ? "forwards" : "links to"} →</span>{x.target_item_id ? <Mini id={x.target_item_id} /> : <span className="muted small">source post not collected</span>}</div>))}</>}
          </div>
        );
      })()}
    </Modal>
  );
}
