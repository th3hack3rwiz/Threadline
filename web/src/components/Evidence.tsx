import { createContext, ReactNode, useCallback, useContext, useState } from "react";
import { api, Item } from "../api";
import {
  EvidenceTag, ITEM_TYPE_LABEL, InfoTip, Loading, Modal, PlatformBadge, SyntheticTag, VerdictPill, fmtLag, fmtNum, fmtTime, useAsync,
} from "./ui";

/** An evidence document that is not a collected item (news headline from Google/Bing News RSS or GDELT, fact-check,
 * reference source). Only its metadata is stored, so the card shows that and links out on request. */
export type EvidenceDoc = {
  kind?: string; title?: string | null; source_name?: string | null; name?: string | null; outlet?: string | null;
  url?: string | null; date?: string | null; stance?: string | null; stance_method?: string | null; quote?: string | null;
  snippet?: string | null; article_excerpt?: string | null; rating?: string | null; reviewed_claim?: string | null; claimant?: string | null;
  origin?: string | null; recognised?: boolean; decisive?: boolean | null; role?: string;
  agrees_with_verdict?: boolean | null; match_score?: number;
  search?: { how: string; query?: string; engine?: string; from?: string; to?: string; candidates?: number; pool?: number; claim_query?: string; via?: string } | null;
  /** where the card was opened from: the claim this document was retrieved for */
  context?: { claim?: string; narrative?: string | null; extraction?: string | null; verdict?: string };
};

/** Human wording of a document's stance towards the claim. */
export function stanceLabel(e: { kind?: string; stance?: string | null; decisive?: boolean | null; stance_method?: string | null }): string {
  const st = e.stance ?? "";
  // "allegation / denial" only when the judge (or the hedge rule) said so; other "mentions" are related reports
  const alleg = /allegation or denial|hedges the claim/.test(e.stance_method ?? "");
  if (e.kind === "news_report" && st === "mentions" && /different figure/.test(e.stance_method ?? "")) return "different figure";
  if (e.kind === "news_report")
    return ({ supports: "reports as fact", contradicts: e.decisive ? "reports otherwise" : "may differ (low reliability)",
      mentions: alleg ? "reports allegation / denial" : "related, does not decide", misattributed: "about a different person/entity",
      undermines: "reports officials found no evidence" } as Record<string, string>)[st] ?? st.replace(/_/g, " ");
  return st.replace(/_/g, " ");
}
export const stanceTone = (st?: string | null) =>
  st === "contradicts" ? "critical" : st === "supports" ? "good" : st === "partially_supports" || st === "undermines" ? "serious" : "neutral";

type Ctx = { open: (itemId: number) => void; openDoc: (d: EvidenceDoc) => void };
const EvidenceCtx = createContext<Ctx>({ open: () => {}, openDoc: () => {} });
export const useEvidence = () => useContext(EvidenceCtx);

export function EvidenceProvider({ invId, children }: { invId: number; children: ReactNode }) {
  const [itemId, setItemId] = useState<number | null>(null);
  const [doc, setDoc] = useState<EvidenceDoc | null>(null);
  const open = useCallback((id: number) => { setDoc(null); setItemId(id); }, []);
  const openDoc = useCallback((d: EvidenceDoc) => { setItemId(null); setDoc(d); }, []);
  return (
    <EvidenceCtx.Provider value={{ open, openDoc }}>
      {children}
      {itemId !== null && <ItemModal invId={invId} itemId={itemId} onClose={() => setItemId(null)} onOpen={setItemId} />}
      {doc && <DocModal d={doc} onClose={() => setDoc(null)} />}
    </EvidenceCtx.Provider>
  );
}

const KIND_LABEL: Record<string, string> = { news_report: "News report", fact_check: "Fact-check",
  reference_source: "Reference source", corpus_contradiction: "Collected content" };
const ORIGIN_LABEL: Record<string, string> = { google_news: "Google News RSS search", bing_news: "Bing News RSS search",
  gdelt: "GDELT news search", collected: "a trusted outlet's post in the collected data" };

