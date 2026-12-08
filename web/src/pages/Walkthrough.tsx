import { ReactNode, useEffect, useMemo, useState } from "react";
import { useLocation, useParams } from "react-router-dom";
import { api } from "../api";
import { Chips, Details, Flow, Funnel, Gate, Lead, Rules, Tiles, fmtN } from "../components/Diagram";
import { Card, ErrorBox, InfoTip, Loading, Stat, VerdictPill, useAsync } from "../components/ui";
import { GLOSSARY, GLOSSARY_SECTIONS } from "../glossary";

/** Technical Walkthrough, visual edition: every part of Threadline as a diagram with the thresholds the code uses
 * (checked against socmint/...). Short text on top; the exact rules sit in folded "Technical details" panels. When
 * opened inside an investigation, the diagrams show that investigation's own figures. The label reference at the end
 * is generated from glossary.ts (the same text as the ⓘ buttons). */

const CHAPTERS: [string, string][] = [
  ["🗺", "Threadline at a glance"], ["🏗", "Architecture"], ["⚙", "Live configuration"], ["📡", "Collection"],
  ["🧹", "Cleaning: spam and hijacked hashtags"], ["🧠", "Understanding meaning"], ["🧵", "Narratives"],
  ["🔎", "Claims and evidence"], ["⚖", "Verdicts and confidence"], ["🏷", "Narrative verdicts"],
  ["🕸", "Coordinated activity"], ["🕐", "Origin, spread and spikes"], ["🤖", "Where AI is used — and where not"],
  ["📊", "Engagement figures"], ["⏱", "Run-time estimate"], ["📤", "Exports and reports"], ["✅", "Validation"],
  ["⚠", "Limits: what can go wrong"], ["🔐", "Security and data protection"], ["🧰", "Technologies"], ["📖", "Label reference"],
];

