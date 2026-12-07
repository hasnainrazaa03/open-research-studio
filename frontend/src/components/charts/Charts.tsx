/* SVG charts for analysis outputs.
   Mark specs: bars ≤24px with a 4px rounded data-end, 2px lines, ≥8px markers with a 2px surface ring,
   hairline solid gridlines, a legend for ≥2 series, text in text inks, hover tooltips, and a table view. */
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ChartSpec } from "../../types";
import { DataTable } from "../DataTable";
import { fmtNum } from "../ui";

const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const OTHER = "#a3a7ae";
const SURFACE = "#ffffff";
const INK2 = "#666666";
const BLUE_POLE = [35, 112, 205];
const RED_POLE = [236, 70, 71];
const MID = [239, 239, 239];

type Tip = { x: number; y: number; content: ReactNode } | null;

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(640);
  useLayoutEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver((e) => setW(Math.max(280, Math.floor(e[0].contentRect.width))));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

function niceTicks(min: number, max: number, count = 5): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0];
  if (min === max) { min -= 1; max += 1; }
  const span = max - min;
  const step0 = span / count;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= count) ?? 10 * mag;
  const start = Math.floor(min / step + 1e-9) * step;
  const end = Math.ceil(max / step - 1e-9) * step;
  const out: number[] = [];
  for (let i = 0; start + i * step <= end + step * 1e-6; i++) out.push(Number((start + i * step).toPrecision(12)));
  return out;
}

function tickFmt(v: number) {
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 10000) return `${(v / 1000).toFixed(0)}K`;
  if (a >= 1000) return v.toLocaleString();
  if (a === 0) return "0";
  if (a < 0.01) return v.toExponential(0);
  return String(Number(v.toPrecision(3)));
}

const lin = (d0: number, d1: number, r0: number, r1: number) => (v: number) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);

/** Column path with 4px rounded data-end and square baseline end. */
function colPath(x: number, w: number, yTop: number, yBase: number) {
  const h = yBase - yTop;
  if (Math.abs(h) < 0.5) return "";
  const r = Math.min(4, Math.abs(h), w / 2);
  if (h > 0) return `M${x},${yBase}V${yTop + r}Q${x},${yTop} ${x + r},${yTop}H${x + w - r}Q${x + w},${yTop} ${x + w},${yTop + r}V${yBase}Z`;
  return `M${x},${yBase}V${yTop - r}Q${x},${yTop} ${x + r},${yTop}H${x + w - r}Q${x + w},${yTop} ${x + w},${yTop - r}V${yBase}Z`;
}
/** Horizontal bar with rounded data-end (right for positive, left for negative). */
function barPath(xBase: number, xEnd: number, y: number, h: number) {
  const w = xEnd - xBase;
  if (Math.abs(w) < 0.5) return "";
  const r = Math.min(4, Math.abs(w), h / 2);
  if (w > 0) return `M${xBase},${y}H${xEnd - r}Q${xEnd},${y} ${xEnd},${y + r}V${y + h - r}Q${xEnd},${y + h} ${xEnd - r},${y + h}H${xBase}Z`;
  return `M${xBase},${y}H${xEnd + r}Q${xEnd},${y} ${xEnd},${y + r}V${y + h - r}Q${xEnd},${y + h} ${xEnd + r},${y + h}H${xBase}Z`;
}

function TipBox({ tip }: { tip: Tip }) {
  if (!tip) return null;
  const left = Math.min(tip.x + 14, window.innerWidth - 240);
  return <div className="chart-tip" style={{ left, top: tip.y + 14 }}>{tip.content}</div>;
}

function TipRow({ value, label, color }: { value: ReactNode; label: ReactNode; color?: string }) {
  return (
    <div>
      {color && <span className="key" style={{ background: color }} />}
      <span className="v">{value}</span> <span className="l">{label}</span>
    </div>
  );
}

function XAxisTitle({ x, y, text }: { x: number; y: number; text?: string }) {
  return text ? <text className="axis-title" x={x} y={y} textAnchor="middle">{text}</text> : null;
}

// ----------------------------------------------------------------------------------------------

