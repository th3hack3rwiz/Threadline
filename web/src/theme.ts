// Validated reference palette (dataviz skill, light mode). Categorical slots are assigned in FIXED order.
export const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
export const OTHER = "#9aa4b2";

// Customer brand: magenta #E40E53 and indigo #23188D. #23188D is too dark for chart marks (fails the lightness
// band), so Telegram uses a lighter step of the same indigo. Validated as a pair, light mode, all checks pass
// (worst CVD dE 22.0 protan; contrast >= 3:1).
export const BRAND = { indigo: "#23188d", magenta: "#e40e53", indigoChart: "#4b3fd6" };
export const PLATFORM_COLOR: Record<string, string> = { telegram: BRAND.indigoChart, youtube: BRAND.magenta };
// Coordination clusters: hues that do not reuse the platform colours (blue/orange) or the red/green status
// semantics. Validated all-pairs, light mode: worst CVD dE 11.8 (protan). Sub-3:1 contrast -> always labelled.
export const CLUSTER_COLORS = ["#6a4ce2", "#00b894", "#f2a600"];
export const PLATFORM_LABEL: Record<string, string> = { telegram: "Telegram", youtube: "YouTube" };

// Status palette (reserved; always shown with icon + label, never colour alone)
export const STATUS = { good: "#0aac23", warning: "#fbb315", serious: "#f18a59", critical: "#dc3c3d", neutral: "#8a94a6", info: "#5b8def" };

export const VERDICT: Record<string, { color: string; icon: string; tone: string }> = {
  Contradicted: { color: STATUS.critical, icon: "✕", tone: "critical" },
  "Potentially Misleading": { color: STATUS.serious, icon: "!", tone: "serious" },
  Unverified: { color: STATUS.neutral, icon: "?", tone: "neutral" },
  Supported: { color: STATUS.good, icon: "✓", tone: "good" },
  "Insufficient Information": { color: "#b8c0cc", icon: "…", tone: "muted" },
};
export const VERDICT_ORDER = ["Contradicted", "Potentially Misleading", "Supported", "Insufficient Information", "Unverified"];

export const LEVEL: Record<string, { color: string; tone: string }> = {
  High: { color: STATUS.critical, tone: "critical" },
  Medium: { color: STATUS.serious, tone: "serious" },
  Low: { color: STATUS.warning, tone: "warning" },
};

export const INK = { primary: "#191919", secondary: "#666666", grid: "#e7e7e7", axis: "#c2c2c2" };
// Spike markers use ink, not red: red is reserved for "Contradicted" and sits too close to the magenta series.
export const SPIKE = "#191919";

/** Narrative colour follows the narrative (by id order), never its rank in a filtered view. */
export function narrativeColor(nid: number, allIdsSorted: number[]): string {
  const i = allIdsSorted.indexOf(nid);
  return i >= 0 && i < SERIES.length ? SERIES[i] : OTHER;
}

export const baseAxis = {
  axisLine: { lineStyle: { color: INK.axis } },
  axisTick: { show: false },
  axisLabel: { color: INK.secondary, fontSize: 11 },
  splitLine: { lineStyle: { color: INK.grid } },
};

export const tooltipBase = {
  backgroundColor: "#ffffff",
  borderColor: "rgba(11,11,11,0.10)",
  textStyle: { color: INK.primary, fontSize: 12 },
  // confine: keep the tooltip inside the chart (it otherwise runs off-screen near the edges);
  // max-width + wrapping: long post text breaks into lines instead of one endless line
  confine: true,
  extraCssText: "box-shadow: 0 4px 16px rgba(16,24,40,.12); border-radius: 8px; max-width: 420px; white-space: normal; overflow-wrap: anywhere; line-height: 1.45;",
};