export default function Walkthrough() {
  const { id } = useParams();
  const invId = id ? Number(id) : null;
  const loc = useLocation();
  const status = useAsync(() => api.status(), []);
  const inv = useAsync(() => (invId ? api.get(invId) : Promise.resolve(null)), [invId]);
  const ov = useAsync(() => (invId ? api.overview(invId).catch(() => null) : Promise.resolve(null)), [invId]);
  const evaluation = useAsync(() => (invId ? api.evaluation(invId).catch(() => null) : Promise.resolve(null)), [invId]);
  const st = status.data;
  const m: any = inv.data?.analysis_meta ?? {}; // eslint-disable-line @typescript-eslint/no-explicit-any
  const stats: any = inv.data?.stats ?? {};     // eslint-disable-line @typescript-eslint/no-explicit-any
  const items = Object.values(stats.items ?? {}).reduce((s: number, n) => s + (n as number), 0) as number;
  const col = stats.collection ?? {};
  const has = !!m.engine;
  const L = (x: unknown, suffix = "") => (has && x != null ? <>{fmtN(x)}{suffix}</> : undefined);
  const verdicts: Record<string, number> = ov.data?.verdicts ?? {};

  useEffect(() => {      // deep link from an ⓘ button: scroll to the label and highlight it
    if (!loc.hash) return;
    const t = setTimeout(() => {
      const el = document.getElementById(decodeURIComponent(loc.hash.slice(1)));
      if (el) {
        let d = el.closest("details");                       // unfold the label's section first
        while (d) { d.setAttribute("open", ""); d = d.parentElement?.closest("details") ?? null; }
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        el.classList.add("flash"); (el.nextElementSibling as HTMLElement | null)?.classList.add("flash");
      }
    }, 300);
    return () => clearTimeout(t);
  }, [loc.hash]);

  return (
    <div className="walk walk-v stack">
      <div className="page-h"><div><h1>Technical Walkthrough</h1>
        <p className="lead">How Threadline works, step by step, in pictures. {has
          ? <>The figures in the diagrams are this investigation's own (<b>{inv.data?.name}</b>).</>
          : <>Open it from an investigation to see that investigation's own figures in the diagrams.</>}{" "}
          Each section folds out its exact rules under <b>Technical details</b>; every label in the dashboard has an ⓘ with the
          same definitions as the <a href="#labels">label reference</a>.</p></div></div>

      <div className="walk-map">
        {CHAPTERS.map(([icon, t], k) => <a key={t} href={k === 20 ? "#labels" : `#w${k + 1}`} className="walk-map-tile">
          <span className="wm-n">{k + 1}</span><span className="wm-i" aria-hidden>{icon}</span><span>{t}</span></a>)}
      </div>

      {/* 1 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={1}>
        <Lead>Threadline turns search terms into an evidence-backed picture of who says what, whether it is true, who
          amplifies it together, and where it started. Every step below is a separate chapter.</Lead>
        <Flow steps={[
          { icon: "🔤", t: "Search terms + dates", s: "one box: words, #hashtags, names" },
          { icon: "📡", t: "Collect", s: "Telegram + YouTube", n: L(items, " records") },
          { icon: "🧹", t: "Clean", s: "spam & hijacked hashtags out", n: L(m.spam?.flagged, " excluded") },
          { icon: "🧵", t: "Narratives", s: "posts grouped by meaning", n: L(m.narratives?.clusters, " narratives") },
          { icon: "🔎", t: "Claims & evidence", s: "facts checked against sources", n: L(m.claims?.claims, " claims") },
          { icon: "🕸", t: "Coordination", s: "accounts acting together", n: L(m.coordination?.clusters, " clusters") },
          { icon: "🕐", t: "Origin & spread", s: "first post, copies, spikes", n: L(m.propagation?.edges, " links") },
          { icon: "🖥", t: "Dashboard & exports", s: "every figure traceable", tone: "good" },
        ]} />
        <div className="walk-principles">
          {[["🧾", "No verdict without a retrieved document"], ["📏", "Numbers come from rules, not from AI"],
            ["🔁", "Same data in → same result out"], ["🏷", "Every figure labelled with how it was made"]]
            .map(([i, t]) => <span key={t} className="principle"><span aria-hidden>{i}</span>{t}</span>)}
        </div>
      </Sec>

      {/* 2 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={2}>
        <Lead>Read it left to right: Threadline collects posts from the sources, stores them, analyses them in five steps and
          shows the results. The helpers underneath are used inside the analysis; boxes marked ☁ are on the internet,
          everything else runs on this machine.</Lead>
        <ArchitectureDiagram />
        <h4 className="walk-h4">What leaves this machine</h4>
        <Tiles items={[
          { icon: "📨", t: "Platform API requests", d: "Telegram (MTProto) and YouTube Data API: search terms, channel and video IDs." },
          { icon: "🔑", t: "Keyword searches", d: "3–6 keywords per claim to the Google Fact Check API and Google News / Bing News RSS. No posts are sent." },
          { icon: "🧠", t: "NVIDIA AI model (Nemotron 3 Ultra)", d: "One question at a time: a narrative's representative posts (titles, claims), a claim with the headlines/fact-checks retrieved for it (judging). Never the database in bulk." },
        ]} />
        <Details>
          <p>Single-host deployment: one Python process (FastAPI + Uvicorn) serves the API and the built dashboard, runs investigations in
            background threads and stores everything in one SQLite database (WAL mode, FTS5 full-text index) under <code>data/</code>. The embedding model
            (bge-m3) runs in Ollama on the same machine; every AI text task goes to the NVIDIA build.nvidia.com endpoint (NVIDIA_MODEL). The server binds to localhost by default (LAN mode is opt-in).</p>
        </Details>
      </Sec>

      {/* 3 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={3} subtitle="Read from the running server">
        {status.loading ? <Loading /> : status.error ? <ErrorBox error={status.error} /> : st && (
          <div className="stats walk-stats">
            <Stat label="AI model (NVIDIA)" info="sys.ai_engine" value={String(st.config.nvidia_model).replace(/^nvidia\//, "")} tone={st.config.nvidia_configured ? "good" : "serious"}
              sub={st.config.nvidia_configured ? "hosted · every AI text task" : "NVIDIA_API_KEY not set"} />
            <Stat label="Embeddings" info="sys.embeddings" value={st.llm.embeddings_available ? st.llm.embedding_model : "TF-IDF fallback"} tone={st.llm.embeddings_available ? "good" : "serious"} sub="one vector space for all languages" />
            <Stat label="Platform credentials" info="sys.telegram" value={[st.config.telegram_configured && "Telegram", st.config.youtube_configured && "YouTube", st.config.factcheck_configured && "Fact Check"].filter(Boolean).join(" · ") || "none"}
              sub="values never leave the server" />
          </div>)}
        {has && <Chips items={[
          [m.engine.llm_provider ? String(m.engine.llm_model).replace(/^nvidia\//, "") : "none",
            st && m.engine.llm_model && m.engine.llm_model !== st.config.nvidia_model
              ? `AI model of this investigation's last analysis (${String(m.completed_at ?? "").slice(0, 10)}, before the switch to ${String(st.config.nvidia_model).replace(/^nvidia\//, "")}) — Re-analyse to update`
              : "AI model used for this investigation (titles, claims, judging)"],
          [String(m.engine.vector_method).replace("embeddings:", ""), "text similarity"],
          [`${fmtN(m.llm_calls?.total ?? 0)}`, `AI calls (${fmtN(m.llm_calls?.cached ?? 0)} from cache, ${m.llm_calls?.failed ?? 0} failed)`],
          [`${Math.round(Object.values(m.timings_s ?? {}).reduce((s: number, v) => s + (v as number), 0))} s`, "last analysis run"],
        ]} />}
        {m.warnings?.length > 0 && <div className="warn-note">{m.warnings.map((w: string) => <div key={w}>⚠ {w}</div>)}</div>}
      </Sec>

      {/* 4 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={4}>
        <Lead>YouTube is collected first; its video titles then help Telegram discovery find the right channels. Each
          platform is collected independently, so a failure on one never stops the other.</Lead>
        <div className="lanes">
          <div className="lane lane-yt">
            <div className="lane-h"><span className="dot-yt" /> YouTube · Data API v3</div>
            <Flow vertical steps={[
              { icon: "🔍", t: "Search each term in the date range", s: "earliest results first, then time slices", tone: "yt", n: L(col.youtube?.discovery?.earliest_found?.slice(0, 16)?.replace("T", " "), " UTC earliest found") },
              { icon: "🎞", t: "Video details", s: "title, description, statistics, duration", tone: "yt", n: L(col.youtube?.videos, " videos") },
              { icon: "💬", t: "Comments and replies", s: "100 threads per video + replies", tone: "yt", n: L((col.youtube?.comments ?? 0) + (col.youtube?.replies ?? 0), " comments + replies") },
              { icon: "👤", t: "Channel profiles", s: "creation date, subscribers, avatar", tone: "yt", n: L(col.youtube?.channels, " channels") },
            ]} />
            {has && col.youtube?.quota_units_used != null && <div className="quota">
              <div className="small">Free API quota used: <b>{fmtN(col.youtube.quota_units_used)}</b> of the 2,500-unit budget per investigation (10,000/day)</div>
              <div className="funnel-track"><div className="funnel-bar" style={{ width: `${Math.min(100, col.youtube.quota_units_used / 25)}%` }} /></div></div>}
          </div>
          <div className="lane lane-tg">
            <div className="lane-h"><span className="dot-tg" /> Telegram · MTProto (collector account)</div>
            <div className="small muted">Channels are found in this order, each with its own budget:</div>
            <ol className="disc">
              <li><b>Channels you list</b></li>
              <li><b>Global hashtag search</b> — #terms, #CamelCase phrases, distinctive words{has && col.telegram?.strategies?.global_hashtag_search_hits != null && <span className="disc-n">{fmtN(col.telegram.strategies.global_hashtag_search_hits)} posts</span>}</li>
              <li><b>Channel name search</b> for the terms</li>
              <li><b>AI context channels</b> — the AI model suggests channel names from the YouTube titles · max 40</li>
              <li><b>Telegram's “similar channels”</b> for channels with matches · max 30</li>
              <li><b>Snowball</b> — channels that forwarded or linked collected posts · max 10</li>
            </ol>
            <Flow steps={[{ icon: "📂", t: "Inside each channel", s: "search every term within the dates", tone: "tg", n: L(col.telegram?.strategies?.channels_searched, " channels searched") },
              { icon: "🗂", t: "Store posts", s: "text, views, forwards, reactions, media info", tone: "tg", n: L(col.telegram?.messages, " posts") }]} />
          </div>
        </div>
        <Tiles items={[
          { icon: "♻", t: "No duplicates", d: "One record per platform ID; re-collecting refreshes view and like counts, never the text." },
          { icon: "🧯", t: "Bot floods capped", d: "A hashtag flooded by one bot template keeps 30 copies; flood-only channels are not searched deeper." },
          { icon: "💾", t: "Cached & retried", d: "API answers cached (YouTube 6 h, news 24 h), so re-runs cost no quota. Errors retried with back-off." },
          { icon: "🚫", t: "Not collected", d: "Private chats, video/audio content, transcripts, Telegram photos (only their metadata).", tone: "muted" },
        ]} />
        <Details>
          <h4>Telegram</h4>
          <ul>
            <li>Logs in as a dedicated collector account; the session file is stored outside the project and can be encrypted (Fernet). Public channels and groups only.</li>
            <li>Discovery: (1) analyst-supplied channels; (2) <code>channels.searchPosts</code> global hashtag search (free): given hashtags, hashtags derived from phrases (“Artex AI” → #ArtexAI) and distinctive single words, paged back to the window start; (3) <code>contacts.search</code> by name; (4) AI context channels (the AI model, fed with the YouTube titles); (5) <code>channels.getChannelRecommendations</code>; (6) snowball from forward headers and t.me links.</li>
            <li>Budgets: 25 channels from discovery (configurable), 40 context, 30 similar, 10 snowball. Generic words (“ai”, “news”, “attack” …) are never searched alone.</li>
            <li>In each channel: <code>messages.search</code> per term with min/max date = the window: up to 300 newest matches per term, and when more exist up to 100 of the oldest, so the first occurrence is kept.</li>
            <li>Hashtag floods: up to 100 pages read, 30 copies per template stored, flood-only channels not searched in depth.</li>
            <li>Global keyword search across channels requires Telegram Premium for API clients; it runs automatically on a Premium account. Paid (Stars) searches are never authorised.</li>
            <li>Stored: text/captions, timestamps, channel/group metadata, sender IDs in groups, views, forwards, replies, reaction totals, media metadata (nothing downloaded), forward headers, t.me links, avatar hash. User account creation dates are not exposed by Telegram.</li>
            <li>FLOOD_WAIT ≤ 60 s is waited out; longer waits stop that loop and are logged.</li>
          </ul>
          <h4>YouTube</h4>
          <table className="tbl small"><thead><tr><th>Call</th><th>Purpose</th><th className="num">Quota units</th></tr></thead><tbody>
            <tr><td><code>search.list</code></td><td>videos matching each term in the date range</td><td className="num">100 / page</td></tr>
            <tr><td><code>videos.list</code></td><td>title, description, statistics, duration, thumbnails</td><td className="num">1 / 50 videos</td></tr>
            <tr><td><code>channels.list</code></td><td>channel metadata, creation date, subscribers, avatar</td><td className="num">1 / 50</td></tr>
            <tr><td><code>commentThreads.list</code></td><td>first page (100) of threads per video + up to 5 replies</td><td className="num">1 / page</td></tr>
            <tr><td><code>comments.list</code></td><td>remaining replies of a thread</td><td className="num">1 / page</td></tr>
          </tbody></table>
          <ul>
            <li>Earliest-first search: when the window holds more than one page of results, the earlier half is searched first, recursively; then a walk-back asks for anything published before the earliest find until the answer is empty.</li>
            <li>Coverage: one search per time slice (up to 10 slices, within 75 % of the budget), then relevance search. The earliest max(5, limit ÷ 5) uploads are always kept; the rest round-robin across slices up to the limit (default 150).</li>
            <li>Quota budget per investigation (default 2,500 of 10,000 daily units); collection stops gracefully at the budget. Transcripts are not retrieved (<code>captions.download</code> needs the owner's OAuth). Cached responses older than the YouTube retention period are purged at start-up.</li>
            <li>HTTP 429/5xx retried with exponential back-off (honouring Retry-After). Exact duplicates share a content hash (SHA-1 of normalised text, ≥ 12 characters); near-duplicates use a 64-bit SimHash over word 3-shingles.</li>
          </ul>
        </Details>
      </Sec>

      {/* 5 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={5}>
        <Lead>Popular hashtags attract unrelated content: ads, crypto tickers, bots posting trending tags. These posts are kept
          (they still count for coordination) but left out of narratives and claims. Spam the rules miss is caught later:
          a narrative is removed with all its posts when the AI finds it unrelated to the topic AND at least half of its
          posts carry the topic only as a hashtag (real discussion that the AI finds off-topic stays).</Lead>
        {has && <Funnel rows={[
          { label: "Collected records", n: items },
          { label: "Hashtag-only posts", n: m.spam?.by_reason?.hashtag_only ?? 0, out: true },
          { label: "Hijacked hashtag posts", n: m.spam?.by_reason?.hashtag_hijack ?? 0, out: true },
          { label: "Posts of off-topic narratives (AI check, step 8)", n: m.claims?.selection?.off_topic_removed?.posts ?? 0, out: true },
          { label: "Left after the spam filter", n: Math.max(0, items - (m.spam?.flagged ?? 0) - (m.claims?.selection?.off_topic_removed?.posts ?? 0)) },
        ]} />}
        <Tiles items={[
          { icon: "#️⃣", t: "Hashtag-only", d: <>≥ 3 hashtags and fewer than 3 other words.<div className="tile-eg">“#nvidia #ai #stocks #crypto”</div></> },
          { icon: "🪝", t: "Hijacked hashtag", d: <>The topic appears only inside a hashtag, and the same text or template is posted ≥ 5 times (or the text is unrelated in meaning).<div className="tile-eg">“BTC 97,120 $ ▲ #ICHI #ARTEX #AUDM”</div></> },
          { icon: "🤖", t: "Template bots", d: <>Numbers replaced by 0, then texts compared: ≥ 5 copies or ≥ 80 % word overlap = one template.<div className="tile-eg">price 97,120 → 0 · price 97,455 → 0</div></> },
          { icon: "🌍", t: "Never for language", d: "Foreign-language posts are never flagged because of their language.", tone: "good" },
        ]} />
        <Details>
          <ul>
            <li><b>hashtag-only</b>: ≥ 3 hashtags and fewer than 3 words of other text (CJK: 2 characters ≈ 1 word).</li>
            <li><b>hashtag hijack</b>: the topic appears only inside its hashtags AND either the same text was posted ≥ 5 times, or its template (hashtags/links/mentions removed, every number → 0, ≥ 8 words) occurs ≥ 5 times or overlaps ≥ 80 % (word Jaccard) with such a template, or — with embeddings — cosine similarity to the topic &lt; 0.30.</li>
            <li>Flagged items stay searchable (Content Explorer → spam filter). Items with fewer than 25 characters of normalised text (emoji-only replies, bare forwards) are not analysed on their own; identical texts (same content hash) are analysed once as one “distinct text”.</li>
          </ul>
        </Details>
      </Sec>

      {/* 6 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={6}>
        <Lead>Each post is turned into a list of numbers (a vector) that captures its meaning. Posts that mean the same thing
          land close together, even in different languages or wording.</Lead>
        <VectorIllustration />
        <Chips items={[
          [has ? String(m.engine.vector_method).replace("embeddings:", "") : "bge-m3", "local multilingual embedding model (Ollama)"],
          ["cosine", "similarity measure: 1 = same meaning, 0 = unrelated"],
          ["TF-IDF", "offline fallback: shared words and character patterns"],
        ]} />
        <Details>
          <p>bge-m3 embeddings via Ollama for every distinct text. Offline fallback: TF-IDF of word 1–2-grams × 0.6 + character 3–5-grams × 0.8,
            L2-normalised. The offline mode cannot link the same narrative across languages.</p>
        </Details>
      </Sec>

      {/* 7 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={7}>
        <Lead>Posts close in meaning are grouped into narratives. The AI then names each group from its most typical posts;
          the grouping itself is mathematics, not AI.</Lead>
        <ClusterIllustration />
        <Flow steps={[
          { icon: "🫧", t: "Group by meaning", s: "cosine distance ≤ 0.42", n: L(m.narratives?.clustered_items, " posts grouped") },
          { icon: "✂", t: "Split oversized groups", s: "> max(60, 8 %) posts" },
          { icon: "💬", t: "Drop off-topic chatter", s: "comment-only groups < 20 % on topic", n: L(m.narratives?.comment_chatter_groups_dropped, " groups dropped") },
          { icon: "✍", t: "AI writes the title", s: "40 largest; small ones titled automatically", n: L(m.narratives?.labels_llm, " AI titles") },
          { icon: "🔗", t: "Merge duplicates", s: "content ≥ 0.80 and title ≥ 0.85", n: L(m.narratives?.merged_near_duplicates, " merged") },
          { icon: "⚓", t: "Ground key claims", s: "must match a member post ≥ 0.55", n: L(m.narratives?.ungrounded_claims_dropped, " claims dropped"), tone: "good" },
        ]} />
        <Chips items={[["≥ 3 items", "and ≥ 2 × the earlier daily mean on the last day → “emerging”"], ["top 8", "distinctive terms per narrative (class-based TF-IDF)"],
          ["6", "representative posts stored and shown"], ["audience discussion", "a narrative made only of YouTube comments is listed separately"]]} />
        <Details>
          <ol className="steps">
            <li><b>Clustering:</b> agglomerative, average linkage, cosine distance threshold 0.42 (embeddings) / 0.86 (TF-IDF). Small collections (≤ 80 distinct texts) with the AI available are grouped by the AI instead, validated (real post numbers only, each used once).</li>
            <li><b>Oversized clusters</b> (more than max(60 items, 8 % of items), ≥ 8 distinct texts, collection ≥ 40 texts) are re-clustered at 0.75 × the threshold, up to two levels.</li>
            <li><b>Minimum size:</b> 1 item for collections ≤ 60 texts, 2 for ≤ 150, otherwise ⌈0.2 % of texts⌉ clamped to 3–8; smaller groups stay unclustered.</li>
            <li><b>Audience chatter:</b> a comment-only group where fewer than 20 % of items mention the topic is dropped (stays searchable).</li>
            <li><b>Forwards</b> without own text inherit the narrative of the forwarded post when that post was collected.</li>
            <li><b>Representative posts:</b> the 8 distinct texts closest to the centroid, most-engaged copy of each.</li>
            <li><b>Labelling</b>, largest first: title, summary, category (fixed list) and up to 4 key claims from the representative posts only; the AI sees titles already used so each title says what is different. Titles are one clean sentence stating the point itself (never "Reports that…", "Comments…", "YouTube videos…"). The 15 largest: one AI call each (8 posts); all others: five per call (4 posts each); without AI: most central sentence, keyword-lexicon category.</li>
            <li><b>Merging:</b> centroid cosine ≥ 0.80 and title-embedding cosine ≥ 0.85, or centroid ≥ 0.92 (TF-IDF: 0.55 and title word overlap ≥ 0.5).</li>
            <li><b>Grounding:</b> each key claim must match a member post (cosine ≥ 0.55 / TF-IDF ≥ 0.18) or is discarded; up to 5 matching posts linked with the score.</li>
            <li><b>Emerging:</b> last observed UTC day ≥ 3 items and ≥ 2 × the mean of the previous days (floor 0.5).</li>
          </ol>
        </Details>
      </Sec>

      {/* 8 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={8}>
        <Lead>Factual statements are taken out of the narratives and checked against documents Threadline retrieves. The
          search is automatic; AI only reads what was found and must quote it.</Lead>
        <Flow steps={[
          { icon: "🧵", t: "Most-discussed narratives", s: "largest first, up to 90 % of the posts", n: L(m.claims?.selection?.narratives_checked, " checked") },
          { icon: "🚮", t: "On-topic check", s: "spam removed; side discussions not fact-checked", n: L(m.claims?.selection ? Object.keys(m.claims.selection.off_topic || {}).length + Object.keys(m.claims.selection.side_discussion || {}).length : undefined, " set aside") },
          { icon: "✂", t: "AI extracts claims", s: "the narrative's central assertion + up to 2 more", n: L(m.claims?.claims, " claims") },
          { icon: "◆", t: "Checkable fact?", s: "opinion / joke / vague → not assessed", n: L(m.claims?.checkability_judged, " classified") },
          { icon: "🔎", t: "Automatic search", s: "3–6 keywords per claim, fact-checks + news", n: L(m.claims?.news_api_calls, " new searches") },
          { icon: "🗂", t: "Shared evidence pool", s: "every claim sees every headline found", n: L(m.claims?.shared_pool_headlines, " headlines") },
          { icon: "📋", t: "Shortlist", s: "12 most similar, 3 seats kept for denials" },
          { icon: "📄", t: "Read the article", s: "top 5: the sentences about the claim", n: L(m.claims?.articles?.fetched, " articles read") },
          { icon: "⚖", t: "Judge reads & quotes", s: "NVIDIA Nemotron 3 Ultra; busy → wait and retry" },
          { icon: "🛡", t: "Rule guards", s: "override the judge" },
          { icon: "🏁", t: "Verdict", s: "fixed rules (chapter 9)", tone: "good" },
        ]} />
        <Gate q="Is the claim a checkable fact?" yes={<>evidence is searched</>}
          no={<>marked <VerdictPill v="Insufficient Information" info={false} /> with the reason (opinion, prediction, joke, vague, no one named) — no search</>} />
        <h4 className="walk-h4">Where evidence comes from</h4>
        <Tiles items={[
          { icon: "✔", t: "Fact-checks", d: "Google Fact Check Tools API (published ClaimReview ratings). The judge confirms the review is about the same assertion.", n: L(m.claims?.factcheck_api_calls, " searches in the last run") },
          { icon: "📰", t: "News headlines", d: "Google News + Bing News RSS, one search per claim, 30 days before to 7 days after the date range — from 1 January of an earlier year when the claim names one (up to 5 years back).", n: L(m.claims?.news_api_calls, " new searches in the last run (others reused from the 24 h cache)") },
          { icon: "📄", t: "Article text", d: "For the 5 most relevant headlines the publisher's page is read and the 4 sentences closest to the claim are given to the judge with the headline. Google News links are matched to the publisher's own link through a Bing search for the same headline.", n: L(m.claims?.articles?.fetched, " pages read in the last run") },
          { icon: "🏛", t: "Trusted outlets in the data", d: "Posts and videos by recognised news outlets that were collected (never their comments).", n: L(m.claims?.trusted_outlet_posts, " outlet posts") },
          { icon: "📌", t: "Reference sources", d: "Accounts you mark as authoritative: their 3 most similar posts.", n: L(m.claims?.reference_sources, " sources") },
        ]} />
        <h4 className="walk-h4">Rule guards — applied after the AI, whatever it said</h4>
        <Tiles items={[
          { icon: "🛡", t: "Allegations are not facts", d: "“alleged”, “suspected”, “reportedly” headlines never confirm." },
          { icon: "🛡", t: "Jokes don't support", d: "Headlines about memes or reactions never confirm." },
          { icon: "🛡", t: "Quotes need a denial", d: "“X said …” is refuted only by a denial or misquote report." },
          { icon: "🛡", t: "Refuting needs opposite meaning", d: "Claim and headline must differ in negation." },
          { icon: "🛡", t: "Wrong person", d: "“X is a spy” when reports say “Y told X about a spy” → misattributed." },
          { icon: "🛡", t: "Verified quote", d: "The judge must quote the document; a quote not in it discards the judgement." },
          { icon: "🛡", t: "“No evidence” is not support", d: "“Officials found no evidence that X” undermines “X is a spy” — and supports “there is no evidence that X”." },
          { icon: "🛡", t: "Accusations are reported as accusations", d: "“X is accused of spying” is confirmed by headlines reporting the accusation; “X is a spy” is not." },
          { icon: "🛡", t: "Details must be confirmed", d: "Numbers (with their scale: 7 trillion ≠ 1.7 trillion) and, when headlines confirm only the core event, the names in the claim must appear in a supporting document." },
          { icon: "🛡", t: "Someone must be named", d: "“A person is confirmed to be a spy” names no one: not checkable." },
        ]} />
        <h4 className="walk-h4">Why every claim sees all the evidence</h4>
        <p className="small">Each claim's own search often misses the decisive report: “US finds no evidence China told Alice Huang to spy” was found while
          checking a neighbouring claim. So all searches go into one pool for the investigation, and each claim is judged against the 12 most similar
          headlines in that pool. Three of the 12 seats are reserved for the most similar denials, “no evidence” reports and debunks, so a crowd of
          similar allegation headlines cannot push them out.</p>
        <Details>
          <ul>
            <li>Selection: the largest narratives until they hold 90 % of the narrative posts (at least 30, at most 80), plus up to 10 smaller narratives seen on both platforms. Extraction: the AI reads the narrative's title and its 6 most typical posts; the narrative's central assertion is always one of its ≤ 3 claims; claims checked per run = 2 per selected narrative (min 60, max 150); assigned round-robin, largest narrative first. Before extraction, every narrative in which fewer than half of the posts name a search term in their text is shown to the AI (title + 4 sample posts; a comment comes with the title of the video it was posted under) and labelled about / side / spam. “Spam” whose posts mostly carry the topic only as a hashtag is removed from all results (posts counted as spam); “side” (mainly about other people or news, the topic only in passing, e.g. a news round-up) stays visible as “Side discussion” but gets no claims, and so does a narrative whose own title says it is unrelated to the topic. Claims are tidied (“J:” speaker labels removed, “2:025” repaired); a claim with a number or date absent from all its source posts is discarded; near-duplicates (cosine ≥ 0.88 / TF-IDF ≥ 0.6) merged; a claim is mapped to the items carrying it (cosine ≥ 0.72 / TF-IDF ≥ 0.33).</li>
            <li>Fact or opinion: rules first (subjective words, normative “should/must”, vague “some people say”) unless the claim reports speech; then the AI classifier (15 claims per call): verifiable fact / opinion / prediction / vague / joke.</li>
            <li>Keywords: proposed by the AI at extraction (3–6 words), else names + distinctive words. Fact Check API: the claim's keywords plus up to 4 topic terms searched once and shared; lexical shortlist (TF-IDF ≥ 0.12, top 8), then the judge confirms the same assertion (without AI: TF-IDF ≥ 0.35). Fact-checks of a photo/video are context only unless the claim is about that media.</li>
            <li>News: every check-worthy claim is searched first, and so is the title of every fact-checked narrative (framing such as “Posts mock claims that” removed), because a narrative names its story in other words than its claims; a third, refutation-seeking search per claim subject adds words used by denials and debunks (false, denies, “no evidence”, debunked, “fact check”, misleading, hoax), because plain keyword searches mostly return coverage that repeats an allegation (there is no “confirmed” search: it would return that same coverage). All results form a shared pool. These extra searches add candidates only: judging stays per claim, so they cost no judge calls. Each claim is judged against up to 12 pool headlines most similar to it (TF-IDF ≥ 0.1), 3 of them reserved for the most similar counter-reports (no evidence, denies, false, debunked, casts doubt). Feeds paced 1.5 s / 1 s, cached 24 h, skipped after repeated failures; syndicated copies (MSN, Yahoo) count as the original outlet. Alternatives: GDELT (one search per narrative) or off.</li>
            <li>Article text: for the top 5 headlines the page is fetched (8 s timeout, ≤ 2 MB, 1 s per host, host skipped after 2 failures, cached 7 days); only paragraph text is kept, and the ≤ 4 sentences most similar to the claim (≤ 700 characters) go to the judge after the headline. Google News links are JavaScript redirects, so the publisher link is found with a Bing News search for the same headline (≥ 85 % word overlap). Rule guards read the sentence the judge quoted.</li>
            <li>Stance labels: reports as fact, partially confirms, refutes, officials found no evidence, allegation/denial, joke/reaction, related other assertion, different subject, unrelated (dropped). “Partially confirms” = core event confirmed → supports with confidence ≤ 0.5, and only if every name and number in the claim appears in a supporting document. Misattribution only by the deterministic label rule, dropped when any headline applies the label to the claim's own subject. Accusations about a named person (spy, agent, fraud…) are checkable even when the classifier calls them opinion. A document supports an accusation (illegal, spy, crime, guilty, fraud, bribery, corruption, treason, theft, laundering) only if it states that accusation itself: “chips were diverted to China” does not confirm “X sold chips illegally”, and “affair with a suspected Chinese agent” does not confirm “X is a Chinese spy”.</li>
            <li>Conflicting statements found in the collected content (word-overlap candidates confirmed by the AI as being about the same subject and event) are shown as context only, never decisive. Each evidence card shows “Why this document is here”: the search keywords, dates, judge and role.</li>
          </ul>
        </Details>
      </Sec>

      {/* 9 ------------------------------------------------------------------------------------------------------ */}
      <Sec n={9}>
        <Lead>The verdict is decided by fixed rules over the judged documents, never by the AI directly. A single outlet is
          never enough.</Lead>
        <div className="grid-2">
          <div>
            <h4 className="walk-h4">Decision rules</h4>
            <Rules rows={[
              ["Opinion, prediction, joke, too vague", <VerdictPill v="Insufficient Information" info={false} />],
              ["Fact-check rated true · reference source states it · ≥ 2 independent outlets report it as fact", <VerdictPill v="Supported" info={false} />],
              ["Fact-check rated false · reference source contradicts · ≥ 2 outlets refute it", <VerdictPill v="Contradicted" info={false} />],
              ["Fact-check “misleading / missing context” · ≥ 2 outlets name another party · ≥ 2 outlets report officials found no evidence for a claim stated as fact · situation changed (outdated)", <VerdictPill v="Potentially Misleading" info={false} />],
              ["≥ 2 outlets (judged by the AI) cover an allegation the claim states as fact", <VerdictPill v="Potentially Misleading" info={false} />],
              ["A headline that does not itself state the claim's accusation (illegal, spy, fraud…) never counts as support", <VerdictPill v="Insufficient Information" info={false} />],
              ["No document, only one outlet, discussed but not as fact, evidence conflicts, or a detail (number, name) no source confirms", <VerdictPill v="Insufficient Information" info={false} />],
            ]} />
          </div>
          <div>
            <h4 className="walk-h4">{has ? "This investigation" : "Evidence strength"}</h4>
            {has && Object.keys(verdicts).length > 0 && <Funnel rows={["Supported", "Contradicted", "Potentially Misleading", "Insufficient Information"]
              .filter((v) => verdicts[v] != null).map((v) => ({ label: v, n: verdicts[v] }))} unit=" claims" />}
            <div className="tiers">
              <div className="small muted">Only the strongest tier present decides; weaker disagreeing documents are shown as “outweighed”.</div>
              {[["3", "Published fact-check", 100], ["2", "AI stance with verified quote", 66], ["1", "Word-overlap rule (no AI)", 33]].map(([n, t, w]) => (
                <div key={String(n)} className="tier"><span className="tier-n">tier {n}</span><div className="tier-bar" style={{ width: `${w}%` }}>{t}</div></div>))}
            </div>
          </div>
        </div>
        <h4 className="walk-h4">When the situation changed</h4>
        <OutdatedTimeline />
        <h4 className="walk-h4">Confidence</h4>
        <ConfidenceBuilder />
        <Details>
          <code className="formula">{`confidence = 0.45 base (0.40 for misattribution) + 0.25 if a fact-check decided + 0.12 × reference sources (max 2)
           + 0.06 × independent outlets (max 4) − 0.15 if only the lexical heuristic was available
news only (no fact-check, no reference source): capped at 0.70; at 0.50 if no outlet is on the recognised list
clamped to 0.20–0.95 · label: High ≥ 0.75 · Medium ≥ 0.55 · Low below`}</code>
          <p>Fixed values: conflicting evidence 0.35; Outdated, Accurate when posted or confirmed later 0.5 (0.4 when the posts predate the confirmation);
            “officials found no evidence” uses the formula above with base 0.45; detail not confirmed 0.45; no evidence found 0.5 (two or more sources searched)
            or 0.35; Insufficient Information 0.3.</p>
          <p>“Unproven is not false”: when outlets report that officials found no evidence, the verdict is Potentially Misleading (the claim presents as
            fact what investigators could not establish), never Contradicted.</p>
          <p>Changed situations: when supporting and contradicting reports do not overlap in time, the dates of the posts repeating the claim decide —
            most posts after the contradiction → Potentially Misleading “Outdated”; before → Supported “Accurate when posted”; the reverse order gives
            Supported (“confirmed later”, Low confidence) likewise. Overlapping dates stay “evidence conflicts” (Insufficient Information). One mis-dated page (at most 1 in 7 of the larger
            side) is ignored for this timing test, so a single SEO page stamped with an old date cannot hide a clear change.</p>
          <p>Framing indicators (urgency, unverified attribution, conspiracy, exaggeration, causal speculation, emotional language): keyword lexicons over the
            claim's first 5 source posts, shown with their trigger words; they never change the verdict.</p>
        </Details>
      </Sec>

      {/* 10 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={10}>
        <Lead>A narrative's verdict is worked out from its claims' verdicts, worst case first, every time the page opens.</Lead>
        <Rules rows={[
          [<>≥ 1 claim <VerdictPill v="Contradicted" info={false} /> or <VerdictPill v="Potentially Misleading" info={false} /> that the posts assert or relay</>, <span className="tag bucket bucket-misleading">Contains false or misleading claims</span>],
          [<>the posts <b>question</b> a claim rated <VerdictPill v="Contradicted" info={false} /> or <VerdictPill v="Potentially Misleading" info={false} /> (AI reads sample posts)</>, <span className="tag bucket bucket-pushback">Pushes back on a misleading claim</span>],
          [<>all checkable claims <VerdictPill v="Supported" info={false} /></>, <span className="tag bucket bucket-supported">Supported by credible reporting</span>],
          [<>some <VerdictPill v="Supported" info={false} />, the rest <VerdictPill v="Insufficient Information" info={false} /></>, <span className="tag bucket bucket-partly">Partly supported</span>],
          [<>none confirmed or refuted</>, <span className="tag bucket bucket-unverified">Not enough information</span>],
          [<>only opinions, reactions, vague statements</>, <span className="tag bucket bucket-opinion">Opinion and reaction</span>],
          [<>no claim extracted (not in the fact-check selection, or nothing factual)</>, <span className="tag bucket bucket-none">Not assessed</span>],
        ]} />
        <p className="small muted">“Why this assessment” quotes the deciding claims and names the fact-checks and outlets behind them.</p>
        <Tiles items={[
          { icon: "🎯", t: "The narrative's own point is checked", d: <>Claim extraction sees the narrative's title, and its central assertion is always the first claim, stated as the posts state it — so a narrative is judged on what it actually says, not on a side remark.<div className="tile-eg">“Jensen Huang is accused of being a Chinese spy” → claim “Jensen Huang is a Chinese spy”</div></> },
          { icon: "🚮", t: "Spam narratives are gone", d: "Narratives removed as off-topic spam (step 8) do not appear anywhere: their posts are counted as spam on the Overview.", tone: "good" },
        ]} />
      </Sec>

      {/* 11 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={11}>
        <Lead>Every pair of accounts that might be linked is scored on six signals. A pair is flagged only when several
          signals agree and at least one is about behaviour, not looks.</Lead>
        <div className="grid-2">
          <div>
            <h4 className="walk-h4">Six signals and their weight</h4>
            <div className="ind-list">
              {[["📝", "Near-identical content", 0.25, true], ["⏱", "Posting within 10 minutes", 0.25, true], ["↪", "Forwarding / linking each other", 0.15, true],
                ["🖼", "Re-used profile image", 0.15, false], ["📅", "Created ≤ 14 days apart", 0.10, false], ["🧵", "Same narratives", 0.10, false]].map(([i, t, w, b]) => (
                <div key={String(t)} className="ind"><span aria-hidden>{i}</span><span className="ind-t">{t}{b && <span className="tag tag-behav">behaviour</span>}</span>
                  <div className="ind-wbar"><div style={{ width: `${(w as number) * 400}%` }} /></div><span className="ind-w">{(w as number).toFixed(2)}</span></div>))}
            </div>
          </div>
          <div>
            <h4 className="walk-h4">The flag rule — all three must hold</h4>
            <div className="checks">
              <div className="check"><b>①</b> weighted score ≥ 0.35</div>
              <div className="check"><b>②</b> ≥ 2 strong signals (each ≥ 0.3)</div>
              <div className="check"><b>③</b> ≥ 1 of them is behaviour</div>
            </div>
            <div className="small muted">A shared stock avatar plus similar creation dates is a lead, not coordination.</div>
            {has && <Funnel rows={[{ label: "Account pairs scored", n: m.coordination?.pairs_scored ?? 0 }, { label: "Pairs flagged", n: m.coordination?.pairs_flagged ?? 0 },
              { label: "Clusters (groups)", n: m.coordination?.clusters ?? 0 }]} />}
            <Chips items={[["High", "cluster score ≥ 0.55"], ["Medium", "≥ 0.42"], ["Low", "below"]]} />
          </div>
        </div>
        <Details>
          <table className="tbl small"><thead><tr><th>Signal</th><th>Observation</th><th>Score 0–1</th><th className="num">Weight</th></tr></thead><tbody>
            <tr><td>Near-identical content</td><td>equal content hash, SimHash Hamming ≤ 10 or word 3-shingle Jaccard ≥ 0.5 (texts ≥ 30 chars), excluding copies of reference sources</td><td>min(1, copies ÷ 3)</td><td className="num">0.25</td></tr>
            <tr><td>Synchronised posting</td><td>posts in the same narrative (or same text) within the sync window (default 10 min)</td><td>min(1, (events − expected) ÷ 3), expected = n<sub>A</sub>·n<sub>B</sub>·2w ÷ span</td><td className="num">0.25</td></tr>
            <tr><td>Forwarding / linking</td><td>forwards of / links to the other account's posts</td><td>min(1, count ÷ 3 + 0.3 if reciprocal)</td><td className="num">0.15</td></tr>
            <tr><td>Re-used profile image</td><td>perceptual dHash Hamming ≤ 6; blank avatars ignored</td><td>0.8, or 1.0 if ≤ 2</td><td className="num">0.15</td></tr>
            <tr><td>Close creation dates</td><td>created ≤ 14 days apart (where exposed)</td><td>(1.0 if ≤ 7 d else 0.6) × (1.0 if both ≤ 180 d before the window else 0.3)</td><td className="num">0.10</td></tr>
            <tr><td>Shared narratives</td><td>Jaccard overlap of the narratives both post in (supporting only)</td><td>Jaccard</td><td className="num">0.10</td></tr>
          </tbody></table>
          <p>Candidate pairs come from shared content hashes, shared SimHash bands (8 × 16 bits; bands with &gt; 300 items skipped) and embedding similarity ≥ 0.9.
            Reference-source accounts are excluded, and posts copying a reference source within 72 h do not count as copied or synchronised.
            Each text's word shingles are computed once and reused across all its pairs (a bot farm can produce over a million candidate pairs:
            Artex AI, 1.1 million pairs, about 1 minute instead of 10).
            Clusters: Louvain communities (NetworkX, resolution 0.8, seed 42, weight = pair score) of ≥ 2 accounts; cluster score = mean flagged-pair score × (0.7 + 0.3 × graph density).
            Common control is inferred, not proven.</p>
        </Details>
      </Sec>

      {/* 12 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={12}>
        <Lead>For each narrative Threadline finds the earliest post it collected, follows forwards and links (confirmed) and
          copies (inferred), and marks hours with unusual bursts of activity.</Lead>
        <PropagationTimeline />
        {has && <Chips items={[
          [fmtN(m.propagation?.by_type?.["forward/confirmed"] ?? 0), "confirmed forwards / links"],
          [fmtN(m.propagation?.by_type?.["near_duplicate/inferred"] ?? 0), "inferred copies"],
          [fmtN(m.propagation?.by_type?.["cross_platform/inferred"] ?? 0), "jumps to another platform"],
          [fmtN(m.propagation?.spikes ?? 0), "spikes detected"],
        ]} />}
        <Details>
          <ul>
            <li><b>Earliest observed</b>: earliest member item inside the window — the earliest <i>collected</i> item, not necessarily the originator. Flagged “began before the date range?” when it is within 6 h of the window start.</li>
            <li><b>Confirmed links</b>: Telegram forward headers referencing a collected post; links (URL, YouTube video ID, t.me/channel/message) to an earlier collected post, also across platforms.</li>
            <li><b>Inferred links</b>: for an item without a confirmed source, the earliest earlier item in the same narrative by another account with SimHash Hamming ≤ 10 or similarity ≥ 0.9 (direction from timestamps); and the first item on each additional platform.</li>
            <li><b>Spikes</b>: hourly counts; robust z = 0.6745 × (count − median) ÷ MAD (MAD ≥ 0.5); spike when z ≥ 3.5 and ≥ 3 items; per narrative and overall when the series has ≥ 6 items.</li>
          </ul>
        </Details>
      </Sec>

      {/* 13 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={13}>
        <Lead>AI writes and reads text. Everything that is counted, scored or decided is done by rules and mathematics.</Lead>
        <AiMatrix />
        <div className="grid-2">
          <div>
            <h4 className="walk-h4">Safety layers around every AI answer</h4>
            <div className="layers">
              {["Strict answer format (JSON schema) — invalid answers retried once, then discarded",
                "Grounding — numbers, quotes and claims must appear in the source text",
                "Rule guards — fixed rules override the judge (chapter 8)",
                "Fixed verdict rules — AI never sets a verdict or a score",
                "Audit log — every call recorded: model, task, time, cache hit"].map((t, k) => <div key={k} className="layer" style={{ marginLeft: k * 10 }}>{t}</div>)}
            </div>
          </div>
          <div>
            {has && m.llm_calls?.by_task && <><h4 className="walk-h4">AI calls in this investigation, by task</h4>
              <Funnel rows={Object.entries(m.llm_calls.by_task as Record<string, number>).sort((a, b) => b[1] - a[1])
                .map(([k, n]) => ({ label: k.replace(/_/g, " "), n }))} />
              <div className="small muted">{fmtN(m.llm_calls.cached)} of {fmtN(m.llm_calls.total)} answered from the cache (same question, same answer).</div></>}
          </div>
        </div>
        <Details>
          <ul>
            <li>One text model for every AI task: NVIDIA Nemotron 3 Ultra (550 B parameters, mixture of experts) on the build.nvidia.com free trial endpoint, set by NVIDIA_MODEL; thinking off. Embeddings: {st?.llm.embedding_model ?? "bge-m3"} in Ollama on this machine.</li>
            <li>Reproducible: judge tasks at temperature 0, writing tasks (titles, claim extraction) at 0.3 (at 0 the model fell into repetition loops); every free-text field has a maximum length enforced by the server; answers cached by prompt hash, so a re-run reuses them.</li>
            <li>Resilient: ≥ 1.6 s between calls (trial limit ~40 per minute; bursts of ~8 calls in 2 s are refused), up to 4 calls in flight in the claims step; a “too many requests” answer pauses every call, then they are retried (5, 15, 30 s) and waited out (30, 60, 120 s); an item still unanswered uses the deterministic method for that item, labelled, and the run log says so.</li>
            <li>Trial terms cover prototyping and evaluation; production use needs an NVIDIA AI Enterprise licence.</li>
            <li>The judge reads only documents Threadline retrieved; it never searches. AI does not compute similarity, clusters, coordination, origin, propagation, spikes or confidence.</li>
          </ul>
        </Details>
      </Sec>

      {/* 14 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={14}>
        <Lead>Only what the platforms report is shown. Nothing is estimated; a missing figure shows “–”.</Lead>
        <table className="tbl small eng-table"><thead><tr><th /><th><span className="dot-tg" /> Telegram</th><th><span className="dot-yt" /> YouTube</th></tr></thead><tbody>
          <tr><td>👁 Views</td><td>message views</td><td>video views</td></tr>
          <tr><td>❤ Likes / reactions</td><td>all emoji reactions added up</td><td>likes (videos and comments)</td></tr>
          <tr><td>↪ Forwards</td><td>forwards</td><td>—</td></tr>
          <tr><td>💬 Comments / replies</td><td>replies in the discussion group</td><td>comments + replies</td></tr>
        </tbody></table>
        <p className="small muted">Interactions = likes/reactions + forwards + comments/replies (views excluded). The Content Explorer's “most engagement” sort uses
          views + 10 × likes + 20 × forwards as a ranking key only.</p>
      </Sec>

      {/* 15 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={15}>
        <Lead>The time left is predicted from how long each step took last time, then corrected by this run's actual pace.</Lead>
        <Flow steps={[
          { icon: "📒", t: "Plan at start", s: "this investigation's previous run (warm cache if re-run within 24 h)" },
          { icon: "📏", t: "Per unit of work", s: "per narrative, per claim, per search" },
          { icon: "🏃", t: "Blend in live pace", s: "weight done ÷ (10 + done)" },
          { icon: "⏳", t: "Countdown", s: "ticks each second, glides to new estimates", tone: "good" },
        ]} />
        <h4 className="walk-h4">If a run fails or is interrupted</h4>
        <Tiles items={[
          { icon: "▶", t: "Resume", d: "A failed analysis restarts from the failed step: narratives (and claims) already made are kept, so an out-of-memory error at coordination does not repeat an hour of AI work." },
          { icon: "📜", t: "Full log kept", d: "The collection & analysis log keeps every earlier line until a run completes with no errors; earlier runs appear under a divider." },
          { icon: "📐", t: "Learned durations", d: "A claim's cost is measured from earlier investigations' first runs (it is far more than one AI call: fact-check matching, conflict checks, Bing look-ups, article reads, waits after “too many requests”). How many claims and searches a run makes is learned from earlier runs too; collection time per window-day comes from earlier collections." },
          { icon: "⚡", t: "Parallel AI calls", d: "In the claims step 4 AI calls and 3 news searches are in flight at once (an AI answer takes 5–30 s). Pacing stays global: one new AI call every 1.6 s at most, Google and Bing each one request at a time. Results are stored in the planned order, so verdicts do not depend on which answer came back first." },
          { icon: "🔁", t: "Re-checks count", d: "A Re-check or Resume records the steps it ran, so the next estimate knows how long checking claims took." },
          { icon: "🧊", t: "Stored answers checked", d: "A re-analysis within 24 h is first planned as a quick re-run (AI answers stored). Once 5 AI calls show that fewer than half come from storage (e.g. after a change to the prompts), the first-run record is used instead." },
          { icon: "🧭", t: "Wrong plan dropped", d: "When a step runs more than 3× faster or slower than planned after 3 units, the estimate uses only this run's own pace for that step." },
          { icon: "🧠", t: "Memory-safe", d: "Large similarity matrices are processed in row blocks; the embedding model is released as soon as the vectors are made." },
        ]} />
      </Sec>

      {/* 16 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={16}>
        <Tiles items={[
          { icon: "🧾", t: "JSON", d: "The whole investigation, or one narrative / claim / cluster: settings, provenance, all evidence, pair signals, links, items." },
          { icon: "📑", t: "CSV", d: "items (with engagement and media columns), accounts, narratives, claims, coordination pairs and clusters, propagation." },
          { icon: "📰", t: "HTML intelligence report", d: "Executive summary, the 12 largest narratives with timelines and evidence, claims, clusters, propagation. Printable; also per finding." },
          { icon: "🔒", t: "Never exported", d: "Credentials and session data. Timestamps are UTC ISO-8601.", tone: "good" },
        ]} />
      </Sec>

      {/* 17 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={17}>
        {evaluation.loading ? <Loading /> : evaluation.data ? <Evaluation e={evaluation.data} /> : <>
          <Lead>Accuracy is only measured against labelled data. No real-world accuracy figure is claimed.</Lead>
          <Tiles items={[
            { icon: "🧪", t: "Synthetic test set", d: "The demonstration dataset has a known answer; a demo investigation scores itself here (clustering, verdicts, origin, coordination)." },
            { icon: "🔍", t: "Hand audits", d: "Real investigations were checked claim by claim; every rule guard in chapter 8 fixes an error found that way." },
            { icon: "🧷", t: "Automated tests", d: "Text utilities, spam rules, verdict rules and guards, confidence, coordination, collectors (recorded API answers), run-time estimate, exports, API, end-to-end demo." },
          ]} /></>}
      </Sec>

      {/* 18 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={18}>
        <div className="grid-3">
          <div><h4 className="walk-h4">May flag wrongly</h4><ul className="lim">
            <li>Newsrooms republishing the same wire copy (unless the source is marked as reference)</li>
            <li>Fans reacting within minutes to breaking news</li>
            <li>Shared stock (non-blank) profile pictures</li>
            <li>A headline about a closely related but different fact</li>
            <li>Offline word rule misreading a negation</li></ul></div>
          <div><h4 className="walk-h4">May miss</h4><ul className="lim">
            <li>Coordination with paraphrased text, staggered timing, or one signal</li>
            <li>Private groups, deleted posts, other platforms, channels not discovered</li>
            <li>Claims made only in video, audio or images</li>
            <li>True claims reported by fewer than two outlets (Insufficient Information)</li>
            <li>Conspiracy statements phrased as opinion</li>
            <li>Cross-language links in offline (TF-IDF) mode</li></ul></div>
          <div><h4 className="walk-h4">Assumptions and limits</h4><ul className="lim">
            <li>Telegram: public channels only; no global keyword search without Premium</li>
            <li>Telegram media stored as metadata, not shown</li>
            <li>The AI model can mis-summarise or misjudge a headline: outputs are grounded, rule-guarded and labelled; review before publishing</li>
            <li>The AI model is a hosted service: posts and headlines it reads are sent to NVIDIA</li>
            <li>Thresholds tuned on synthetic + audited data; re-validate per deployment</li>
            <li>News RSS feeds are public; commercial use should check their terms</li>
            <li>One machine, no login; localhost only unless LAN mode is enabled</li>
            <li>Stored in UTC, shown in the viewer's own time zone; date ranges read in the time zone of whoever set them; daily charts by UTC day</li></ul></div>
        </div>
      </Sec>

      {/* 19 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={19}>
        <Tiles items={[
          { icon: "🔑", t: "Keys stay on the server", d: "Credentials live in .env (not in version control); the app shows only whether each is set." },
          { icon: "📁", t: "Session outside the project", d: "The Telegram session file can be encrypted with socmint telegram-secure-session." },
          { icon: "🏠", t: "Local data", d: "Everything is stored in the local database; deleting an investigation removes its records." },
          { icon: "🏷", t: "Synthetic data labelled", d: "Demo records are marked SYNTHETIC in the app, exports and reports." },
          { icon: "⚖", t: "Regulation", d: "Built for deployments under UAE PDPL and DIFC/ADGM rules (local processing, minimisation, deletion); a legal assessment per use case remains the operator's." },
        ]} />
      </Sec>

      {/* 20 ----------------------------------------------------------------------------------------------------- */}
      <Sec n={20}>
        <div className="tech">
          {["Python 3.12", "FastAPI + Uvicorn", "SQLite (WAL, FTS5)", "Telethon (MTProto)", "httpx", "scikit-learn (TF-IDF, agglomerative clustering)",
            "NumPy / SciPy", "Google Fact Check Tools API", "Google News / Bing News RSS", "GDELT DOC 2.0 API (optional)", "NetworkX (Louvain)", "Pillow (perceptual hashing)",
            "Pydantic (schema validation)", "Jinja2 (HTML reports)", "cryptography (Fernet session encryption)", "NVIDIA Nemotron 3 Ultra (build.nvidia.com)", "Ollama · bge-m3", "React 19 + TypeScript", "Vite", "Apache ECharts", "pytest"].map((t) => <span key={t} className="tech-chip">{t}</span>)}
        </div>
      </Sec>

      <LabelReference />
    </div>
  );
}

function Sec({ n, subtitle, children }: { n: number; subtitle?: string; children: ReactNode }) {
  const [icon, title] = CHAPTERS[n - 1];
  return <div id={`w${n}`}><Card title={<><span className="sec-icon" aria-hidden>{icon}</span>{n}. {title}</>} subtitle={subtitle}>{children}</Card></div>;
}

/* ---------- illustrations ------------------------------------------------------------------------------------ */

function VectorIllustration() {
  const posts: [string, string, number, number, string][] = [
    ["EN", "“Nvidia's board brings Huang back as CEO”", 300, 70, "var(--brand-indigo)"],
    ["DE", "“Nvidia-Vorstand holt Huang als CEO zurück”", 330, 96, "var(--brand-indigo)"],
    ["EN", "“Huang returns to lead Nvidia after board vote”", 285, 112, "var(--brand-indigo)"],
    ["EN", "“BTC 97,120 $ ▲ 2.1 % #crypto”", 520, 190, "#9aa4b2"],
  ];
  return (
    <svg viewBox="0 0 640 230" className="ill" role="img" aria-label="Posts with the same meaning land close together">
      {posts.map(([lang, t, , , ], k) => (
        <g key={k}><rect x={6} y={14 + k * 52} width={222} height={40} rx={8} fill="var(--surface)" stroke="var(--line)" />
          <text x={16} y={30 + k * 52} fontSize={10} fill="var(--muted)">{lang}</text>
          <text x={16} y={45 + k * 52} fontSize={10.5} fill="var(--ink)">{t.length > 41 ? t.slice(0, 40) + "…”" : t}</text></g>))}
      <text x={234} y={122} fontSize={20} fill="var(--muted)">→</text>
      <rect x={256} y={10} width={378} height={212} rx={10} fill="var(--brand-tint)" />
      <text x={268} y={30} fontSize={11} fill="var(--ink-2)">meaning space (simplified to 2-D)</text>
      <circle cx={308} cy={96} r={46} fill="none" stroke="var(--brand-indigo)" strokeDasharray="4 4" opacity={0.6} />
      {posts.map(([, , x, y, c], k) => <circle key={k} cx={x} cy={y} r={8} fill={c} stroke="#fff" strokeWidth={2} />)}
      <text x={360} y={84} fontSize={11} fill="var(--ink)">same meaning → close</text>
      <text x={360} y={99} fontSize={11} fill="var(--ink)">(also across languages)</text>
      <text x={436} y={214} fontSize={11} fill="var(--ink)">unrelated → far away</text>
    </svg>
  );
}

function ClusterIllustration() {
  const groups: [number, number, string, string][] = [[120, 80, "#257de0", "Narrative A"], [300, 110, "#f47230", "Narrative B"], [480, 70, "#00b894", "Narrative C"]];
  const rnd = (i: number) => (Math.sin(i * 12.9898) * 43758.5453) % 1;
  return (
    <svg viewBox="0 0 620 190" className="ill" role="img" aria-label="Posts grouped into narratives; loose posts stay unclustered">
      {groups.map(([cx, cy, c, t], g) => (
        <g key={g}>
          <circle cx={cx} cy={cy} r={52} fill="none" stroke={c} strokeDasharray="5 4" />
          {Array.from({ length: 9 }, (_, i) => <circle key={i} cx={cx + rnd(g * 20 + i) * 38} cy={cy + rnd(g * 20 + i + 7) * 34} r={6} fill={c} stroke="#fff" strokeWidth={2} />)}
          <text x={cx} y={cy + 72} fontSize={12} textAnchor="middle" fill="var(--ink)" fontWeight={600}>{t}</text>
        </g>))}
      {[[200, 30], [215, 160], [395, 175], [570, 150], [40, 165], [590, 30]].map(([x, y], i) => <circle key={i} cx={x} cy={y} r={5} fill="#9aa4b2" stroke="#fff" strokeWidth={2} />)}
      <text x={595} y={182} fontSize={11} textAnchor="end" fill="var(--muted)">grey = not part of any narrative</text>
    </svg>
  );
}

function OutdatedTimeline() {
  return (
    <svg viewBox="0 0 720 150" className="ill" role="img" aria-label="Outdated claims: posts after the situation changed">
      <line x1={20} y1={70} x2={700} y2={70} stroke="var(--line)" strokeWidth={3} />
      <rect x={20} y={58} width={320} height={24} rx={6} fill="#e8f7ec" />
      <text x={30} y={74} fontSize={11} fill="var(--good-ink)">reports confirm the claim</text>
      <rect x={350} y={58} width={350} height={24} rx={6} fill="#fdecea" />
      <text x={360} y={74} fontSize={11} fill="var(--critical-ink)">later reports say it changed</text>
      <line x1={345} y1={40} x2={345} y2={100} stroke="var(--ink-2)" strokeDasharray="3 3" />
      <text x={345} y={34} fontSize={11} textAnchor="middle" fill="var(--ink-2)">situation changes</text>
      {[80, 150, 230].map((x) => <circle key={x} cx={x} cy={112} r={7} fill="var(--good)" stroke="#fff" strokeWidth={2} />)}
      {[420, 500, 590, 650].map((x) => <circle key={x} cx={x} cy={112} r={7} fill="var(--serious)" stroke="#fff" strokeWidth={2} />)}
      <text x={150} y={140} fontSize={11.5} textAnchor="middle" fill="var(--ink)">posts mostly before → Supported “accurate when posted”</text>
      <text x={540} y={140} fontSize={11.5} textAnchor="middle" fill="var(--ink)">posts mostly after → Potentially Misleading “outdated”</text>
    </svg>
  );
}

function ConfidenceBuilder() {
  const parts: [string, number, string][] = [["base", 0.45, "#c7c2ee"], ["fact-check decided the verdict", 0.25, "#8f86e0"],
    ["reference sources × 0.12 (max 2)", 0.12, "#6a5fd8"], ["independent outlets × 0.06 (max 4)", 0.12, "#4b3fd6"]];
  return (
    <div className="conf-b">
      <div className="conf-stack">{parts.map(([t, v, c]) => <div key={t} style={{ width: `${v * 100}%`, background: c }} title={`${t}: +${v}`}>+{v}</div>)}</div>
      <div className="conf-legend">{parts.map(([t, v, c]) => <span key={t}><i style={{ background: c }} />{t} <b>+{v}</b></span>)}</div>
      <div className="conf-scale">
        <div className="cs low" style={{ width: "55%" }}>Low &lt; 0.55</div><div className="cs med" style={{ width: "20%" }}>Medium</div>
        <div className="cs high" style={{ width: "20%" }}>High ≥ 0.75</div><div className="cs cap" style={{ width: "5%" }} title="maximum 0.95" />
      </div>
      <div className="small muted">News alone is capped at 0.70 (0.50 if no outlet is on the recognised list), so it can never reach High. −0.15 when only the word rule was available. Range 0.20–0.95.</div>
    </div>
  );
}

function PropagationTimeline() {
  const nodes: [number, string, string, string][] = [[70, "#4B3FD6", "First observed post", "origin (earliest collected)"], [260, "#4B3FD6", "Forward", "confirmed (forward header)"],
    [460, "#4B3FD6", "Near-copy", "inferred (same text, later)"], [650, "#E40E53", "YouTube video", "inferred (first on new platform)"]];
  const y = 74;
  const spikeX = 40 + 9 * 38;
  return (
    <svg viewBox="0 0 760 250" className="ill" role="img" aria-label="Origin, confirmed and inferred links, and a spike">
      <defs><marker id="pa" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="var(--ink-2)" /></marker></defs>
      <line x1={86} y1={y} x2={242} y2={y} stroke="var(--ink-2)" strokeWidth={2} markerEnd="url(#pa)" />
      <path d={`M 80 ${y - 12} Q 265 -6 446 ${y - 12}`} fill="none" stroke="var(--ink-2)" strokeWidth={2} strokeDasharray="6 5" markerEnd="url(#pa)" />
      <line x1={476} y1={y} x2={632} y2={y} stroke="var(--brand-magenta)" strokeWidth={2} strokeDasharray="6 5" markerEnd="url(#pa)" />
      {nodes.map(([x, c, t, sub]) => (
        <g key={t}><circle cx={x} cy={y} r={13} fill={c} stroke="#fff" strokeWidth={3} />
          <text x={x} y={y + 32} fontSize={11.5} textAnchor="middle" fontWeight={600} fill="var(--ink)">{t}</text>
          <text x={x} y={y + 46} fontSize={10} textAnchor="middle" fill="var(--muted)">{sub}</text></g>))}
      <text x={720} y={y - 32} fontSize={10.5} textAnchor="end" fill="var(--muted)">— confirmed · - - inferred</text>
      {[3, 2, 4, 3, 2, 3, 4, 2, 3, 18, 6, 3, 2, 3, 2, 4, 3, 2].map((h, i) => (
        <rect key={i} x={40 + i * 38} y={232 - h * 3.4} width={26} height={h * 3.4} rx={3} fill={h > 10 ? "var(--brand-indigo)" : "#c7c2ee"} />))}
      <text x={spikeX + 34} y={186} fontSize={12} fill="var(--ink)">◀ spike: robust z ≥ 3.5</text>
      <text x={40} y={248} fontSize={10} fill="var(--muted)">posts per hour →</text>
    </svg>
  );
}

function AiMatrix() {
  const rows: [string, string, string, string][] = [
    ["Find posts (search, discovery)", "●", "", "suggests Telegram channel names"],
    ["Text vectors (meaning)", "", "bge-m3", ""],
    ["Spam and hijack detection", "●", "", ""],
    ["Group posts into narratives", "●", "", "only ≤ 80 texts, checked by rules"],
    ["Narrative titles and summaries", "", "", "Nemotron 3 Ultra"],
    ["Off-topic / side-discussion narratives", "text mentions first", "", "Nemotron 3 Ultra"],
    ["Extract claims + search keywords", "", "", "Nemotron 3 Ultra"],
    ["Fact or opinion?", "rules first", "", "Nemotron 3 Ultra"],
    ["Search for evidence", "●", "", ""],
    ["Judge each document (with quote)", "guards after", "", "Nemotron 3 Ultra"],
    ["Verdict and confidence", "●", "", ""],
    ["Coordination, origin, spikes", "●", "", ""],
  ];
  return (
    <table className="tbl small ai-matrix"><thead><tr><th>Task</th><th>📏 Rules & maths</th><th>💻 Local (Ollama)</th><th>☁ NVIDIA AI model</th></tr></thead>
      <tbody>{rows.map(([t, a, b, c]) => <tr key={t}><td>{t}</td><td>{a}</td><td>{b}</td><td>{c}</td></tr>)}</tbody></table>
  );
}

function LabelReference() {
  const [q, setQ] = useState("");
  const keys = useMemo(() => Object.keys(GLOSSARY), []);
  const match = (k: string) => {
    if (!q.trim()) return true;
    const g = GLOSSARY[k];
    return `${g.t} ${g.d} ${g.h ?? ""}`.toLowerCase().includes(q.toLowerCase());
  };
  return (
    <div id="labels"><Card title={<><span className="sec-icon" aria-hidden>📖</span>21. Label reference</>} subtitle={`Every label in the dashboard (${keys.length} definitions) — the same text as its ⓘ button`}>
      <input className="search gloss-search" placeholder="Filter labels…" value={q} onChange={(e) => setQ(e.target.value)} />
      {GLOSSARY_SECTIONS.map((sec) => {
        const ks = keys.filter((k) => GLOSSARY[k].section === sec && match(k));
        if (!ks.length) return null;
        return <details key={sec} className="gloss-sec" open={!!q.trim()}><summary><h4>{sec} <span className="muted small">({ks.length})</span></h4></summary>
          <div className="gloss">{ks.map((k) => {
            const g = GLOSSARY[k];
            return [<div key={k + "t"} id={`lbl-${k.replace(/[^\w-]/g, "_")}`}>{g.t}<InfoTip k={k} /></div>,
              <div key={k + "d"}>{g.d}{g.h && <><br /><span className="muted">{g.h}</span></>}{g.s && <><br /><span className="muted">{g.s}</span></>}</div>];
          })}</div></details>;
      })}
    </Card></div>
  );
}

function Evaluation({ e }: { e: any }) { // eslint-disable-line @typescript-eslint/no-explicit-any
  return (
    <div>
      <div className="warn-note">⚠ {e.disclaimer}</div>
      <div className="stats">
        <Stat label="Coordination detection" value={`F1 ${e.coordination.f1}`} sub={`precision ${e.coordination.precision} · recall ${e.coordination.recall} · ${e.coordination.must_not_flag_violations.length} trap violations`} />
        <Stat label="Claim verdicts" value={`${Math.round(e.claims.verdict_accuracy_overall * 100)}%`} sub={`${e.claims.extracted}/${e.claims.ground_truth_claims} ground-truth claims extracted`} />
        <Stat label="Origin (earliest observed)" value={`${e.origin.correct}/${e.origin.total}`} sub="narratives with the correct earliest item" />
        <Stat label="Narrative clustering" value={`purity ${e.narratives.purity}`} sub={`ARI ${e.narratives.adjusted_rand_index} · NMI ${e.narratives.nmi} · coverage ${e.narratives.coverage}`} />
        <Stat label="Forward chains" value={`${e.propagation.forward_edges_recovered}/${e.propagation.forward_edges_expected}`} sub="confirmed forwards recovered" />
      </div>
      <Details label="Claim-by-claim results">
        <table className="tbl small"><thead><tr><th>Ground-truth claim</th><th>Expected</th><th>System verdict</th><th /></tr></thead><tbody>
          {e.claims.details.map((d: { claim: string; expected: string; verdict: string | null; correct: boolean }) => (
            <tr key={d.claim}><td>{d.claim}</td><td>{d.expected}</td><td>{d.verdict ?? "not extracted"}</td><td>{d.correct ? "✓" : "✕"}</td></tr>))}
        </tbody></table>
      </Details>
    </div>
  );
}

function ArchitectureDiagram() {
  const INDIGO = "#23188D", MUTED = "#667085", TEXT = "#16202c", SUB = "#475467";
  const box = (x: number, y: number, w: number, h: number, title: string, lines: string[], fill: string, stroke: string) => (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={10} fill={fill} stroke={stroke} strokeWidth={1.5} />
      <text x={x + 14} y={y + 25} fontWeight={700} fontSize={14} fill={TEXT}>{title}</text>
      {lines.map((l, i) => <text key={i} x={x + 14} y={y + 45 + i * 16} fontSize={11.5} fill={SUB}>{l}</text>)}
    </g>
  );
  const line = (d: string) => <path d={d} fill="none" stroke={MUTED} strokeWidth={1.6} markerEnd="url(#ah)" />;
  const steps: [string, string][] = [
    ["Clean", "remove spam and hijacked hashtags"],
    ["Group into narratives", "posts telling the same story"],
    ["Check claims", "against fact-checks and news"],
    ["Find coordination", "accounts acting together"],
    ["Trace origin & spread", "first post, copies, spikes"],
  ];
  const head = (x: number, n: string, t: string) => (
    <g><circle cx={x + 9} cy={17} r={9} fill={INDIGO} /><text x={x + 9} y={21} fontSize={11} fontWeight={700} fill="#fff" textAnchor="middle">{n}</text>
      <text x={x + 24} y={21} fontSize={12} fontWeight={700} fill={INDIGO} letterSpacing={0.6}>{t}</text></g>
  );
  return (
    <svg viewBox="0 0 1000 420" className="arch" role="img" aria-label="How Threadline works: sources, collect and store, analyse in five steps, results; helpers below">
      <defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill={MUTED} /></marker></defs>
      {head(20, "1", "SOURCES")}{head(240, "2", "COLLECT & STORE")}{head(470, "3", "ANALYSE")}{head(810, "4", "RESULTS")}

      {box(20, 44, 180, 70, "✈ Telegram ☁", ["public channels & groups"], "#eeedfb", "#4b3fd6")}
      {box(20, 134, 180, 70, "▶ YouTube ☁", ["videos, comments,", "channels"], "#fde7ee", "#e40e53")}

      {box(240, 44, 190, 70, "📡 Collect", ["your search terms", "within your date range"], "#f1effb", "#9b93d9")}
      {box(240, 150, 190, 70, "🗄 Database", ["every post and result,", "stored on this machine"], "#f2f4f7", "#98a2b3")}

      <rect x={470} y={44} width={300} height={246} rx={10} fill="#f1effb" stroke="#9b93d9" strokeWidth={1.5} />
      {steps.map(([t, d], i) => {
        const y = 56 + i * 46;
        return <g key={t}>
          <rect x={482} y={y} width={276} height={38} rx={7} fill="#fff" stroke="#d6d2f0" />
          <circle cx={500} cy={y + 19} r={10} fill={INDIGO} />
          <text x={500} y={y + 23} fontSize={11} fontWeight={700} fill="#fff" textAnchor="middle">{i + 1}</text>
          <text x={518} y={y + 16} fontSize={12.5} fontWeight={700} fill={TEXT}>{t}</text>
          <text x={518} y={y + 31} fontSize={11} fill={SUB}>{d}</text>
          {i < steps.length - 1 && <line x1={500} y1={y + 29} x2={500} y2={y + 46} stroke="#b9b3e6" strokeWidth={1.5} />}
        </g>;
      })}

      {box(810, 44, 170, 104, "🖥 Dashboard", ["narratives, verdicts,", "networks, timelines;", "the evidence behind", "every finding"], "#ecfdf3", "#0aac23")}
      {box(810, 168, 170, 86, "📑 Exports", ["JSON · CSV", "HTML intelligence", "report"], "#ecfdf3", "#0aac23")}

      {line("M 200 79 L 238 79")}{line("M 200 169 L 220 169 L 220 100 L 238 100")}
      {line("M 335 114 L 335 148")}{line("M 430 185 L 468 185")}
      {line("M 770 96 L 808 96")}{line("M 770 211 L 808 211")}

      <text x={20} y={366} fontSize={12} fontWeight={700} fill={MUTED} letterSpacing={0.6}>HELPERS USED</text>
      <text x={20} y={382} fontSize={12} fontWeight={700} fill={MUTED} letterSpacing={0.6}>INSIDE THE ANALYSIS →</text>
      {box(240, 342, 190, 66, "🧭 Meaning model", ["bge-m3, on this machine:", "finds posts that say the same"], "#fff", "#d0d5dd")}
      {box(470, 342, 300, 66, "🧠 NVIDIA AI model ☁", ["writes narrative titles, extracts claims,", "reads evidence — rules decide verdicts"], "#eef4ff", "#5b8def")}
      {box(810, 342, 170, 66, "📰 Evidence ☁", ["Fact Check API,", "Google + Bing News"], "#fff", "#d0d5dd")}
      {line("M 335 342 L 335 314 L 520 314 L 520 292")}
      {line("M 620 342 L 620 292")}
      {line("M 895 342 L 895 314 L 720 314 L 720 292")}
    </svg>
  );
}
