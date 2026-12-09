import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/** A headline number. */
export function Stat({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
  return (
    <div className="rounded-xl border bg-card p-4">
      <p className="text-sm text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {note && <p className="mt-1 text-xs text-muted-foreground">{note}</p>}
    </div>
  );
}

export type BarRow = { label: string; value: number };

/** Horizontal bars for a breakdown. The numbers are printed, so colour is never the only signal. */
export function BarList({ rows, className, barClass = "bg-primary" }: { rows: BarRow[]; className?: string; barClass?: string }) {
  const max = Math.max(1, ...rows.map((row) => row.value));
  return (
    <ul className={cn("space-y-2.5", className)}>
      {rows.map((row) => (
        <li key={row.label} className="grid grid-cols-[minmax(0,8rem)_1fr_auto] items-center gap-3 text-sm">
          <span className="truncate text-muted-foreground">{row.label}</span>
          <span className="h-2 rounded-full bg-muted" aria-hidden="true">
            <span className={cn("block h-2 rounded-full", barClass)} style={{ width: `${(row.value / max) * 100}%` }} />
          </span>
          <span className="w-10 text-right font-medium tabular-nums">{row.value}</span>
        </li>
      ))}
    </ul>
  );
}

/** `className` colours the legend swatch and `fill` the bars; both are written out so Tailwind sees them. */
export type Series = { key: string; label: string; className: string; fill: string };
export type DayPoint = { date: string; [key: string]: number | string };

/** Daily counts as grouped thin bars (one axis, one unit), with a legend and a table for screen readers. */
export function DailyBars({ points, series, caption }: { points: DayPoint[]; series: Series[]; caption: string }) {
  const max = Math.max(1, ...points.flatMap((p) => series.map((s) => Number(p[s.key]))));
  const height = 140;
  const slot = 100 / Math.max(points.length, 1);
  const barWidth = (slot * 0.8) / series.length;
  const every = Math.ceil(points.length / 6);
  // relative: the screen-reader table is absolutely positioned; without it, it adds height to the whole page.
  return (
    <figure className="relative space-y-3">
      <figcaption className="sr-only">{caption}</figcaption>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-hidden="true">
        {series.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1.5">
            <span className={cn("size-2.5 rounded-sm", s.className)} />
            {s.label}
          </span>
        ))}
      </div>
      <svg viewBox={`0 0 100 ${height + 18}`} preserveAspectRatio="none" className="h-44 w-full overflow-visible" role="img" aria-label={caption}>
        <line x1="0" x2="100" y1={height} y2={height} className="stroke-border" strokeWidth="0.4" vectorEffect="non-scaling-stroke" />
        {points.map((point, index) => (
          <g key={point.date}>
            {series.map((s, seriesIndex) => {
              const value = Number(point[s.key]);
              const h = (value / max) * (height - 6);
              return (
                <rect
                  key={s.key}
                  x={index * slot + slot * 0.1 + seriesIndex * barWidth}
                  y={height - h}
                  width={Math.max(barWidth - 0.15, 0.2)}
                  height={h}
                  rx="0.4"
                  className={s.fill}
                >
                  <title>{`${point.date}: ${value} ${s.label.toLowerCase()}`}</title>
                </rect>
              );
            })}
          </g>
        ))}
      </svg>
      <div className="flex justify-between text-[0.7rem] text-muted-foreground tabular-nums" aria-hidden="true">
        {points.filter((_, index) => index % every === 0).map((p) => (
          <span key={p.date}>{p.date.slice(5)}</span>
        ))}
      </div>
      <table className="sr-only">
        <caption>{caption}</caption>
        <thead>
          <tr><th>Date</th>{series.map((s) => <th key={s.key}>{s.label}</th>)}</tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.date}><td>{p.date}</td>{series.map((s) => <td key={s.key}>{p[s.key]}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