function ColumnChart({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const data = (spec.data ?? []) as { group: string; value: number; ci_low?: number; ci_high?: number; n?: number }[];
  const [hover, setHover] = useState<number | null>(null);
  const horizontal = data.length > 7 || data.some((d) => String(d.group).length > 12);
  if (horizontal) {
    return <HBar spec={{ ...spec, data: data.map((d) => ({ label: d.group, value: d.value, lo: d.ci_low, hi: d.ci_high, n: d.n })) }} w={w} setTip={setTip} />;
  }
  const H = 290, m = { t: 30, r: 12, b: 46, l: 52 };
  const vals = data.flatMap((d) => [d.value, d.ci_low ?? d.value, d.ci_high ?? d.value, 0]);
  const ticks = niceTicks(Math.min(...vals), Math.max(...vals));
  const y = lin(ticks[0], ticks[ticks.length - 1], H - m.b, m.t);
  const band = (w - m.l - m.r) / Math.max(1, data.length);
  const bw = Math.min(24, band * 0.6);
  return (
    <svg className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">{ticks.map((t) => <line key={t} x1={m.l} x2={w - m.r} y1={y(t)} y2={y(t)} />)}</g>
      {ticks.map((t) => <text key={t} x={m.l - 8} y={y(t) + 4} textAnchor="end" className="num">{tickFmt(t)}</text>)}
      {data.map((d, i) => {
        const cx = m.l + band * i + band / 2;
        const hasCi = d.ci_low !== undefined && d.ci_high !== undefined && d.ci_low !== null;
        return (
          <g key={i} className={`mark${hover !== null && hover !== i ? " dim" : ""}`}>
            <path d={colPath(cx - bw / 2, bw, y(d.value), y(0))} fill={SERIES[0]} />
            {hasCi && <g stroke="#1b1d22" strokeWidth={1.4}>
              <line x1={cx} x2={cx} y1={y(d.ci_low!)} y2={y(d.ci_high!)} />
              <line x1={cx - 5} x2={cx + 5} y1={y(d.ci_low!)} y2={y(d.ci_low!)} />
              <line x1={cx - 5} x2={cx + 5} y1={y(d.ci_high!)} y2={y(d.ci_high!)} />
            </g>}
            <text x={cx} y={(hasCi ? Math.min(y(d.ci_high!), y(d.value)) : y(d.value)) - 6} textAnchor="middle" className="num" style={{ fill: "#1b1d22", fontWeight: 600 }}>{fmtNum(d.value, 2)}</text>
            <text x={cx} y={H - m.b + 16} textAnchor="middle">{String(d.group)}</text>
            <rect className="hit" x={m.l + band * i} y={m.t} width={band} height={H - m.t - m.b}
              onPointerMove={(e) => { setHover(i); setTip({ x: e.clientX, y: e.clientY, content: <>
                <TipRow value={fmtNum(d.value, 4)} label={spec.y_label ?? "value"} color={SERIES[0]} />
                {hasCi && <div className="l">{spec.error_bars ?? "CI"}: {fmtNum(d.ci_low, 3)} to {fmtNum(d.ci_high, 3)}</div>}
                {d.n !== undefined && <div className="l">n = {fmtNum(d.n)}</div>}
                <div className="l">{spec.x_label}: {String(d.group)}</div></> }); }}
              onPointerLeave={() => { setHover(null); setTip(null); }} />
          </g>
        );
      })}
      <line className="baseline" x1={m.l} x2={w - m.r} y1={y(0)} y2={y(0)} />
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 8} text={spec.x_label} />
    </svg>
  );
}

