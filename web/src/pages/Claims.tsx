import { ReactNode, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, Claim, Evidence, Narrative } from "../api";
import { EvidenceDoc, ItemCard, stanceLabel, stanceTone, useEvidence } from "../components/Evidence";
import { ExportMenu, useInv } from "../components/Layout";
import { Empty, ErrorBox, Info, InfoTip, Loading, VerdictPill, fmtTime, useAsync } from "../components/ui";
import { VERDICT, VERDICT_ORDER } from "../theme";
import { AssessmentTag } from "./Narratives";

const BUCKET_ORDER = ["misleading", "pushback", "unverified", "partly", "supported", "opinion", "none", "side", "offtopic"];

export default function Claims() {
  const { inv, version } = useInv();
  const [sp, setSp] = useSearchParams();
  const verdict = sp.get("verdict") ?? "";
  const focus = Number(sp.get("focus") ?? 0);
  const narr = Number(sp.get("narrative") ?? 0);
  const [narrRows, setNarrRows] = useState(12);       // long investigations: show the worst narratives first, more on request
  const [claimRows, setClaimRows] = useState(25);
  const { data, loading, error } = useAsync(() => api.claims(inv.id), [inv.id, version]);
  const { data: narrs } = useAsync(() => api.narratives(inv.id), [inv.id, version]);
  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  const all = data ?? [];
  const counts: Record<string, number> = {};
  all.forEach((c) => { counts[c.verdict] = (counts[c.verdict] ?? 0) + 1; });
  const wanted = verdict ? verdict.split(",") : [];
  const byNarr = new Map<number, Narrative>((narrs ?? []).map((n) => [n.id, n]));
  const shown = all.filter((c) => (!wanted.length || wanted.includes(c.verdict)) && (!narr || c.narrative_id === narr));
  const assessed = (narrs ?? []).filter((n) => n.assessment && n.assessment.bucket !== "none")
    .sort((a, b) => BUCKET_ORDER.indexOf(a.assessment!.bucket) - BUCKET_ORDER.indexOf(b.assessment!.bucket) || b.size - a.size);
  const setParam = (k: string, v: string | null) => { const q = new URLSearchParams(sp); if (v) q.set(k, v); else q.delete(k); q.delete("focus"); setSp(q); };
  const meta = inv.analysis_meta?.claims ?? {};

  return (
    <div className="stack">
      <Info>Verdicts come from explicit rules over <b>retrieved evidence</b>: published fact-checks ({meta.factcheck_source ?? "—"}),
        independent news reporting ({meta.news_source && meta.news_source !== "off" ? meta.news_source : "off"}; at least two outlets
        must report a claim as fact) and statements by designated reference sources ({meta.reference_sources ?? 0} account(s)). Stance towards each evidence document is
        determined by {inv.analysis_meta?.engine?.llm_provider ? <>the NVIDIA hosted model <b>{inv.analysis_meta.engine.llm_model}</b> (free trial endpoint), which reads only the retrieved documents and must quote them verbatim (quotes are machine-verified), with rule checks on top</>
          : "a lexical heuristic"}.
        An LLM's opinion is never evidence: without a document, a claim gets <b>Insufficient Information</b> — which does not mean false.<InfoTip k="claims.how" /></Info>
      {assessed.length > 0 && <details className="card narr-verdicts" open={!narr}>
        <summary><b>Narrative verdicts</b><InfoTip k="claims.narr_verdicts" /> <span className="muted small">— {assessed.length} narratives with assessed claims · each narrative's verdict follows from its claims (click one to see them)</span></summary>
        <table className="tbl"><thead><tr><th>Verdict<InfoTip k="col.narrative_verdict" /></th><th>Narrative<InfoTip k="nav.narratives" /></th><th className="num">Items<InfoTip k="col.items" /></th><th>Claims<InfoTip k="claims.counts" /></th></tr></thead>
          <tbody>{assessed.slice(0, narrRows).map((n) => (
            <tr key={n.id} className={n.id === narr ? "sel" : ""}>
              <td><AssessmentTag a={n.assessment!} /></td>
              <td dir="auto"><button className="link narr-v-title" title={n.assessment!.summary} onClick={() => setParam("narrative", n.id === narr ? null : String(n.id))}>{n.title}</button></td>
              <td className="num">{n.size}</td>
              <td className="small">{VERDICT_ORDER.filter((v) => n.assessment!.counts[v]).map((v) => (
                <span key={v} className="vcount" title={v}><i style={{ background: VERDICT[v].color }} />{n.assessment!.counts[v]}</span>))}</td>
            </tr>))}</tbody></table>
        {assessed.length > narrRows && <button className="link show-more" onClick={() => setNarrRows(assessed.length)}>
          Show all {assessed.length} narratives ({assessed.length - narrRows} more)</button>}
      </details>}
      {narr > 0 && byNarr.get(narr) && <div className="narr-filter-bar">
        <span>Showing claims of <AssessmentTag a={byNarr.get(narr)!.assessment!} /> <Link to={`/inv/${inv.id}/narratives/${narr}`} dir="auto"><b>{byNarr.get(narr)!.title}</b></Link></span>
        <button className="link" onClick={() => setParam("narrative", null)}>✕ show all narratives</button>
        <p className="small">{byNarr.get(narr)!.assessment!.summary}</p></div>}
      <div className="verdict-filter">
        <span className="filter-lbl">Verdict<InfoTip k="claims.filter" /></span>
        <button className={!verdict ? "active" : ""} onClick={() => setParam("verdict", null)}>All <b>{all.length}</b></button>
        {VERDICT_ORDER.filter((v) => v !== "Unverified" || counts[v]).map((v) => (
          <button key={v} className={wanted.includes(v) ? "active" : ""} onClick={() => setParam("verdict", v)} disabled={!counts[v]}>
            <i style={{ background: VERDICT[v].color }} />{v}<InfoTip k={`verdict.${v}`} /> <b>{counts[v] ?? 0}</b></button>))}
      </div>
      {shown.length === 0 ? <Empty>No claims{verdict ? ` with verdict “${wanted.join(" / ")}”` : ""}.</Empty> :
        <>{shown.slice(0, focus ? shown.length : claimRows).map((c) => <ClaimCard key={c.id} c={c} focused={c.id === focus} narrative={byNarr.get(c.narrative_id ?? -1)} />)}
          {!focus && shown.length > claimRows && <button className="show-more-btn" onClick={() => setClaimRows(claimRows + 25)}>
            Show {Math.min(25, shown.length - claimRows)} more claims ({claimRows} of {shown.length} shown)</button>}</>}
    </div>
  );
}

