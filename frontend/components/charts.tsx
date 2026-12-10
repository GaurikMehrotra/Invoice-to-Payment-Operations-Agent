"use client";

/**
 * Chart primitives (Recharts). Palette: the validated reference categorical slots in fixed order; one y-axis;
 * thin bars with 4px rounded data-ends; recessive grid; hover tooltips; a legend only for >= 2 series.
 * Money is never plotted — monetary aggregates are shown in tables as exact decimal strings.
 */
import { Select } from "@/components/ui/input";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export const SERIES = ["#257de0", "#f47230", "#00b894"];
const AXIS = { fontSize: 11, fill: "#666666" };

type Datum = Record<string, string | number>;

export function Bars({ data, x, series, height = 240, horizontal = false, title }: {
  data: Datum[]; x: string; series: { key: string; label: string }[]; height?: number; horizontal?: boolean; title: string;
}) {
  if (!data.length) return <p className="p-6 text-center text-sm text-muted-foreground">No data in this window.</p>;
  return (
    <figure aria-label={title} className="p-3">
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout={horizontal ? "vertical" : "horizontal"} barGap={2} margin={{ top: 8, right: 16, bottom: 4, left: horizontal ? 8 : 0 }}>
          <CartesianGrid stroke="#e9e9e9" vertical={horizontal} horizontal={!horizontal} />
          {horizontal ? <>
            <XAxis type="number" tick={AXIS} axisLine={false} tickLine={false} allowDecimals={false} />
            <YAxis type="category" dataKey={x} tick={AXIS} axisLine={false} tickLine={false} width={170} />
          </> : <>
            <XAxis dataKey={x} tick={AXIS} axisLine={{ stroke: "#cccccc" }} tickLine={false} />
            <YAxis tick={AXIS} axisLine={false} tickLine={false} width={40} />
          </>}
          <Tooltip cursor={{ fill: "rgba(0,0,0,0.04)" }} contentStyle={{ fontSize: 12, borderRadius: 6 }} />
          {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} />}
          {series.map((s, i) => (
            <Bar key={s.key} dataKey={s.key} name={s.label} fill={SERIES[i]} maxBarSize={horizontal ? 14 : 28}
              radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} stroke="#ffffff" strokeWidth={1} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </figure>
  );
}

export function WindowSelect({ days, setDays }: { days: number; setDays: (n: number) => void }) {
  return <Select className="w-40" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Time window"><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option><option value={365}>Last 12 months</option></Select>;
}

