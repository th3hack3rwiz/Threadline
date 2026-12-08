import { ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { gloss } from "../glossary";

let closeOpen: (() => void) | null = null;          // only one explanation open at a time

/** ⓘ button explaining a label (text from glossary.ts). Click / tap / Enter opens a small panel; it works inside
 * links, buttons and clickable table rows (the click never reaches them). On narrow screens the panel is a bottom
 * sheet. */
export function InfoTip({ k, extra }: { k: string; extra?: ReactNode }) {
  const g = gloss(k);
  const btn = useRef<HTMLSpanElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);
  const narrow = typeof window !== "undefined" && window.innerWidth < 640;

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const onDown = (e: MouseEvent | TouchEvent) => {
      const t = e.target as Node;
      if (!pop.current?.contains(t) && !btn.current?.contains(t)) close();
    };
    // Escape closes only this explanation, not a dialog behind it (dialogs listen on window)
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); btn.current?.focus(); } };
    const onScroll = (e: Event) => { if (!pop.current?.contains(e.target as Node)) close(); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("touchstart", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("touchstart", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);

  // place under the button, or above it when there is no room below
  useLayoutEffect(() => {
    if (!open || narrow || !btn.current) return;
    const r = btn.current.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    const width = Math.min(380, vw - 16);
    const left = Math.max(8, Math.min(r.left + r.width / 2 - width / 2, vw - width - 8));
    const h = pop.current?.offsetHeight ?? 0;
    let top = r.bottom + 6;
    if (top + h > vh - 8) top = Math.max(8, r.top - 6 - h);
    setPos((p) => (p && p.top === top && p.left === left && p.width === width ? p : { top, left, width }));
  });

  if (!g) {
    console.warn(`InfoTip: no glossary entry "${k}"`);
    return null;
  }
  const toggle = (e: React.SyntheticEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (open) { setOpen(false); return; }
    closeOpen?.();
    closeOpen = () => setOpen(false);
    setPos(null);
    setOpen(true);
  };
  const inv = window.location.pathname.match(/^\/inv\/(\d+)/);
  const more = `${inv ? `/inv/${inv[1]}` : ""}/walkthrough#lbl-${k.replace(/[^\w-]/g, "_")}`;
  const stop = (e: React.SyntheticEvent) => e.stopPropagation();

  return (
    <>
      <span ref={btn} role="button" tabIndex={0} className={`info-btn ${open ? "on" : ""}`} aria-label={`What is “${g.t}”?`}
        aria-expanded={open} onClick={toggle} onMouseDown={stop} onTouchStart={stop}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") toggle(e); }}>i</span>
      {open && createPortal(
        <div ref={pop} className={`info-pop ${narrow ? "sheet" : ""}`} role="dialog" aria-label={g.t}
          style={narrow ? undefined : { top: pos?.top ?? -9999, left: pos?.left ?? 0, width: pos?.width ?? 380 }}
          onClick={stop} onMouseDown={stop}>
          <div className="info-pop-h"><b>{g.t}</b>
            <button className="icon-btn" aria-label="Close" onClick={() => setOpen(false)}>✕</button></div>
          <p>{g.d}</p>
          {g.h && <p><span className="info-pop-k">How it is computed</span>{g.h}</p>}
          {g.s && <p className="muted">{g.s}</p>}
          {extra}
          <button className="link small" onClick={() => { setOpen(false); nav(more); }}>Full method in the Technical Walkthrough →</button>
        </div>, document.body)}
    </>
  );
}

/** A label followed by its ⓘ button. */
export function Lbl({ k, children }: { k: string; children: ReactNode }) {
  return <span className="lbl">{children}<InfoTip k={k} /></span>;
}
