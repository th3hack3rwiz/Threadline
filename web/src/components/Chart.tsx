import { useEffect, useRef } from "react";
import * as echarts from "echarts";

type Props = {
  option: echarts.EChartsOption;
  height?: number | string;
  onClick?: (p: any) => void; // eslint-disable-line @typescript-eslint/no-explicit-any
  ariaLabel?: string;
};

/** Minimal ECharts wrapper: SVG renderer, resize-aware, click passthrough. */
export default function Chart({ option, height = 260, onClick, ariaLabel }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  const clickRef = useRef(onClick);
  clickRef.current = onClick;

  useEffect(() => {
    if (!ref.current) return;
    const c = echarts.init(ref.current, undefined, { renderer: "svg" });
    inst.current = c;
    c.on("click", (p) => clickRef.current?.(p));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(ref.current);
    return () => { ro.disconnect(); c.dispose(); inst.current = null; };
  }, []);

  useEffect(() => {
    inst.current?.setOption({ animationDuration: 300, textStyle: { fontFamily: "inherit" }, ...option }, true);
  }, [option]);

  return <div ref={ref} style={{ width: "100%", height }} role="img" aria-label={ariaLabel} />;
}