const KIND_INFO: Record<string, string> = { news_report: "ev.kind.news_report", fact_check: "ev.kind.fact_check",
  reference_source: "ev.kind.reference_source", corpus_contradiction: "ev.kind.corpus" };

/** "llm:nvidia/nemotron-3-ultra-550b-a55b (headline quote verified)" -> who made the stance judgement, in words */
function judgeName(m?: string | null): string {
  if (!m) return "the stance judge";
  const model = m.match(/^llm:([^\s(]+)/)?.[1];
  if (model) return `the AI judge (${model.replace(/^nvidia\//, "NVIDIA ")})`;
  if (m.startsWith("rule")) return "a deterministic rule";
  if (m.startsWith("heuristic")) return "a word-overlap rule (no AI was available)";
  if (m.startsWith("published")) return "the fact-checker's own published rating";
  return m;
}
const fmtDay = (d?: string) => (d ? new Date(d + "T00:00:00Z").toLocaleDateString([], { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" }) : "?");

/** Step-by-step account of how this document came to be attached to the claim. */
function WhyHere({ d, via }: { d: EvidenceDoc; via: string | null }) {
  const c = d.context ?? {};
  const s = d.search;
  const aiExtract = c.extraction?.startsWith("llm:") ? `the AI (${c.extraction.slice(4).replace(/^nvidia\//, "NVIDIA ")})` : c.extraction === "deterministic" ? "a sentence rule (no AI)" : "the AI";
  const steps: ReactNode[] = [];
  if (c.narrative) steps.push(<>Posts in the narrative <b dir="auto">“{c.narrative}”</b> were grouped together because they say similar things (meaning-based clustering of the collected posts).</>);
  if (c.claim) steps.push(<>{c.narrative ? "From that narrative's most representative posts, " : ""}{aiExtract} extracted the factual claim <b dir="auto">“{c.claim}”</b>.
    It was classed as a checkable fact (not an opinion or joke), so Threadline looked for evidence about it.</>);
  if (d.kind === "fact_check") {
    steps.push(<>Threadline queried the Google Fact Check Tools API{s?.query ? <> with the keywords <code>{s.query}</code></> : null} and with the investigation's topic terms.
      This is an automatic search step; no AI chooses which documents are searched for.</>);
    steps.push(<>This published review{d.reviewed_claim ? <> (of “{d.reviewed_claim}”)</> : null} was matched to the claim{d.match_score != null ? <> (similarity {d.match_score.toFixed(2)})</> : null}
      {d.stance_method?.startsWith("llm") || d.stance_method?.startsWith("published") ? "; the evidence judge confirmed it reviews the same assertion" : ""}.</>);
  } else if (s?.how === "per_claim" || s?.how === "per_narrative") {
    steps.push(<>Threadline searched <b>{s.engine?.includes("GDELT") ? "the GDELT news index" : "Google News and Bing News"}</b> {s.how === "per_narrative" ? "once for the whole narrative " : ""}with the keywords <code>{s.query}</code>
      {s.from && <>, for articles published {fmtDay(s.from)} – {s.to ? fmtDay(s.to) : "the run date"} (30 days before the date range to 7 days after it)</>}.
      The keywords were proposed by the AI when it extracted the claim (or, without one, built from the claim's names and words).
      The search itself is an automatic step: the AI does not search, it only judges the results.</>);
    steps.push(<>Of the results (and of the headlines found for the investigation's other claims), the up to 12 headlines whose wording is most similar to the claim (TF-IDF similarity ≥ 0.1) were passed on{s.candidates ? <> ({s.candidates} for this claim)</> : null}. This headline from {d.source_name || d.outlet || d.name} was one of them.</>);
  } else if (s?.how === "shared_pool") {
    steps.push(<>This headline was found by the {s.engine?.includes("GDELT") ? "GDELT" : "Google News / Bing News"} search for {s.via === "narrative_title" ? <>the <b>title of a fact-checked narrative</b> of this investigation</> : s.via === "challenge" ? <><b>denials and debunks</b> of claims about this subject (Threadline adds words such as “false”, “denies”, “no evidence”, “fact check” to the claim's keywords, because plain searches mostly return coverage that repeats an allegation)</> : <><b>another claim</b> of this investigation</>} (keywords <code>{s.query}</code>).
      Every claim is compared with all {s.pool ? <>{s.pool} </> : null}headlines found in the investigation, not only with its own search results, because claims about one story often share the decisive report{s.claim_query ? <> (this claim's own keywords were <code>{s.claim_query}</code>)</> : null}.</>);
    steps.push(<>The up to 12 headlines most similar to the claim (TF-IDF similarity ≥ 0.1) were passed to the judge{s.candidates ? <> ({s.candidates} for this claim)</> : null}. This headline from {d.source_name || d.outlet || d.name} was one of them.</>);
  } else if (d.kind === "news_report") {
    steps.push(<>This headline was found {via ? <>via {via}</> : "by the news search"} for this claim. The exact keywords were not recorded by the analysis run that produced it (re-analyse to record them).</>);
  }
  if (d.stance) steps.push(<>{judgeName(d.stance_method)[0].toUpperCase() + judgeName(d.stance_method).slice(1)} compared the headline with the claim and judged it
    <b> {stanceLabel(d)}</b>. Headlines judged unrelated are dropped, so being listed here means it is about the claim.
    {d.stance_method?.includes("quote verified") ? " The judge had to quote the exact words of the headline it relied on, and the quote was checked." : ""}</>);
  const role = d.decisive ? <>It is one of the documents that <b>decided the verdict</b>{c.verdict ? <> (“{c.verdict}”)</> : null}.</>
    : d.agrees_with_verdict === false ? <>It disagreed with stronger evidence and was <b>outweighed</b>; it is shown for transparency.</>
    : d.role ? <>Role: {d.role}.</> : <>It is shown as context for the verdict.</>;
  steps.push(role);
  return (
    <div className="why-here">
      <div className="why-h">Why this document is here<InfoTip k="ev.doc.why" /></div>
      <ol>{steps.map((x, k) => <li key={k}>{x}</li>)}</ol>
    </div>
  );
}

function DocModal({ d, onClose }: { d: EvidenceDoc; onClose: () => void }) {
  const outlet = d.source_name || d.outlet || d.name || "–";
  let host = "";
  try { host = d.url ? new URL(d.url).hostname.replace(/^www\./, "") : ""; } catch { /* not a URL */ }
  const isNewsFeed = host === "news.google.com" || host.endsWith("bing.com");
  const origin = d.origin ?? (host === "news.google.com" ? "google_news" : host.endsWith("bing.com") ? "bing_news" : null);
  const via = d.kind === "fact_check" ? "Google Fact Check Tools API" : origin ? ORIGIN_LABEL[origin] ?? origin : null;
  return (
    <Modal open onClose={onClose} title={<>Evidence document<InfoTip k="ev.document" /></>} wide>
      <div className="evidence">
        <div className="doc-head">
          <span className={`tag ${d.kind === "fact_check" ? "tag-fc" : d.kind === "news_report" ? "tag-news" : "tag-ref"}`}>{KIND_LABEL[d.kind ?? ""] ?? "Document"}
            {d.kind && KIND_INFO[d.kind] && <InfoTip k={KIND_INFO[d.kind]} />}</span>
          {d.recognised && <span className="tag tag-ref">recognised<InfoTip k="tag.recognised" /></span>}
          {d.decisive && <span className="tag tag-decisive">decisive<InfoTip k="ev.decisive" /></span>}
        </div>
        <h3 className="doc-title" dir="auto">{d.title || d.quote || d.reviewed_claim || "(no headline)"}</h3>
        <div className="kv"><span>{d.kind === "fact_check" ? "Publisher" : "Outlet"}<InfoTip k="claim.source" /></span><span dir="auto">{outlet}</span></div>
        <div className="kv"><span>Published<InfoTip k="ev.published" /></span>{d.date ? fmtTime(d.date) : "–"}</div>
        {d.stance && <div className="kv"><span>Stance<InfoTip k="claim.stance" /></span>
          <span><span className={`pill tone-${stanceTone(d.stance)}`}>{stanceLabel(d)}</span>{d.stance_method && <span className="muted small"> judged by {d.stance_method}</span>}</span></div>}
        {d.kind === "fact_check" && <>
          {d.rating && <div className="kv"><span>Rating<InfoTip k="ev.doc.rating" /></span><b>{d.rating}</b></div>}
          {d.reviewed_claim && <div className="kv"><span>Reviewed claim<InfoTip k="ev.doc.reviewed" /></span><span dir="auto">“{d.reviewed_claim}”</span></div>}
          {d.claimant && <div className="kv"><span>Claimant<InfoTip k="ev.doc.claimant" /></span><span dir="auto">{d.claimant}</span></div>}
        </>}
        {d.quote && d.quote !== d.title && <div className="kv"><span>Basis<InfoTip k="ev.doc.basis" /></span><span dir="auto">“{d.quote}”</span></div>}
        {d.snippet && <div className="kv"><span>Snippet<InfoTip k="ev.doc.snippet" /></span><span dir="auto">{d.snippet}</span></div>}
        {d.article_excerpt && <div className="kv"><span>Article sentences read<InfoTip k="ev.doc.article" /></span><span dir="auto">{d.article_excerpt}</span></div>}
        {via && <div className="kv"><span>Found via<InfoTip k="ev.doc.found_via" /></span>{via}</div>}
        <WhyHere d={d} via={via} />
        <p className="small muted mt">This document is not part of the collected Telegram/YouTube data. Threadline stores only its headline,
          outlet, date{d.snippet ? ", snippet" : ""}{d.article_excerpt ? ", the article sentences most relevant to the claim" : ""} and link, and judged its stance from that text{d.article_excerpt ? "" : ", not from the full article"}.</p>
        {d.url ? <a className="btn" href={d.url} target="_blank" rel="noreferrer">Open the article{host && !isNewsFeed ? ` on ${host}` : ""} ↗</a>
          : <span className="muted small">No link was returned for this document.</span>}
        {isNewsFeed && <div className="small muted">The link goes through {host.includes("google") ? "Google News" : "Bing News"}, which redirects to the publisher.</div>}
      </div>
    </Modal>
  );
}

function Metrics({ it }: { it: Item }) {
  const m: [string, number | null][] = it.platform === "telegram"
    ? [["views", it.views], ["forwards", it.forwards], ["replies", it.reply_count], ["reactions", it.likes]]
    : [["views", it.views], ["likes", it.likes], ["comments", it.comment_count], ["replies", it.reply_count]];
  const shown = m.filter(([, v]) => v !== null && v !== undefined);
  if (!shown.length) return <span className="muted small">No engagement metrics exposed for this item<InfoTip k="item.metrics" /></span>;
  return <span className="metrics">{shown.map(([k, v]) => <span key={k}><b>{fmtNum(v)}</b> {k}</span>)}<InfoTip k="item.metrics" /></span>;
}


/** YouTube video id from a watch / shorts / youtu.be link. */
function ytId(url: string | null | undefined): string | null {
  const m = (url ?? "").match(/(?:v=|youtu\.be\/|shorts\/)([\w-]{11})/);
  return m ? m[1] : null;
}
const fmtDur = (s: number) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
/** "PT16M46S" -> seconds */
function isoDur(d: string | undefined): number | null {
  const m = (d ?? "").match(/PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/);
  return m ? (+(m[1] ?? 0)) * 3600 + (+(m[2] ?? 0)) * 60 + (+(m[3] ?? 0)) : null;
}

/** What media a post carries: YouTube video thumbnail, or a Telegram photo/video marker (Telegram media is stored as
 * metadata only - the original is one click away on Telegram). */
export function MediaPreview({ it, large }: { it: Item; large?: boolean }) {
  const m = it.media;
  if (!m) return null;
  const id = it.platform === "youtube" ? ytId(it.url) : null;
  if (id && m.thumbnail) {
    const dur = isoDur(m.duration);
    if (large) return (
      <div className="media-player"><iframe src={`https://www.youtube-nocookie.com/embed/${id}`} title={it.title ?? "YouTube video"}
        allow="encrypted-media; picture-in-picture" allowFullScreen loading="lazy" /></div>);
    return (
      <a className="media-thumb" href={it.url ?? undefined} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}
        title="Play on YouTube">
        <img src={m.thumbnail} alt="" loading="lazy" /><span className="media-play" aria-hidden>▶</span>
        <span className="media-info"><InfoTip k="item.media" /></span>
        {dur != null && <span className="media-dur">{fmtDur(dur)}</span>}</a>);
  }
  const kind = m.kind ?? m.type;
  const label = kind === "photo" ? "📷 Photo" : kind === "video" || kind === "round_video" ? `🎬 Video${m.duration ? ` ${fmtDur(m.duration)}` : ""}`
    : kind === "voice" || kind === "audio" ? `🔊 Audio${m.duration ? ` ${fmtDur(m.duration)}` : ""}`
    : kind === "webpage" || kind === "link_preview" ? `🔗 Link preview${m.site ? `: ${m.site}` : ""}` : kind === "document" ? `📎 File${m.filename ? `: ${m.filename}` : ""}` : null;
  if (!label) return null;
  return <span className="media-chip-wrap"><a className="media-chip" href={((kind === "webpage" || kind === "link_preview") && m.url) || it.url || undefined} target="_blank" rel="noreferrer"
    onClick={(e) => e.stopPropagation()} title="Open the original post to view the media">{label} ↗</a><InfoTip k="item.media" /></span>;
}

function Avatar({ it }: { it: Item }) {
  const [broken, setBroken] = useState(false);
  return it.account_avatar && !broken
    ? <img className="avatar" src={it.account_avatar} alt="" onError={() => setBroken(true)} />
    : <span className="avatar ph">{(it.account_name ?? "?").slice(0, 1)}</span>;
}

export function ItemCard({ it, compact, right }: { it: Item; compact?: boolean; right?: ReactNode }) {
  const { open } = useEvidence();
  const body = it.text || (it.fwd_from ? `↪ Forwarded from ${it.fwd_from.from_name ?? "another channel"} (no added text)` : "");
  return (
    <article className={`item-card ${compact ? "compact" : ""}`} onClick={() => open(it.id)} tabIndex={0}
      onKeyDown={(e) => e.key === "Enter" && open(it.id)}>
      <div className="item-head">
        <Avatar it={it} />
        <div className="item-who">
          <div className="item-name" dir="auto">{it.account_name ?? "Unknown account"}
            {it.account_is_reference ? <span className="tag tag-ref" title="Designated reference source">Reference source<InfoTip k="tag.reference" /></span> : null}
          </div>
          <div className="item-meta">
            <PlatformBadge p={it.platform} /> {ITEM_TYPE_LABEL[it.item_type]} · {fmtTime(it.published_at)}<InfoTip k="item.type" />
            {it.container_name && it.container_name !== it.account_name && <> · in <span dir="auto">{it.container_name}</span></>}
          </div>
        </div>
        <div className="item-right">
          {it.quality_flag ? <span className="tag tag-spam" title="Excluded from narratives and claims; kept for coordination analysis">
            {it.quality_flag === "hashtag_only" ? "Spam: hashtag-only" : it.quality_flag === "off_topic" ? "Spam: off-topic narrative" : "Spam: hashtag hijacking"}<InfoTip k="tag.spam" /></span> : null}
          {it.is_synthetic ? <SyntheticTag /> : null}{right}</div>
      </div>
      <div className="item-body">
        {!compact && <MediaPreview it={it} />}
        <div className="item-main">
          {it.title && <div className="item-title" dir="auto">{it.title}</div>}
          <div className={`item-text ${compact ? "clamp" : ""}`} dir="auto">{body}</div>
        </div>
      </div>
      <div className="item-foot">
        <Metrics it={it} />
        {compact && <MediaPreview it={it} />}
        <span className="item-foot-r">
          {it.narrative_title && <span className="tag tag-narr" title={it.narrative_title}>◆ {it.narrative_title.slice(0, 60)}<InfoTip k="item.narrative" /></span>}
          {it.url && <a className="item-link" href={it.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>Open on {it.platform === "telegram" ? "Telegram" : "YouTube"} ↗</a>}{it.url && <InfoTip k="item.open" />}
        </span>
      </div>
    </article>
  );
}

function ItemModal({ invId, itemId, onClose, onOpen }: { invId: number; itemId: number; onClose: () => void; onOpen: (id: number) => void }) {
  const { data: it, loading, error } = useAsync(() => api.item(invId, itemId), [invId, itemId]);
  return (
    <Modal open onClose={onClose} title={<>Evidence record<InfoTip k="ev.record" /></>} wide>
      {loading && <Loading />}
      {error ? <div className="error-box">{String(error)}</div> : null}
      {it && (
        <div className="evidence">
          {it.is_synthetic ? <div className="synthetic-note">SYNTHETIC record from the fictional demonstration dataset.</div> : null}
          <div className="ev-grid">
            <div>
              <div className="kv"><span>Platform<InfoTip k="col.platform" /></span><PlatformBadge p={it.platform} /> {ITEM_TYPE_LABEL[it.item_type]}</div>
              <div className="kv"><span>Published<InfoTip k="ev.published" /></span>{fmtTime(it.published_at)} <span className="muted">({it.published_at} UTC)</span></div>
              <div className="kv"><span>Author<InfoTip k="ev.author" /></span><span dir="auto">{it.account?.display_name ?? "–"}</span>
                {it.account?.handle && <span className="muted"> @{String(it.account.handle).replace(/^@/, "")}</span>}</div>
              {it.container_name && <div className="kv"><span>Posted in<InfoTip k="ev.posted_in" /></span><span dir="auto">{it.container_name}</span></div>}
              <div className="kv"><span>Source link<InfoTip k="ev.source_link" /></span>{it.url ? <a href={it.url} target="_blank" rel="noreferrer">{it.url}</a> : <span className="muted">not available (private/unnamed channel)</span>}</div>
              <div className="kv"><span>External ID<InfoTip k="ev.external_id" /></span><code>{it.external_id}</code></div>
              <div className="kv"><span>Collected<InfoTip k="ev.collected" /></span>{fmtTime(it.collected_at)}</div>
              <div className="kv"><span>Engagement<InfoTip k="item.metrics" /></span><Metrics it={it} /></div>
              {it.narrative_title && <div className="kv"><span>Narrative<InfoTip k="item.narrative" /></span>◆ {it.narrative_title}</div>}
            </div>
            <div>
              <div className="kv"><span>Account created<InfoTip k="ev.account_created" /></span>{it.account?.created_at ? fmtTime(it.account.created_at, false) : <span className="muted">not exposed by platform</span>}</div>
              {it.account?.created_at_source && <div className="kv"><span>Creation source<InfoTip k="ev.creation_source" /></span><span className="small">{it.account.created_at_source}</span></div>}
              <div className="kv"><span>Followers<InfoTip k="ev.followers" /></span>{fmtNum(it.account?.followers)}</div>
              <div className="kv"><span>Avatar hash<InfoTip k="ev.avatar_hash" /></span>{it.account?.avatar_hash ? <code>{it.account.avatar_hash}</code> : "–"}</div>
              <div className="kv"><span>Language hint<InfoTip k="ev.lang" /></span>{it.lang ?? "–"}</div>
              <div className="kv"><span>Content hash<InfoTip k="ev.content_hash" /></span><code className="small">{it.content_hash?.slice(0, 16) ?? "–"}</code></div>
              {it.media && <div className="kv"><span>Media<InfoTip k="ev.media" /></span><span className="small">{it.media.kind ?? it.media.type} — {it.media.analysis_scope}</span></div>}
            </div>
          </div>
          {it.fwd_from && (
            <div className="callout">↪ <b>Forwarded</b> from {it.fwd_from.from_name ?? it.fwd_from.from_id}
              {it.fwd_from.url && <> · <a href={it.fwd_from.url} target="_blank" rel="noreferrer">original post</a></>}
              <span className="muted"> (Telegram forward header — confirmed relation)</span><InfoTip k="ev.forwarded" /></div>
          )}
          {it.parent && <div className="callout">In reply to<InfoTip k="ev.reply_to" />: <button className="link" onClick={() => onOpen(it.parent.id)}>{(it.parent.title || it.parent.text || "").slice(0, 120)}</button></div>}
          <h4>Original content<InfoTip k="ev.original" /></h4>
          {it.media && <MediaPreview it={it} large />}
          {it.title && <div className="ev-title" dir="auto">{it.title}</div>}
          <pre className="ev-text" dir="auto">{it.text || "(no text)"}</pre>
          {it.links?.length > 0 && <div className="small">Links in content<InfoTip k="ev.links" />: {it.links.map((l: string) => <a key={l} href={l} target="_blank" rel="noreferrer" className="link-chip">{l}</a>)}</div>}

          {it.claims?.length > 0 && (<><h4>Claims found in this item<InfoTip k="ev.claims" /></h4>
            {it.claims.map((c: { id: number; text: string; verdict: string; confidence_label: string }) => (
              <div key={c.id} className="row-line"><VerdictPill v={c.verdict} /> <span dir="auto">{c.text}</span> <span className="muted small">({c.confidence_label} confidence<InfoTip k="narr.confidence" />)</span></div>))}</>)}

          {it.propagation?.length > 0 && (<><h4>Propagation links<InfoTip k="prop.links" /></h4>
            <table className="tbl"><thead><tr><th>Relation<InfoTip k="prop.relation" /></th><th>Evidence<InfoTip k="prop.evidence" /></th><th>Direction<InfoTip k="prop.from_to" /></th><th>Lag<InfoTip k="prop.lag_col" /></th><th>Basis<InfoTip k="prop.basis" /></th></tr></thead><tbody>
              {it.propagation.slice(0, 20).map((e: { from_item_id: number; to_item_id: number; relation: string; evidence_level: string; lag_seconds: number; basis: string; from_platform: string; to_platform: string }, k: number) => (
                <tr key={k}><td>{e.relation.replace("_", " ")}</td><td><EvidenceTag level={e.evidence_level} /></td>
                  <td>{e.to_item_id === it.id
                    ? <button className="link" onClick={() => onOpen(e.from_item_id)}>from earlier {e.from_platform} item</button>
                    : <button className="link" onClick={() => onOpen(e.to_item_id)}>to later {e.to_platform} item</button>}</td>
                  <td>{fmtLag(e.lag_seconds)}</td><td className="small">{e.basis}</td></tr>))}
            </tbody></table></>)}

          {it.near_duplicates?.length > 0 && (<><h4>Exact duplicates ({it.near_duplicates.length})<InfoTip k="ev.duplicates" /></h4>
            <div className="dup-list">{it.near_duplicates.map((d: Item) => (
              <button key={d.id} className="dup" onClick={() => onOpen(d.id)}>{fmtTime(d.published_at)} · <span dir="auto">{d.account_name}</span></button>))}</div></>)}

          {it.children?.length > 0 && (<><h4>Comments / replies ({it.children.length}{it.children.length >= 50 ? "+" : ""})<InfoTip k="ev.children" /></h4>
            <div className="child-list">{it.children.slice(0, 15).map((c: Item) => <ItemCard key={c.id} it={c} compact />)}</div></>)}

          <details className="raw"><summary>Raw collected metadata (JSON)<InfoTip k="ev.raw" /></summary>
            <pre>{JSON.stringify({ raw: it.raw, media: it.media, fwd_from: it.fwd_from }, null, 2)}</pre></details>
        </div>
      )}
    </Modal>
  );
}
