import { useEffect, useRef, useState } from "react";
import { Investigation } from "../api";
import { InfoTip, Progress, TZ } from "./ui";

export type EtaStep = { key: string; label: string; state: "done" | "current" | "upcoming"; planned_s?: number;
  elapsed_s?: number; left_s?: number; actual_s?: number | null; unit?: { phase: string; done: number; total: number } };
export type Eta = { elapsed_s: number; remaining_s: number; finish_at: string; phase: string; basis: string; steps?: EtaStep[] };

const UNIT_NAME: Record<string, string> = { label: "narrative", extract: "narrative", checkability: "batch",
  news: "search", evidence: "claim" };

/** 75 -> "1:15", 3725 -> "1:02:05" */
export function fmtClock(s: number): string {
  const t = Math.max(0, Math.round(s)), h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), x = t % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`;
}
const fmtStep = (s: number | null | undefined) => (s == null ? "–" : s < 60 ? `${Math.max(1, Math.round(s))} s` : fmtClock(s));
const clockTime = (d: Date) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ });

/** Elapsed and remaining time ticking every second. The server re-estimates on every poll; the displayed time
 * left counts down by one second per second and glides towards each new estimate over a few seconds, so it
 * never jumps. */
export function useRunClock(inv: Investigation) {
  const eta = (inv as Investigation & { eta?: Eta | null }).eta ?? null;
  const base = useRef<{ eta: Eta | null; at: number }>({ eta, at: Date.now() });
  if (base.current.eta !== eta) base.current = { eta, at: Date.now() };
  const shown = useRef<{ left: number | null; at: number }>({ left: null, at: Date.now() });
  const [, tick] = useState(0);
  useEffect(() => {
    if (!eta) return;
    const t = setInterval(() => tick((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [!!eta]); // eslint-disable-line
  if (!eta) { shown.current.left = null; return null; }
  const now = Date.now();
  const d = (now - base.current.at) / 1000;
  const target = Math.max(0, eta.remaining_s - d);
  const s = shown.current;
  if (s.left === null) s.left = target;
  else {
    const dt = Math.min(5, (now - s.at) / 1000);
    s.left = Math.max(0, s.left - dt);
    s.left += (target - s.left) * Math.min(1, 0.2 * dt);
  }
  s.at = now;
  return { ...eta, elapsed: eta.elapsed_s + d, remaining: s.left, finish: new Date(now + s.left * 1000) };
}

export function RunClockInline({ inv }: { inv: Investigation }) {
  const c = useRunClock(inv);
  if (!c) return null;
  const k = c.steps ? c.steps.findIndex((s) => s.state === "current") : -1;
  return <span className="run-clock-inline" title={`Estimated from ${c.basis} and this run's pace`}>
    {k >= 0 && `step ${k + 1} of ${c.steps!.length} · `}{fmtClock(c.elapsed)} elapsed · {c.remaining >= 1 ? `${fmtClock(c.remaining)} left · done at ${clockTime(c.finish)}` : "finishing…"}</span>;
}

export function RunClock({ inv }: { inv: Investigation }) {
  const c = useRunClock(inv);
  if (!c) return null;
  const steps = c.steps ?? [];
  const k = steps.findIndex((s) => s.state === "current");
  return (
    <div className="run-clock card">
      <div className="rc-item"><div className="rc-label">Time elapsed<InfoTip k="run.elapsed" /></div><div className="rc-value">{fmtClock(c.elapsed)}</div></div>
      <div className="rc-item"><div className="rc-label">Time left<InfoTip k="run.left" /></div>
        <div className="rc-value">{c.remaining >= 1 ? fmtClock(c.remaining) : "finishing…"}</div></div>
      <div className="rc-item"><div className="rc-label">Done at<InfoTip k="run.done_at" /></div>
        <div className="rc-value">{clockTime(c.remaining >= 1 ? c.finish : new Date())}</div></div>
      <div className="rc-item rc-stage"><div className="rc-label">{k >= 0 ? `Step ${k + 1} of ${steps.length}: ${steps[k].label}` : "Now"}<InfoTip k="run.step" /></div>
        <div className="small muted" dir="auto">{inv.stage}</div><Progress value={inv.progress} /></div>
      {steps.length > 0 && <ol className="rc-steps">
        {steps.map((s) => (
          <li key={s.key} className={`rc-step ${s.state}`}>
            <span className="rc-dot" aria-hidden>{s.state === "done" ? "✓" : s.state === "current" ? "●" : "○"}</span>
            <span className="rc-step-l">{s.label}</span>
            <span className="rc-step-t">{s.state === "done" ? `took ${fmtStep(s.actual_s)}`
              : s.state === "current" ? <>{s.unit && s.unit.total > 0 && `${UNIT_NAME[s.unit.phase] ?? "unit"} ${s.unit.done} of ${s.unit.total} · `}{fmtStep(s.left_s)} left</>
              : `planned ${fmtStep(s.planned_s)}`}</span>
          </li>))}
      </ol>}
      <div className="rc-basis muted small">Each step's time per unit of work (per narrative, per claim) starts from {c.basis} and
        switches to this run's measured pace as work completes.</div>
    </div>
  );
}