function HBar({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const data = (spec.data ?? []) as { label: string; value: number; err?: number; lo?: number; hi?: number; n?: number }[];
  const rowH = 30;
  const longest = Math.max(...data.map((d) => String(d.label).length), 4);
  const m = { t: 8, r: 56, b: 36, l: Math.min(220, 14 + longest * 6.4) };
  const H = m.t + m.b + rowH * data.length;
  const vals = data.flatMap((d) => [d.value, d.lo ?? d.value - (d.err ?? 0), d.hi ?? d.value + (d.err ?? 0), 0]);
  const ticks = niceTicks(Math.min(...vals), Math.max(...vals));
  const x = lin(ticks[0], ticks[ticks.length - 1], m.l, w - m.r);
  const bh = Math.min(18, rowH - 8);
  return (
    <svg className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">{ticks.map((t) => <line key={t} y1={m.t} y2={H - m.b} x1={x(t)} x2={x(t)} />)}</g>
      {ticks.map((t) => <text key={t} y={H - m.b + 15} x={x(t)} textAnchor="middle" className="num">{tickFmt(t)}</text>)}
      {data.map((d, i) => {
        const yy = m.t + i * rowH + (rowH - bh) / 2;
        const lo = d.lo ?? (d.err !== undefined ? d.value - d.err : undefined);
        const hi = d.hi ?? (d.err !== undefined ? d.value + d.err : undefined);
        const label = String(d.label);
        return (
          <g key={i} className="mark">
            <text x={m.l - 8} y={yy + bh / 2 + 4} textAnchor="end">{label.length > 34 ? label.slice(0, 33) + "…" : label}</text>
            <path d={barPath(x(0), x(d.value), yy, bh)} fill={SERIES[0]} />
            {lo !== undefined && hi !== undefined && <line x1={x(lo)} x2={x(hi)} y1={yy + bh / 2} y2={yy + bh / 2} stroke="#1b1d22" strokeWidth={1.4} />}
            <text x={Math.max(x(d.value), hi !== undefined ? x(hi) : 0) + 6} y={yy + bh / 2 + 4} className="num" style={{ fill: "#1b1d22", fontWeight: 600 }}>{fmtNum(d.value, 3)}</text>
            <rect className="hit" x={0} y={m.t + i * rowH} width={w} height={rowH}
              onPointerMove={(e) => setTip({ x: e.clientX, y: e.clientY, content: <>
                <TipRow value={fmtNum(d.value, 4)} label={label} color={SERIES[0]} />
                {lo !== undefined && hi !== undefined && <div className="l">Range: {fmtNum(lo, 3)} to {fmtNum(hi, 3)}</div>}
                {d.n !== undefined && <div className="l">n = {fmtNum(d.n)}</div>}</> })}
              onPointerLeave={() => setTip(null)} />
          </g>
        );
      })}
      <line className="baseline" x1={x(0)} x2={x(0)} y1={m.t} y2={H - m.b} />
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 4} text={spec.x_label} />
    </svg>
  );
}

function Histogram({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const data = (spec.data ?? []) as { x0: number; x1: number; count: number }[];
  const H = 260, m = { t: 14, r: 12, b: 44, l: 52 };
  const [hover, setHover] = useState<number | null>(null);
  if (!data.length) return null;
  const xs = lin(data[0].x0, data[data.length - 1].x1, m.l, w - m.r);
  const ticksY = niceTicks(0, Math.max(...data.map((d) => d.count)));
  const y = lin(0, ticksY[ticksY.length - 1], H - m.b, m.t);
  const ticksX = niceTicks(data[0].x0, data[data.length - 1].x1, 6).filter((t) => t >= data[0].x0 && t <= data[data.length - 1].x1);
  return (
    <svg className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">{ticksY.map((t) => <line key={t} x1={m.l} x2={w - m.r} y1={y(t)} y2={y(t)} />)}</g>
      {ticksY.map((t) => <text key={t} x={m.l - 8} y={y(t) + 4} textAnchor="end" className="num">{tickFmt(t)}</text>)}
      {data.map((d, i) => {
        const x0 = xs(d.x0) + 1, x1 = xs(d.x1) - 1; // 2px surface gap between touching bars
        return (
          <g key={i} className={`mark${hover !== null && hover !== i ? " dim" : ""}`}>
            <path d={colPath(x0, Math.max(1, x1 - x0), y(d.count), y(0))} fill={SERIES[0]} />
            <rect className="hit" x={xs(d.x0)} y={m.t} width={Math.max(2, xs(d.x1) - xs(d.x0))} height={H - m.t - m.b}
              onPointerMove={(e) => { setHover(i); setTip({ x: e.clientX, y: e.clientY, content: <>
                <TipRow value={fmtNum(d.count)} label="rows" color={SERIES[0]} />
                <div className="l">{spec.x_plain ? `${Number(d.x0.toFixed(2))} to ${Number(d.x1.toFixed(2))}` : `${fmtNum(d.x0, 3)} to ${fmtNum(d.x1, 3)}`}</div></> }); }}
              onPointerLeave={() => { setHover(null); setTip(null); }} />
          </g>
        );
      })}
      {ticksX.map((t) => <text key={t} x={xs(t)} y={H - m.b + 15} textAnchor="middle" className="num">{spec.x_plain ? String(t) : tickFmt(t)}</text>)}
      <line className="baseline" x1={m.l} x2={w - m.r} y1={y(0)} y2={y(0)} />
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 6} text={spec.x_label} />
    </svg>
  );
}

