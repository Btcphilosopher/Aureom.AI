/*
 * Small SVG chart kit.
 *  - Single-series colour: categorical slot 1 (#257de0). Text always uses ink/secondary tokens.
 *  - Bars <= 24px thick, 4px rounded data end, square baseline. Lines 2px, area fill at 10%.
 *  - Hairline solid gridlines; reference lines 1.5px dashed in secondary text colour, labelled.
 *  - Hover layer by default (crosshair on lines, per-mark on bars) with hit targets larger than marks.
 *  - Every chart has a table view toggle.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Segmented } from "../components/ui";
import { fmtNum } from "../lib/format";

export const SERIES = "#257de0";
const INK = "#191919";
const SECONDARY = "#666666";
const GRID = "#e7e7e7";
const AXIS = "#c2c2c2";
const SURFACE = "#ffffff";

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(600);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver((entries) => setW(Math.max(240, entries[0].contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** A rect with only the data end (right or top) rounded and a square baseline. */
function barPath(x: number, y: number, w: number, h: number, r: number, orient: "h" | "v"): string {
  if (w <= 0 || h <= 0) return "";
  if (orient === "h") {
    const rr = Math.min(r, w, h / 2);
    return `M${x},${y} H${x + w - rr} A${rr},${rr} 0 0 1 ${x + w},${y + rr} V${y + h - rr} A${rr},${rr} 0 0 1 ${x + w - rr},${y + h} H${x} Z`;
  }
  const rr = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + rr} A${rr},${rr} 0 0 1 ${x + rr},${y} H${x + w - rr} A${rr},${rr} 0 0 1 ${x + w},${y + rr} V${y + h} Z`;
}

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return step * p;
}

function Tooltip({ x, y, children, containerWidth }: { x: number; y: number; children: ReactNode; containerWidth: number }) {
  const flip = x > containerWidth - 180;
  return (
    <div
      role="tooltip"
      className="pointer-events-none absolute z-20 rounded border border-rule bg-white px-2.5 py-1.5 text-xs shadow-md"
      style={{ left: flip ? undefined : x + 12, right: flip ? containerWidth - x + 12 : undefined, top: Math.max(0, y - 10), color: INK }}
    >
      {children}
    </div>
  );
}

export interface Datum {
  label: string;
  value: number | null;
  /** Optional secondary line shown in the tooltip. */
  detail?: string;
}

/** Frame with title, optional subtitle and a Chart / Table toggle. */
export function ChartFrame({ title, subtitle, table, children, actions }: { title: string; subtitle?: string; table: ReactNode; children: ReactNode; actions?: ReactNode }) {
  const [mode, setMode] = useState<"chart" | "table">("chart");
  return (
    <section className="rounded-md border border-rule bg-white">
      <header className="flex flex-wrap items-start justify-between gap-2 px-4 pt-3">
        <div>
          <h2 className="text-sm font-semibold" style={{ color: INK }}>
            {title}
          </h2>
          {subtitle && <p className="text-xs" style={{ color: SECONDARY }}>{subtitle}</p>}
        </div>
        <div className="flex items-center gap-2">
          {actions}
          <Segmented
            label={`${title} view`}
            value={mode}
            onChange={setMode}
            options={[
              { id: "chart", label: "Chart" },
              { id: "table", label: "Table" },
            ]}
          />
        </div>
      </header>
      <div className="px-4 pt-2 pb-3">{mode === "chart" ? children : table}</div>
    </section>
  );
}

export function SimpleTable({ head, rows }: { head: string[]; rows: (string | number | null)[][] }) {
  return (
    <div className="max-h-72 overflow-auto rounded border border-rule">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-table-100">
          <tr>
            {head.map((h, i) => (
              <th key={h} className={`px-3 py-1.5 text-xs font-semibold text-graphite-700 ${i ? "text-right" : "text-left"}`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-table-100">
              {r.map((c, j) => (
                <td key={j} className={`px-3 py-1 ${j ? "num text-right" : ""}`}>
                  {c ?? "—"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ horizontal bars */

export function HBarChart({ data, format = fmtNum, unit }: { data: Datum[]; format?: (v: number) => string; unit?: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const labelW = Math.min(150, Math.max(70, ...data.map((d) => d.label.length * 6.6)));
  const valueW = 56;
  const bar = Math.min(24, 18);
  const gap = 8;
  const rowH = bar + gap;
  const plotW = Math.max(40, width - labelW - valueW);
  const max = Math.max(1, ...data.map((d) => d.value ?? 0));
  const height = data.length * rowH + 4;

  if (!data.length) return <p className="py-6 text-center text-sm text-graphite-500">No data.</p>;
  return (
    <div ref={ref} className="relative" onMouseLeave={() => setHover(null)}>
      <svg width={width} height={height} role="img" aria-label="Bar chart">
        <line x1={labelW} x2={labelW} y1={0} y2={height} stroke={AXIS} strokeWidth={1} />
        {data.map((d, i) => {
          const y = i * rowH + gap / 2;
          const w = ((d.value ?? 0) / max) * plotW;
          const isHover = hover?.i === i;
          return (
            <g key={d.label}>
              <text x={labelW - 8} y={y + bar / 2} dy="0.35em" textAnchor="end" fontSize={12} fill={INK}>
                {d.label}
              </text>
              <path className="chart-bar" d={barPath(labelW, y, w, bar, 4, "h")} fill={SERIES} opacity={hover && !isHover ? 0.55 : 1} />
              <text x={labelW + w + 6} y={y + bar / 2} dy="0.35em" fontSize={12} fill={SECONDARY} className="num">
                {d.value === null ? "—" : format(d.value)}
              </text>
              {/* hit target: the whole row */}
              <rect
                x={0}
                y={i * rowH}
                width={width}
                height={rowH}
                fill="transparent"
                onMouseMove={(e) => {
                  const box = (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect();
                  setHover({ i, x: e.clientX - box.left, y: e.clientY - box.top });
                }}
              />
            </g>
          );
        })}
      </svg>
      {hover && (
        <Tooltip x={hover.x} y={hover.y} containerWidth={width}>
          <div className="font-semibold">{data[hover.i].label}</div>
          <div>
            {data[hover.i].value === null ? "—" : format(data[hover.i].value as number)}
            {unit ? ` ${unit}` : ""}
          </div>
          {data[hover.i].detail && <div style={{ color: SECONDARY }}>{data[hover.i].detail}</div>}
        </Tooltip>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ vertical columns */

export function ColumnChart({ data, format = fmtNum, height = 220, unit }: { data: Datum[]; format?: (v: number) => string; height?: number; unit?: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const m = { top: 10, right: 8, bottom: 26, left: 40 };
  const plotW = width - m.left - m.right;
  const plotH = height - m.top - m.bottom;
  const max = niceMax(Math.max(1, ...data.map((d) => d.value ?? 0)));
  const band = plotW / Math.max(1, data.length);
  const bw = Math.min(24, band * 0.6);
  const ticks = [0, max / 2, max];
  const labelEvery = Math.ceil(data.length / Math.max(1, Math.floor(plotW / 54)));

  if (!data.length) return <p className="py-6 text-center text-sm text-graphite-500">No data.</p>;
  return (
    <div ref={ref} className="relative" onMouseLeave={() => setHover(null)}>
      <svg width={width} height={height} role="img" aria-label="Column chart">
        {ticks.map((t) => {
          const y = m.top + plotH - (t / max) * plotH;
          return (
            <g key={t}>
              <line x1={m.left} x2={width - m.right} y1={y} y2={y} stroke={t === 0 ? AXIS : GRID} strokeWidth={1} />
              <text x={m.left - 6} y={y} dy="0.35em" textAnchor="end" fontSize={11} fill={SECONDARY}>
                {format(t)}
              </text>
            </g>
          );
        })}
        {data.map((d, i) => {
          const cx = m.left + band * i + band / 2;
          const h = ((d.value ?? 0) / max) * plotH;
          return (
            <g key={d.label + i}>
              <path className="chart-bar" d={barPath(cx - bw / 2, m.top + plotH - h, bw, h, 4, "v")} fill={SERIES} opacity={hover && hover.i !== i ? 0.55 : 1} />
              {i % labelEvery === 0 && (
                <text x={cx} y={height - 8} textAnchor="middle" fontSize={11} fill={SECONDARY}>
                  {d.label}
                </text>
              )}
              <rect
                x={cx - band / 2}
                y={m.top}
                width={band}
                height={plotH}
                fill="transparent"
                onMouseMove={(e) => {
                  const box = (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect();
                  setHover({ i, x: e.clientX - box.left, y: e.clientY - box.top });
                }}
              />
            </g>
          );
        })}
      </svg>
      {hover && (
        <Tooltip x={hover.x} y={hover.y} containerWidth={width}>
          <div className="font-semibold">{data[hover.i].label}</div>
          <div>
            {data[hover.i].value === null ? "—" : format(data[hover.i].value as number)}
            {unit ? ` ${unit}` : ""}
          </div>
          {data[hover.i].detail && <div style={{ color: SECONDARY }}>{data[hover.i].detail}</div>}
        </Tooltip>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ line with crosshair */

export function LineChart({
  data,
  format = fmtNum,
  height = 220,
  yMin,
  yMax,
  reference,
}: {
  data: Datum[];
  format?: (v: number) => string;
  height?: number;
  yMin?: number;
  yMax?: number;
  reference?: { value: number; label: string };
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const m = { top: 12, right: 16, bottom: 26, left: 44 };
  const plotW = width - m.left - m.right;
  const plotH = height - m.top - m.bottom;
  const vals = data.map((d) => d.value).filter((v): v is number => v !== null);
  const lo = yMin ?? Math.floor(Math.min(...vals, reference?.value ?? Infinity) - 1);
  const hi = yMax ?? Math.ceil(Math.max(...vals, reference?.value ?? -Infinity) + 1);
  const x = (i: number) => m.left + (data.length <= 1 ? plotW / 2 : (i / (data.length - 1)) * plotW);
  const y = (v: number) => m.top + plotH - ((v - lo) / (hi - lo || 1)) * plotH;
  const ticks = [lo, lo + (hi - lo) / 2, hi];
  const pts = data.map((d, i) => (d.value === null ? null : [x(i), y(d.value)] as const));
  let line = "";
  pts.forEach((p, i) => {
    if (!p) return;
    line += `${line && pts[i - 1] ? "L" : "M"}${p[0]},${p[1]}`;
  });
  const first = pts.findIndex(Boolean);
  const lastIdx = pts.length - 1 - [...pts].reverse().findIndex(Boolean);
  const area = first >= 0 ? `${line} L${x(lastIdx)},${m.top + plotH} L${x(first)},${m.top + plotH} Z` : "";
  const labelEvery = Math.ceil(data.length / Math.max(1, Math.floor(plotW / 64)));

  if (!vals.length) return <p className="py-6 text-center text-sm text-graphite-500">No data.</p>;
  return (
    <div
      ref={ref}
      className="relative"
      onMouseLeave={() => setHover(null)}
      onMouseMove={(e) => {
        const box = e.currentTarget.getBoundingClientRect();
        const px = e.clientX - box.left - m.left;
        const i = Math.round((px / plotW) * (data.length - 1));
        setHover(i >= 0 && i < data.length ? i : null);
      }}
    >
      <svg width={width} height={height} role="img" aria-label="Line chart">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.left} x2={width - m.right} y1={y(t)} y2={y(t)} stroke={t === lo ? AXIS : GRID} strokeWidth={1} />
            <text x={m.left - 6} y={y(t)} dy="0.35em" textAnchor="end" fontSize={11} fill={SECONDARY}>
              {format(t)}
            </text>
          </g>
        ))}
        {data.map((d, i) =>
          i % labelEvery === 0 ? (
            <text key={i} x={x(i)} y={height - 8} textAnchor="middle" fontSize={11} fill={SECONDARY}>
              {d.label}
            </text>
          ) : null,
        )}
        {reference && reference.value >= lo && reference.value <= hi && (
          <g>
            <line x1={m.left} x2={width - m.right} y1={y(reference.value)} y2={y(reference.value)} stroke={SECONDARY} strokeWidth={1.5} strokeDasharray="5 4" />
            <text x={m.left + 6} y={y(reference.value) - 5} textAnchor="start" fontSize={11} fill={SECONDARY}>
              {reference.label} {format(reference.value)}
            </text>
          </g>
        )}
        <path d={area} fill={SERIES} opacity={0.1} />
        <path d={line} fill="none" stroke={SERIES} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {/* end label on the last point only */}
        {lastIdx >= 0 && pts[lastIdx] && hover === null && (
          <g>
            <circle cx={pts[lastIdx]![0]} cy={pts[lastIdx]![1]} r={4} fill={SERIES} stroke={SURFACE} strokeWidth={2} />
            <text x={pts[lastIdx]![0] - 6} y={pts[lastIdx]![1] - 10} textAnchor="end" fontSize={11} fill={INK} fontWeight={600}>
              {format(data[lastIdx].value as number)}
            </text>
          </g>
        )}
        {hover !== null && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={m.top} y2={m.top + plotH} stroke={AXIS} strokeWidth={1} />
            {pts[hover] && <circle cx={pts[hover]![0]} cy={pts[hover]![1]} r={5} fill={SERIES} stroke={SURFACE} strokeWidth={2} />}
          </g>
        )}
      </svg>
      {hover !== null && (
        <Tooltip x={x(hover)} y={pts[hover]?.[1] ?? m.top} containerWidth={width}>
          <div className="font-semibold">{data[hover].label}</div>
          <div>{data[hover].value === null ? "No data" : format(data[hover].value as number)}</div>
          {data[hover].detail && <div style={{ color: SECONDARY }}>{data[hover].detail}</div>}
        </Tooltip>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ stat tile */

export function StatTile({ label, value, sub, tone, to }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "warning" | "critical"; to?: string }) {
  const toneEl =
    tone === "critical" ? (
      <span className="ml-1 text-xs font-medium text-alert-700">▲ Needs attention</span>
    ) : tone === "warning" ? (
      <span className="ml-1 text-xs font-medium text-amber-700">▲ Review</span>
    ) : null;
  const body = (
    <div className="h-full rounded-md border border-rule bg-white px-4 py-3 transition-colors hover:border-steel-100">
      <div className="text-xs font-medium text-graphite-500">{label}</div>
      <div className="mt-1 text-[28px] leading-tight font-semibold text-graphite-900">{value}</div>
      <div className="mt-0.5 text-xs text-graphite-500">
        {sub}
        {toneEl}
      </div>
    </div>
  );
  return to ? (
    <Link to={to} className="block h-full">
      {body}
    </Link>
  ) : (
    body
  );
}
