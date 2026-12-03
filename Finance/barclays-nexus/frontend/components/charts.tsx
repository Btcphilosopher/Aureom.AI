"use client";

import Link from "next/link";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { compactMoney, label, money } from "@/lib/format";

// Categorical pair validated (dataviz validate_palette.js, dark, surface #0d1b2e): all checks pass.
export const SERIES = { first: "#338ced", second: "#e76624" };
const AXIS = "#6f88a6";
const GRID = "#1c2d45";

const tooltipStyle = {
  contentStyle: { background: "#0a1628", border: "1px solid #2a3f5e", borderRadius: 4, fontSize: 12, color: "#d6e2f0" },
  labelStyle: { color: "#ffffff", fontWeight: 600, marginBottom: 2 },
  itemStyle: { padding: 0 },
  cursor: { fill: "rgba(139,163,192,0.08)" },
};

/** Horizontal magnitude bars as HTML: direct labels, one hue, each row links to the filtered grid. */
export function StageBars({ rows }: { rows: { stage: string; count: number; notional_gbp: string }[] }) {
  const max = Math.max(1, ...rows.map((r) => Number(r.notional_gbp)));
  return (
    <div className="space-y-1">
      <div className="grid grid-cols-[120px_36px_1fr_78px] gap-3 px-1.5 pb-1 text-[10.5px] uppercase tracking-wider text-steel-2">
        <span>Stage</span>
        <span className="text-right">Deals</span>
        <span>Notional (GBP eq.)</span>
        <span className="text-right">GBP eq.</span>
      </div>
      {rows.map((r) => {
        const pct = (Number(r.notional_gbp) / max) * 100;
        return (
          <Link
            key={r.stage}
            href={`/transactions?stage=${r.stage}`}
            title={`${label(r.stage)}: ${r.count} deal(s), GBP eq. ${money(r.notional_gbp)}`}
            className="grid grid-cols-[120px_36px_1fr_78px] items-center gap-3 rounded px-1.5 py-[5px] hover:bg-panel-2"
          >
            <span className="truncate text-fog">{label(r.stage)}</span>
            <span className="nx-num text-right text-white">{r.count}</span>
            <span className="h-3.5 rounded-sm bg-panel-3">
              {pct > 0 && <span className="block h-full rounded-r-[4px]" style={{ width: `${Math.max(pct, 0.8)}%`, background: SERIES.first }} />}
            </span>
            <span className="nx-num text-right text-fog">{compactMoney(r.notional_gbp)}</span>
          </Link>
        );
      })}
    </div>
  );
}

function monthLabel(m: string): string {
  const [y, mo] = m.split("-").map(Number);
  return new Date(Date.UTC(y, mo - 1, 15)).toLocaleDateString("en-GB", { month: "short", year: "2-digit", timeZone: "UTC" });
}

export function MonthlyChart({ rows }: { rows: { month: string; originated: number; executed: number; executed_gbp: string }[] }) {
  const data = rows.map((r) => ({ ...r, label: monthLabel(r.month) }));
  return (
    <div className="h-[220px]">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 6, right: 6, bottom: 0, left: -18 }} barGap={2} barCategoryGap="22%">
          <CartesianGrid vertical={false} stroke={GRID} />
          <XAxis dataKey="label" tick={{ fill: AXIS, fontSize: 11 }} tickLine={false} axisLine={{ stroke: GRID }} />
          <YAxis allowDecimals={false} tick={{ fill: AXIS, fontSize: 11 }} tickLine={false} axisLine={false} />
          <Tooltip
            {...tooltipStyle}
            formatter={(value, name, item) => {
              const v = String(value);
              if (name === "Executed") return [`${v} · GBP eq. ${compactMoney((item.payload as { executed_gbp: string }).executed_gbp)}`, name];
              return [v, name];
            }}
          />
          <Legend itemSorter={null} iconType="square" iconSize={9} wrapperStyle={{ fontSize: 11.5, color: "#b9c9dc", paddingTop: 4 }} />
          <Bar dataKey="originated" name="Originated" fill={SERIES.first} radius={[4, 4, 0, 0]} maxBarSize={18} isAnimationActive={false} />
          <Bar dataKey="executed" name="Executed" fill={SERIES.second} radius={[4, 4, 0, 0]} maxBarSize={18} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