function BoxChart({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const data = (spec.data ?? []) as { group: string; q1: number; median: number; q3: number; lo: number; hi: number; n: number }[];
  const rowH = 34;
  const longest = Math.max(...data.map((d) => String(d.group).length), 4);
  const m = { t: 8, r: 20, b: 38, l: Math.min(200, 16 + longest * 6.4) };
  const H = m.t + m.b + rowH * data.length;
  const ticks = niceTicks(Math.min(...data.map((d) => d.lo)), Math.max(...data.map((d) => d.hi)));
  const x = lin(ticks[0], ticks[ticks.length - 1], m.l, w - m.r);
  return (
    <svg className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">{ticks.map((t) => <line key={t} y1={m.t} y2={H - m.b} x1={x(t)} x2={x(t)} />)}</g>
      {ticks.map((t) => <text key={t} y={H - m.b + 15} x={x(t)} textAnchor="middle" className="num">{tickFmt(t)}</text>)}
      {data.map((d, i) => {
        const cy = m.t + i * rowH + rowH / 2;
        const bh = 16;
        return (
          <g key={i} className="mark">
            <text x={m.l - 8} y={cy + 4} textAnchor="end">{String(d.group)}</text>
            <line x1={x(d.lo)} x2={x(d.q1)} y1={cy} y2={cy} stroke={INK2} strokeWidth={1.2} />
            <line x1={x(d.q3)} x2={x(d.hi)} y1={cy} y2={cy} stroke={INK2} strokeWidth={1.2} />
            <line x1={x(d.lo)} x2={x(d.lo)} y1={cy - 5} y2={cy + 5} stroke={INK2} strokeWidth={1.2} />
            <line x1={x(d.hi)} x2={x(d.hi)} y1={cy - 5} y2={cy + 5} stroke={INK2} strokeWidth={1.2} />
            <rect x={x(d.q1)} y={cy - bh / 2} width={Math.max(1, x(d.q3) - x(d.q1))} height={bh} rx={4} fill="#cce3fd" stroke={SERIES[0]} strokeWidth={1.2} />
            <line x1={x(d.median)} x2={x(d.median)} y1={cy - bh / 2} y2={cy + bh / 2} stroke="#0f4a96" strokeWidth={2.2} />
            <rect className="hit" x={0} y={cy - rowH / 2} width={w} height={rowH}
              onPointerMove={(e) => setTip({ x: e.clientX, y: e.clientY, content: <>
                <TipRow value={fmtNum(d.median, 3)} label="median" color={SERIES[0]} />
                <div className="l">Middle 50%: {fmtNum(d.q1, 3)} to {fmtNum(d.q3, 3)}</div>
                <div className="l">Whiskers: {fmtNum(d.lo, 3)} to {fmtNum(d.hi, 3)}</div>
                <div className="l">{String(d.group)} · n = {fmtNum(d.n)}</div></> })}
              onPointerLeave={() => setTip(null)} />
          </g>
        );
      })}
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 4} text={spec.y_label} />
    </svg>
  );
}

