import { ReactNode } from "react";

/** Visual building blocks for the Technical Walkthrough: flows, funnels, decision gates, threshold chips. */

export type Step = { icon: string; t: ReactNode; s?: ReactNode; n?: ReactNode; tone?: "brand" | "good" | "warn" | "muted" | "tg" | "yt" };

/** Steps left to right with arrows (wraps on narrow screens). `n` is a live figure shown at the bottom of a step. */
export function Flow({ steps, vertical }: { steps: Step[]; vertical?: boolean }) {
  return (
    <div className={`flow ${vertical ? "flow-v" : ""}`}>
      {steps.map((x, k) => (
        <div key={k} className="flow-cell">
          <div className={`flow-step tone-${x.tone ?? "brand"}`}>
            <div className="flow-icon" aria-hidden>{x.icon}</div>
            <div className="flow-t">{x.t}</div>
            {x.s && <div className="flow-s">{x.s}</div>}
            {x.n != null && x.n !== false && <div className="flow-n">{x.n}</div>}
          </div>
          {k < steps.length - 1 && <div className="flow-arrow" aria-hidden>{vertical ? "↓" : "→"}</div>}
        </div>))}
    </div>
  );
}

/** Horizontal magnitude bars (one series, one colour); excluded rows are grey. Hover shows the exact value. */
export function Funnel({ rows, unit = "" }: { rows: { label: ReactNode; n: number; note?: ReactNode; out?: boolean }[]; unit?: string }) {
  const max = Math.max(1, ...rows.map((r) => r.n));
  return (
    <div className="funnel">
      {rows.map((r, k) => (
        <div key={k} className="funnel-row" title={`${typeof r.label === "string" ? r.label : ""}: ${r.n.toLocaleString()}${unit}`}>
          <div className="funnel-l">{r.label}</div>
          <div className="funnel-track"><div className={`funnel-bar ${r.out ? "out" : ""}`} style={{ width: `${Math.max(1.5, (r.n / max) * 100)}%` }} /></div>
          <div className="funnel-n">{r.n.toLocaleString()}{unit}</div>
          {r.note && <div className="funnel-note">{r.note}</div>}
        </div>))}
    </div>
  );
}

/** Key numbers used by the code: big value + what it means. */
export function Chips({ items }: { items: [ReactNode, ReactNode][] }) {
  return <div className="kchips">{items.map(([v, d], k) => <div key={k} className="kchip"><b>{v}</b><span>{d}</span></div>)}</div>;
}

/** A yes/no decision: question, then where each answer goes. */
export function Gate({ q, yes, no }: { q: ReactNode; yes: ReactNode; no: ReactNode }) {
  return (
    <div className="gate">
      <div className="gate-q"><span aria-hidden>◆</span> {q}</div>
      <div className="gate-a yes"><b>yes</b> → {yes}</div>
      <div className="gate-a no"><b>no</b> → {no}</div>
    </div>
  );
}

/** Rule rows: "if this" → outcome. */
export function Rules({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return <div className="rules">{rows.map(([c, o], k) => <div key={k} className="rule"><div className="rule-c">{c}</div><div className="rule-arrow" aria-hidden>→</div><div className="rule-o">{o}</div></div>)}</div>;
}

/** Icon cards in a grid (sources, guards, limits ...). */
export function Tiles({ items, cols }: { items: { icon: string; t: ReactNode; d?: ReactNode; n?: ReactNode; tone?: string }[]; cols?: number }) {
  return (
    <div className="tiles" style={cols ? { gridTemplateColumns: `repeat(auto-fill, minmax(${Math.floor(900 / cols)}px, 1fr))` } : undefined}>
      {items.map((x, k) => (
        <div key={k} className={`tile tone-${x.tone ?? "brand"}`}>
          <div className="tile-h"><span className="tile-icon" aria-hidden>{x.icon}</span><b>{x.t}</b></div>
          {x.d && <div className="tile-d">{x.d}</div>}
          {x.n != null && <div className="tile-n">{x.n}</div>}
        </div>))}
    </div>
  );
}

/** The exact rules and thresholds, folded away so the page stays visual. */
export function Details({ children, label = "Technical details" }: { children: ReactNode; label?: string }) {
  return <details className="tech-details"><summary>{label}</summary><div className="tech-body">{children}</div></details>;
}

/** One short sentence under a section heading. */
export function Lead({ children }: { children: ReactNode }) {
  return <p className="walk-lead">{children}</p>;
}

export const fmtN = (n: unknown) => (typeof n === "number" ? n.toLocaleString() : n == null ? null : String(n));