function ClaimCard({ c, focused, narrative }: { c: Claim; focused: boolean; narrative?: Narrative }) {
  const { inv } = useInv();
  const { open } = useEvidence();
  const [expanded, setExpanded] = useState(focused);
  const [detail, setDetail] = useState<Claim | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (focused) ref.current?.scrollIntoView({ behavior: "smooth", block: "center" }); }, [focused]);
  useEffect(() => { if (expanded && !detail) api.claim(inv.id, c.id).then(setDetail); }, [expanded]); // eslint-disable-line

  const decisive = c.evidence.filter((e) => e.kind !== "corpus_contradiction");
  const context = c.evidence.filter((e) => e.kind === "corpus_contradiction");
  return (
    <div ref={ref} className={`card claim-card ${focused ? "focused" : ""}`} style={{ borderLeftColor: VERDICT[c.verdict]?.color }}>
      <div className="claim-top">
        <VerdictPill v={c.verdict} />
        <span className="conf">
          Confidence<InfoTip k="narr.confidence" />: <b>{c.confidence_label}</b> <span className="confbar"><span style={{ width: `${c.confidence * 100}%` }} /></span> {c.confidence.toFixed(2)}</span>
        <span className="muted small">appears in {c.item_ids.length} item(s)<InfoTip k="claim.appears_in" /></span>
        {!c.check_worthy && <span className="tag">not check-worthy<InfoTip k="claim.not_checkworthy" /></span>}
        <span className="grow" />
        <ExportMenu invId={inv.id} scope={`claim:${c.id}`} label="Export" />
      </div>
      <h3 className="claim-text" dir="auto">{c.text}<InfoTip k="claim.text" /></h3>
      {c.narrative_title && <div className="small muted claim-narr">Narrative<InfoTip k="col.narrative_verdict" />: {narrative?.assessment && <AssessmentTag a={narrative.assessment} />}<Link to={`/inv/${inv.id}/narratives/${c.narrative_id}`} dir="auto">{c.narrative_title}</Link></div>}
      <p className="explanation">{c.explanation}<InfoTip k="claim.explanation" /></p>
      {c.framing_flags.length > 0 && (
        <div className="framing">Framing indicators<InfoTip k="claim.framing" />: {c.framing_flags.map((f) => (
          <span key={f.flag} className="tag tag-framing" title={`Detected by ${f.method}`}>{f.flag.replace(/_/g, " ")}{f.triggers.length > 0 && <>: <i dir="auto">{f.triggers.join(", ")}</i></>}</span>))}</div>)}
      {decisive.length > 0 ? (
        <table className="tbl ev-table">
          <thead><tr><th>Evidence<InfoTip k="claim.evidence" /></th><th>Stance<InfoTip k="claim.stance" /></th><th>Source<InfoTip k="claim.source" /></th></tr></thead>
          <tbody>{decisive.map((e, k) => <EvRow key={k} e={e} onOpen={open} ctx={{ claim: c.text, narrative: c.narrative_title, extraction: c.extraction_method, verdict: c.verdict }} />)}</tbody>
        </table>
      ) : <div className="muted small">No evidence document addressing this claim was found.<InfoTip k="claim.evidence" /></div>}
      {context.length > 0 && <details className="ctx"><summary>{context.length} conflicting statement(s) in the collected content (context only — not used for the verdict)<InfoTip k="claim.context" /></summary>
        <table className="tbl"><tbody>{context.map((e, k) => <EvRow key={k} e={e} onOpen={open} ctx={{ claim: c.text, narrative: c.narrative_title, extraction: c.extraction_method, verdict: c.verdict }} />)}</tbody></table></details>}
      <button className="link" onClick={() => setExpanded((x) => !x)}>{expanded ? "▾ Hide" : "▸ Show"} items containing this claim</button>
      {expanded && (detail ? <div className="item-list mt">{detail.items?.slice(0, 12).map((it) => <ItemCard key={it.id} it={it} compact />)}
        {(detail.items?.length ?? 0) > 12 && <div className="muted small">+{(detail.items?.length ?? 0) - 12} more in the JSON export</div>}</div> : <Loading />)}
      <div className="muted small mt">Extraction: {c.extraction_method} · Assessment: {c.assessment_method}<InfoTip k="claim.methods" /></div>
    </div>
  );
}