function Scatter({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const raw = (spec.data ?? []) as { x: number; y: number; group?: string }[];
  const H = 320, m = { t: 14, r: 16, b: 46, l: 56 };
  // Scatter validates 3 categorical slots all-pairs; further groups fold into "Other".
  const groups = Array.from(new Set(raw.map((d) => d.group ?? ""))).filter(Boolean);
  const colorOf = (g?: string) => {
    if (!g) return SERIES[0];
    const i = groups.indexOf(g);
    return i >= 0 && i < SERIES.length ? SERIES[i] : OTHER;  // up to 8 groups (e.g. clusters) get their own colour
  };
  const xT = niceTicks(Math.min(...raw.map((d) => d.x)), Math.max(...raw.map((d) => d.x)));
  const yT = niceTicks(Math.min(...raw.map((d) => d.y)), Math.max(...raw.map((d) => d.y)));
  const x = lin(xT[0], xT[xT.length - 1], m.l, w - m.r);
  const y = lin(yT[0], yT[yT.length - 1], H - m.b, m.t);
  const dense = raw.length > 300;
  const svgRef = useRef<SVGSVGElement>(null);
  const [hi, setHi] = useState<number | null>(null);
  const onMove = (e: React.PointerEvent) => {
    const r = svgRef.current!.getBoundingClientRect();
    const px = e.clientX - r.left, py = e.clientY - r.top;
    let best = -1, bd = 24 * 24;
    raw.forEach((d, i) => { const dx = x(d.x) - px, dy = y(d.y) - py; const dd = dx * dx + dy * dy; if (dd < bd) { bd = dd; best = i; } });
    setHi(best >= 0 ? best : null);
    if (best >= 0) {
      const d = raw[best];
      setTip({ x: e.clientX, y: e.clientY, content: <>
        <TipRow value={`${fmtNum(d.y, 3)}`} label={spec.y_label ?? "y"} color={colorOf(d.group)} />
        <div className="l">{spec.x_label ?? "x"}: {fmtNum(d.x, 3)}</div>{d.group && <div className="l">{d.group}</div>}</> });
    } else setTip(null);
  };
  const line = spec.line;
  return (
    <svg ref={svgRef} className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">
        {yT.map((t) => <line key={"y" + t} x1={m.l} x2={w - m.r} y1={y(t)} y2={y(t)} />)}
        {xT.map((t) => <line key={"x" + t} y1={m.t} y2={H - m.b} x1={x(t)} x2={x(t)} />)}
      </g>
      {yT.map((t) => <text key={t} x={m.l - 8} y={y(t) + 4} textAnchor="end" className="num">{tickFmt(t)}</text>)}
      {xT.map((t) => <text key={t} x={x(t)} y={H - m.b + 15} textAnchor="middle" className="num">{tickFmt(t)}</text>)}
      <g>
        {raw.map((d, i) => (
          <circle key={i} cx={x(d.x)} cy={y(d.y)} r={dense ? 2.6 : 4} fill={colorOf(d.group)} fillOpacity={dense ? 0.45 : 0.85}
            stroke={dense ? "none" : SURFACE} strokeWidth={dense ? 0 : 2} />
        ))}
      </g>
      {line && (() => {
        const x0 = xT[0], x1 = xT[xT.length - 1];
        const y0 = line.slope * x0 + line.intercept, y1v = line.slope * x1 + line.intercept;
        return <line x1={x(x0)} x2={x(x1)} y1={y(Math.max(yT[0], Math.min(yT[yT.length - 1], y0)))} y2={y(Math.max(yT[0], Math.min(yT[yT.length - 1], y1v)))}
          stroke="#1b1d22" strokeWidth={1.5} opacity={0.75} />;
      })()}
      {hi !== null && raw[hi] && <circle cx={x(raw[hi].x)} cy={y(raw[hi].y)} r={5} fill={colorOf(raw[hi].group)} stroke={SURFACE} strokeWidth={2} />}
      <rect x={m.l} y={m.t} width={w - m.l - m.r} height={H - m.t - m.b} fill="transparent" onPointerMove={onMove} onPointerLeave={() => { setHi(null); setTip(null); }} />
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 8} text={spec.x_label} />
      {spec.y_label && <text className="axis-title" transform={`translate(14,${(m.t + H - m.b) / 2}) rotate(-90)`} textAnchor="middle">{spec.y_label}</text>}
    </svg>
  );
}

function divergingColor(v: number, maxAbs: number) {
  const t = Math.max(-1, Math.min(1, v / (maxAbs || 1)));
  const pole = t < 0 ? BLUE_POLE : RED_POLE;
  const a = Math.abs(t);
  const c = MID.map((m, i) => Math.round(m + (pole[i] - m) * a));
  return { fill: `rgb(${c.join(",")})`, ink: a > 0.55 ? "#ffffff" : "#1b1d22" };
}

