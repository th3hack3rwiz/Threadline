import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, Account, Item, Narrative } from "../api";
import { ItemCard } from "../components/Evidence";
import { useInv } from "../components/Layout";
import { Card, Empty, ErrorBox, InfoTip, Loading } from "../components/ui";

export default function Content() {
  const { inv, version } = useInv();
  const [sp, setSp] = useSearchParams();
  const f: Record<string, string> = Object.fromEntries(sp.entries());
  // default view: spam excluded ("all" shows everything); an account link shows all of that account's posts
  if (!f.quality) f.quality = f.account_id || f.account_ids ? "all" : "clean";
  const [q, setQ] = useState(f.q ?? "");
  const [res, setRes] = useState<{ total: number; items: Item[]; page: number; page_size: number } | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [narratives, setNarratives] = useState<Narrative[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);

  useEffect(() => {
    api.narratives(inv.id).then(setNarratives).catch(() => {});
    api.accounts(inv.id, { limit: 500 }).then(setAccounts).catch(() => {});
  }, [inv.id, version]);

  useEffect(() => {
    setRes(null);
    api.items(inv.id, { ...f, page_size: 40 }).then(setRes).catch(setErr);
  }, [inv.id, sp.toString(), version]); // eslint-disable-line react-hooks/exhaustive-deps

  const set = (k: string, v: string) => {
    const n = new URLSearchParams(sp);
    if (v) n.set(k, v); else n.delete(k);
    if (k !== "page") n.delete("page");
    setSp(n);
  };
  const page = Number(f.page ?? 1);
  const pages = res ? Math.max(1, Math.ceil(res.total / res.page_size)) : 1;

  return (
    <div className="stack">
      <Card>
        <form className="filters" onSubmit={(e) => { e.preventDefault(); set("q", q); }}>
          <span className="filter-lbl">Search<InfoTip k="content.search" /></span>
          <input className="search" placeholder="Full-text search (any language)…" value={q} onChange={(e) => setQ(e.target.value)} />
          <span className="filter-lbl">Filters<InfoTip k="content.filters" /></span>
          <select value={f.platform ?? ""} onChange={(e) => set("platform", e.target.value)} aria-label="Platform">
            <option value="">All platforms</option><option value="telegram">Telegram</option><option value="youtube">YouTube</option>
          </select>
          <select value={f.item_type ?? ""} onChange={(e) => set("item_type", e.target.value)} aria-label="Type">
            <option value="">All types</option><option value="tg_message">Telegram posts</option><option value="yt_video">YouTube videos</option>
            <option value="yt_comment">YouTube comments</option><option value="yt_reply">YouTube replies</option>
          </select>
          <select value={f.narrative_id ?? ""} onChange={(e) => set("narrative_id", e.target.value)} aria-label="Narrative" className="wide-select">
            <option value="">All narratives</option><option value="none">— Not in any narrative —</option>
            {narratives.map((n) => <option key={n.id} value={n.id}>{n.title.slice(0, 70)}</option>)}
          </select>
          <select value={f.account_id ?? ""} onChange={(e) => set("account_id", e.target.value)} aria-label="Account / source" className="wide-select">
            <option value="">All accounts & sources</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.display_name ?? a.handle ?? a.id} ({a.platform}, {a.items})</option>)}
          </select>
          <select value={f.quality} onChange={(e) => set("quality", e.target.value)} aria-label="Spam filter">
            <option value="clean">Exclude spam</option><option value="all">All content (incl. spam)</option><option value="spam">Spam / hashtag hijacking only</option>
          </select>
          <input type="date" value={f.start ?? ""} onChange={(e) => set("start", e.target.value)} aria-label="From" />
          <input type="date" value={f.end ?? ""} onChange={(e) => set("end", e.target.value)} aria-label="To" />
          <span className="filter-lbl">Sort<InfoTip k="content.sort" /></span>
          <select value={f.sort ?? "time_desc"} onChange={(e) => set("sort", e.target.value)} aria-label="Sort">
            <option value="time_desc">Newest first</option><option value="time_asc">Oldest first</option><option value="engagement">Most engagement</option>
          </select>
          <button className="btn">Search</button>
          {sp.toString() && <button type="button" className="link" onClick={() => { setQ(""); setSp(new URLSearchParams()); }}>Clear filters</button>}
        </form>
      </Card>
      {err ? <ErrorBox error={err} /> : null}
      {!res ? <Loading /> : (
        <>
          <div className="result-bar">
            <span><b>{res.total}</b> matching items<InfoTip k="content.results" /></span>
            <span className="muted small">Click any item to inspect the full evidence record, source link and raw metadata.</span>
          </div>
          {res.items.length === 0 ? <Empty>No items match these filters.</Empty> :
            <div className="item-list">{res.items.map((it) => <ItemCard key={it.id} it={it} />)}</div>}
          {pages > 1 && (
            <div className="pager">
              <button className="btn ghost" disabled={page <= 1} onClick={() => set("page", String(page - 1))}>← Previous</button>
              <span>Page {page} of {pages}</span>
              <button className="btn ghost" disabled={page >= pages} onClick={() => set("page", String(page + 1))}>Next →</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