function EvRow({ e, onOpen, ctx }: { e: Evidence; onOpen: (id: number) => void; ctx: EvidenceDoc["context"] }) {
  const { openDoc } = useEvidence();
  // The evidence title always opens a card: the collected record when we have it, else the document card.
  const Title = ({ children }: { children: ReactNode }) => e.item_id
    ? <button className="ev-link" onClick={() => onOpen(e.item_id!)} title="Open the collected record">{children}</button>
    : <button className="ev-link" onClick={() => openDoc({ ...e, context: ctx })} title="Open the evidence document">{children}</button>;
  return (
    <tr className={e.decisive === false && e.agrees_with_verdict === false ? "outweighed" : ""}>
      <td dir="auto">
        {e.kind === "fact_check" && <><span className="tag tag-fc">Fact-check<InfoTip k="ev.kind.fact_check" /></span> <Title><b>{e.title}</b></Title><div className="small">Rating: <b>{e.rating}</b> · reviewed claim: “{e.reviewed_claim}”</div></>}
        {e.kind === "reference_source" && <><span className="tag tag-ref">Reference source<InfoTip k="ev.kind.reference_source" /></span> <Title>“{e.quote}”</Title></>}
        {e.kind === "news_report" && <><span className="tag tag-news">News report<InfoTip k="ev.kind.news_report" /></span> <Title><b>{e.title}</b></Title>
          {e.quote && <div className="small">Basis: “{e.quote}”</div>}</>}
        {e.kind === "corpus_contradiction" && <><span className="tag">Collected content<InfoTip k="ev.kind.corpus" /></span> <Title>“{e.quote}”</Title></>}
        {e.is_synthetic && <span className="tag tag-synthetic">SYNTHETIC<InfoTip k="tag.synthetic" /></span>}
        {e.decisive && <span className="tag tag-decisive" title="This evidence tier decided the verdict">decisive<InfoTip k="ev.decisive" /></span>}
        {e.decisive === false && e.agrees_with_verdict === false && <span className="tag" title="Weaker evidence that disagreed with the deciding evidence">outweighed<InfoTip k="ev.outweighed" /></span>}
      </td>
      <td><span className={`pill tone-${stanceTone(e.stance)}`}>{stanceLabel(e)}<InfoTip k="claim.stance" /></span><div className="small muted">{e.stance_method}</div></td>
      <td className="small"><span dir="auto">{e.source_name}</span>{e.date && <div className="muted">{fmtTime(e.date)}</div>}
        {e.item_id && e.url && <div><a href={e.url} target="_blank" rel="noreferrer">on {e.url.includes("youtube.") ? "YouTube" : e.url.includes("t.me") ? "Telegram" : "source site"} ↗</a></div>}</td>
    </tr>
  );
}