function Heatmap({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const cols = spec.labels ?? [];
  const rows = spec.row_labels ?? cols;
  const mat = spec.matrix ?? [];
  const isCorr = (spec.value_label ?? "") === "r";
  const maxAbs = isCorr ? 1 : Math.max(...mat.flat().map((v) => Math.abs(v ?? 0)), 0.01);
  const longest = Math.max(...rows.map((r) => r.length), 4);
  const m = { t: 8, r: 8, b: Math.min(130, 20 + Math.max(...cols.map((c) => c.length)) * 5.2), l: Math.min(190, 16 + longest * 6.3) };
  const cell = Math.max(22, Math.min(64, (w - m.l - m.r) / Math.max(1, cols.length)));
  const H = m.t + m.b + cell * rows.length;
  const showVals = cell >= 34;
  return (
    <svg className="chart-svg" width={Math.min(w, m.l + m.r + cell * cols.length)} height={H} role="img" aria-label={spec.title}>
      {mat.map((row, i) => row.map((v, j) => {
        const c = divergingColor(v ?? 0, maxAbs);
        return (
          <g key={`${i}-${j}`}>
            <rect x={m.l + j * cell + 1} y={m.t + i * cell + 1} width={cell - 2} height={cell - 2} rx={3} fill={c.fill}
              onPointerMove={(e) => setTip({ x: e.clientX, y: e.clientY, content: <><TipRow value={fmtNum(v, 3)} label={spec.value_label ?? ""} /><div className="l">{rows[i]} × {cols[j]}</div></> })}
              onPointerLeave={() => setTip(null)} />
            {showVals && <text x={m.l + j * cell + cell / 2} y={m.t + i * cell + cell / 2 + 4} textAnchor="middle" className="num" style={{ fill: c.ink, pointerEvents: "none", fontSize: 10.5 }}>{(v ?? 0).toFixed(2)}</text>}
          </g>
        );
      }))}
      {rows.map((r, i) => <text key={r + i} x={m.l - 8} y={m.t + i * cell + cell / 2 + 4} textAnchor="end">{r}</text>)}
      {cols.map((c, j) => <text key={c + j} transform={`translate(${m.l + j * cell + cell / 2},${m.t + rows.length * cell + 10}) rotate(-40)`} textAnchor="end">{c}</text>)}
    </svg>
  );
}

function LineChart({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const series = (spec.series ?? []).slice(0, 8);
  const H = 290, m = { t: 14, r: 18, b: 44, l: 56 };
  const xsAll = Array.from(new Set(series.flatMap((s) => s.points.map((p) => String(p.x)))));
  const numericX = series.every((s) => s.points.every((p) => typeof p.x === "number"));
  const xKeys = numericX ? xsAll.map(Number).sort((a, b) => a - b).map(String) : xsAll;
  const x = (k: string) => m.l + (xKeys.indexOf(k) / Math.max(1, xKeys.length - 1)) * (w - m.l - m.r);
  const ys = series.flatMap((s) => s.points.map((p) => p.y)).filter((v) => Number.isFinite(v));
  const yT = niceTicks(Math.min(...ys), Math.max(...ys));
  const y = lin(yT[0], yT[yT.length - 1], H - m.b, m.t);
  const [cur, setCur] = useState<string | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const step = Math.ceil(xKeys.length / Math.max(2, Math.floor((w - m.l - m.r) / 56)));
  const onMove = (e: React.PointerEvent) => {
    const r = svgRef.current!.getBoundingClientRect();
    const px = e.clientX - r.left;
    let best = xKeys[0], bd = Infinity;
    xKeys.forEach((k) => { const d = Math.abs(x(k) - px); if (d < bd) { bd = d; best = k; } });
    setCur(best);
    setTip({ x: e.clientX, y: e.clientY, content: <>
      <div className="l" style={{ marginBottom: 4 }}>{spec.x_label}: {best}</div>
      {series.map((s, i) => { const p = s.points.find((pp) => String(pp.x) === best); return p ? <TipRow key={s.name} value={fmtNum(p.y, 3)} label={series.length > 1 ? s.name : spec.y_label} color={SERIES[i]} /> : null; })}</> });
  };
  return (
    <svg ref={svgRef} className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">{yT.map((t) => <line key={t} x1={m.l} x2={w - m.r} y1={y(t)} y2={y(t)} />)}</g>
      {yT.map((t) => <text key={t} x={m.l - 8} y={y(t) + 4} textAnchor="end" className="num">{tickFmt(t)}</text>)}
      {xKeys.map((k, i) => i % step === 0 ? <text key={k} x={x(k)} y={H - m.b + 16} textAnchor="middle" className="num">{k}</text> : null)}
      {cur && <line x1={x(cur)} x2={x(cur)} y1={m.t} y2={H - m.b} stroke={INK2} strokeWidth={1} opacity={0.5} />}
      {series.map((s, i) => {
        const pts = s.points.filter((p) => Number.isFinite(p.y)).sort((a, b) => xKeys.indexOf(String(a.x)) - xKeys.indexOf(String(b.x)));
        const d = pts.map((p, j) => `${j ? "L" : "M"}${x(String(p.x))},${y(p.y)}`).join("");
        const last = pts[pts.length - 1];
        return (
          <g key={s.name}>
            <path d={d} fill="none" stroke={SERIES[i]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {last && <circle cx={x(String(last.x))} cy={y(last.y)} r={4} fill={SERIES[i]} stroke={SURFACE} strokeWidth={2} />}
            {cur && pts.filter((p) => String(p.x) === cur).map((p) => <circle key="c" cx={x(cur)} cy={y(p.y)} r={4} fill={SERIES[i]} stroke={SURFACE} strokeWidth={2} />)}
          </g>
        );
      })}
      <rect x={m.l - 10} y={m.t} width={w - m.l - m.r + 20} height={H - m.t - m.b} fill="transparent" onPointerMove={onMove} onPointerLeave={() => { setCur(null); setTip(null); }} />
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 6} text={spec.x_label} />
    </svg>
  );
}

function CoefChart({ spec, w, setTip }: { spec: ChartSpec; w: number; setTip: (t: Tip) => void }) {
  const data = (spec.data ?? []).map((d: any) => ({ label: String(d.term ?? d.model), coef: d.coef as number, lo: d.ci_low as number, hi: d.ci_high as number }))
    .filter((d) => Number.isFinite(d.coef));
  const rowH = 30;
  const longest = Math.max(...data.map((d) => d.label.length), 4);
  const m = { t: 8, r: 24, b: 38, l: Math.min(240, 14 + longest * 6.4) };
  const H = m.t + m.b + rowH * Math.max(1, data.length);
  const vals = data.flatMap((d) => [d.lo, d.hi, d.coef, 0]).filter((v) => Number.isFinite(v));
  const ticks = niceTicks(Math.min(...vals), Math.max(...vals));
  const x = lin(ticks[0], ticks[ticks.length - 1], m.l, w - m.r);
  return (
    <svg className="chart-svg" width={w} height={H} role="img" aria-label={spec.title}>
      <g className="grid">{ticks.map((t) => <line key={t} y1={m.t} y2={H - m.b} x1={x(t)} x2={x(t)} />)}</g>
      {ticks.map((t) => <text key={t} y={H - m.b + 15} x={x(t)} textAnchor="middle" className="num">{tickFmt(t)}</text>)}
      <line x1={x(0)} x2={x(0)} y1={m.t} y2={H - m.b} stroke="#8a8d93" strokeWidth={1.2} />
      {data.map((d, i) => {
        const cy = m.t + i * rowH + rowH / 2;
        const crosses = d.lo <= 0 && d.hi >= 0;
        return (
          <g key={i}>
            <text x={m.l - 8} y={cy + 4} textAnchor="end">{d.label.length > 38 ? d.label.slice(0, 37) + "…" : d.label}</text>
            {Number.isFinite(d.lo) && <line x1={x(d.lo)} x2={x(d.hi)} y1={cy} y2={cy} stroke={crosses ? OTHER : SERIES[0]} strokeWidth={2} strokeLinecap="round" />}
            <circle cx={x(d.coef)} cy={cy} r={4.5} fill={crosses ? OTHER : SERIES[0]} stroke={SURFACE} strokeWidth={2} />
            <rect className="hit" x={0} y={cy - rowH / 2} width={w} height={rowH}
              onPointerMove={(e) => setTip({ x: e.clientX, y: e.clientY, content: <>
                <TipRow value={fmtNum(d.coef, 4)} label={d.label} color={crosses ? OTHER : SERIES[0]} />
                <div className="l">95% CI {fmtNum(d.lo, 4)} to {fmtNum(d.hi, 4)}</div>
                <div className="l">{crosses ? "Interval includes zero" : "Interval excludes zero"}</div></> })}
              onPointerLeave={() => setTip(null)} />
          </g>
        );
      })}
      <XAxisTitle x={(m.l + w - m.r) / 2} y={H - 4} text={spec.x_label} />
    </svg>
  );
}

function tableFor(spec: ChartSpec): { columns: string[]; rows: unknown[][] } {
  if (spec.type === "line") {
    return { columns: ["series", "x", "y", "n"], rows: (spec.series ?? []).flatMap((s) => s.points.map((p) => [s.name, p.x, p.y, p.n ?? null])) };
  }
  if (spec.type === "heatmap") {
    const cols = spec.labels ?? [];
    return { columns: ["", ...cols], rows: (spec.matrix ?? []).map((r, i) => [(spec.row_labels ?? cols)[i], ...r]) };
  }
  const data = (spec.data ?? []).slice(0, 2000);
  const keys = Array.from(new Set(data.flatMap((d: object) => Object.keys(d))));
  return { columns: keys, rows: data.map((d: any) => keys.map((k) => d[k] ?? null)) };
}

function Legend({ spec }: { spec: ChartSpec }) {
  if (spec.type === "line" && (spec.series?.length ?? 0) >= 2) {
    return <div className="chart-legend">{spec.series!.slice(0, 8).map((s, i) => <span key={s.name}><span className="ln" style={{ background: SERIES[i] }} />{s.name}</span>)}</div>;
  }
  if (spec.type === "scatter") {
    const groups = Array.from(new Set((spec.data ?? []).map((d: any) => d.group).filter(Boolean)));
    if (groups.length >= 2) {
      return <div className="chart-legend">
        {groups.slice(0, SERIES.length).map((g, i) => <span key={g}><span className="sw" style={{ background: SERIES[i], borderRadius: 5 }} />{g}</span>)}
        {groups.length > SERIES.length && <span><span className="sw" style={{ background: OTHER, borderRadius: 5 }} />Other ({groups.length - SERIES.length})</span>}
      </div>;
    }
  }
  if (spec.type === "heatmap") {
    return <div className="chart-legend"><span><span className="sw" style={{ background: "rgb(35,112,205)" }} />negative</span><span><span className="sw" style={{ background: "rgb(239,239,239)" }} />near zero</span><span><span className="sw" style={{ background: "rgb(236,70,71)" }} />positive</span></div>;
  }
  if (spec.type === "coef") {
    return <div className="chart-legend"><span><span className="sw" style={{ background: SERIES[0], borderRadius: 5 }} />95% CI excludes zero</span><span><span className="sw" style={{ background: OTHER, borderRadius: 5 }} />includes zero</span></div>;
  }
  return null;
}

export function Chart({ spec }: { spec: ChartSpec }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [tip, setTip] = useState<Tip>(null);
  const [asTable, setAsTable] = useState(false);
  useEffect(() => () => setTip(null), []);
  const body = useMemo(() => {
    const props = { spec, w, setTip };
    switch (spec.type) {
      case "bar": return <ColumnChart {...props} />;
      case "hbar": return <HBar {...props} />;
      case "histogram": return <Histogram {...props} />;
      case "box": return <BoxChart {...props} />;
      case "scatter": return <Scatter {...props} />;
      case "heatmap": return <Heatmap {...props} />;
      case "line": return <LineChart {...props} />;
      case "coef": return <CoefChart {...props} />;
      default: return <div className="small subtle">Unsupported chart type.</div>;
    }
  }, [spec, w]);
  const t = tableFor(spec);
  return (
    <figure className="chart-card" style={{ margin: 0 }}>
      <div className="row between top">
        <div>
          <div className="chart-title">{spec.title}</div>
          {(spec.note || spec.error_bars) && <div className="chart-sub">{[spec.error_bars && `Error bars: ${spec.error_bars}`, spec.note].filter(Boolean).join(" · ")}</div>}
        </div>
        <button className="linklike" onClick={() => setAsTable(!asTable)}>{asTable ? "Show chart" : "Show as table"}</button>
      </div>
      <Legend spec={spec} />
      <div ref={ref} style={{ width: "100%", overflowX: "auto" }}>
        {asTable ? <DataTable columns={t.columns} rows={t.rows} maxHeight={300} compact /> : body}
      </div>
      <TipBox tip={tip} />
    </figure>
  );
}

/** Small inline histogram (no axes) for the data-profile column list. */
export function Sparkbars({ counts, width = 110, height = 26 }: { counts: number[]; width?: number; height?: number }) {
  if (!counts?.length) return null;
  const max = Math.max(...counts, 1);
  const bw = width / counts.length;
  return (
    <svg width={width} height={height} aria-hidden="true" style={{ display: "block" }}>
      {counts.map((c, i) => {
        const h = Math.max(c > 0 ? 1.5 : 0, (c / max) * (height - 2));
        return <rect key={i} x={i * bw + 0.5} y={height - h} width={Math.max(1, bw - 1)} height={h} rx={1} fill={SERIES[0]} opacity={0.85} />;
      })}
    </svg>
  );
}
