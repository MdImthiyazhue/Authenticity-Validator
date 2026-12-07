import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useApi } from "../api";
import { useUser } from "../auth";
import type { Insights } from "../types";
import { Empty, Loading, Notice, PageHead, Select, formatDate, plural } from "../ui";

const SERIES = [
  { key: "confirmed", label: "Confirmed", color: "var(--series-confirmed)", verdicts: ["authentic"] },
  { key: "unclear", label: "Unclear", color: "var(--series-unclear)", verdicts: ["needs_review", "unverifiable"] },
  { key: "rejected", label: "Rejected", color: "var(--series-rejected)", verdicts: ["mismatch", "revoked", "not_on_record"] },
] as const;

type Group = { label: string; values: number[]; total: number };

const FIELDS: Record<string, string> = {
  holder_name: "Name",
  course: "Qualification",
  grade: "Grade",
  date: "Date",
  roll_number: "Roll number",
  serial: "Number",
  issuer: "Institution",
  qr: "QR signature",
  blocked_file: "Known forgery",
};

export function Overview() {
  const user = useUser();
  const [days, setDays] = useState("30");
  const { data, error } = useApi<Insights>(`/insights?days=${days}`);
  const intro = { admin: "Every check on the platform.", registrar: `Checks of certificates from ${user.institution?.name}.`, verifier: "The checks you have run." }[user.role];
  return (
    <>
      <PageHead title="Overview" intro={intro}>
        <Select
          label="Period"
          hideLabel
          value={days}
          onChange={setDays}
          options={[
            ["7", "Last 7 days"],
            ["30", "Last 30 days"],
            ["90", "Last 90 days"],
            ["365", "Last 12 months"],
          ]}
        />
      </PageHead>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data && <Body data={data} showPatterns={user.role !== "verifier"} />}
    </>
  );
}

function Body({ data, showPatterns }: { data: Insights; showPatterns: boolean }) {
  const totals = SERIES.map((s) => s.verdicts.reduce((sum, v) => sum + data.totals[v], 0));
  const all = totals.reduce((a, b) => a + b, 0);
  const most = Math.max(1, ...data.mismatched_fields.map((f) => f.count));
  return (
    <div className="stack">
      {data.open_reviews > 0 && (
        <Notice tone="unsure">
          {showPatterns ? (
            <Link to="/app/reviews">{plural(data.open_reviews, "certificate")} waiting for a decision</Link>
          ) : (
            `${plural(data.open_reviews, "certificate")} with an institution for review`
          )}
        </Notice>
      )}
      {all === 0 ? (
        <div className="panel">
          <Empty title="No checks in this period">
            <Link to="/app/verify">Verify a certificate</Link>
          </Empty>
        </div>
      ) : (
        <>
          <dl className="tiles">
            <div className="tile">
              <dt>Checked</dt>
              <dd>{all.toLocaleString()}</dd>
            </div>
            {SERIES.map((s, i) => (
              <div key={s.key} className="tile">
                <dt>
                  <span className="swatch" style={{ background: s.color }} /> {s.label}
                </dt>
                <dd>{totals[i]!.toLocaleString()}</dd>
              </div>
            ))}
          </dl>
          <TrendChart data={data} />
        </>
      )}
      {showPatterns && all > 0 && (
        <div className="split">
          <section className="panel">
            <h2 style={{ paddingBottom: "0.25rem" }}>Numbers being reused</h2>
            {data.reused_numbers.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Genuine certificate</th>
                      <th className="number">Different forged copies</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.reused_numbers.map((r) => (
                      <tr key={r.institution + r.serial}>
                        <td>
                          {r.serial}
                          <div className="soft">{r.institution}</div>
                        </td>
                        <td className="number">{r.forged_copies}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="soft" style={{ padding: "0 1.25rem 1.25rem" }}>
                No number has appeared on more than one forged copy.
              </p>
            )}
          </section>
          <section className="panel">
            <h2>What forgers change</h2>
            {data.mismatched_fields.length ? (
              <ul className="bars">
                {data.mismatched_fields.map((f) => (
                  <li key={f.field}>
                    <span>{FIELDS[f.field] ?? f.field}</span>
                    <i style={{ width: `${(f.count / most) * 100}%` }} />
                    <span className="number">{f.count}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="soft" style={{ padding: "0.25rem 1.25rem 1.25rem" }}>
                No mismatches in this period.
              </p>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

/** Daily up to a month, then weekly, then by month, so columns stay readable. */
function grouped(data: Insights): Group[] {
  const groups = new Map<string, Group>();
  data.daily.forEach((day, i) => {
    let key = day.date;
    let label = formatDate(day.date);
    if (data.days > 180) {
      key = day.date.slice(0, 7);
      label = new Date(`${key}-01T00:00:00`).toLocaleDateString(undefined, { month: "long", year: "numeric" });
    } else if (data.days > 45) {
      const first = data.daily[i - (i % 7)]!;
      key = first.date;
      label = `Week from ${formatDate(first.date)}`;
    }
    const group = groups.get(key) ?? { label, values: SERIES.map(() => 0), total: 0 };
    SERIES.forEach((s, j) => {
      const n = s.verdicts.reduce((sum, v) => sum + day[v], 0);
      group.values[j]! += n;
      group.total += n;
    });
    groups.set(key, group);
  });
  return [...groups.values()];
}

function ticksFor(max: number): number[] {
  const rough = Math.max(1, max / 4);
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough)!);
  return Array.from({ length: Math.ceil(max / step) + 1 }, (_, i) => i * step);
}

const HEIGHT = 220;
const LEFT = 36;
const BOTTOM = 24;

function TrendChart({ data }: { data: Insights }) {
  const groups = useMemo(() => grouped(data), [data]);
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  useLayoutEffect(() => {
    if (!frame.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry!.contentRect.width));
    observer.observe(frame.current);
    return () => observer.disconnect();
  }, [table]);

  const ticks = ticksFor(Math.max(1, ...groups.map((g) => g.total)));
  const top = ticks.at(-1)!;
  const plot = HEIGHT - BOTTOM - 8;
  const y = (n: number) => 8 + plot - (n / top) * plot;
  const slot = (width - LEFT) / groups.length;
  const bar = Math.min(24, slot * 0.7);
  const every = Math.ceil(groups.length / Math.max(2, Math.floor(width / 130)));
  const short = (label: string) => label.replace("Week from ", "").replace(/ \d{4}$|, \d{4}$/, "");
  const active = hover === null ? null : groups[hover]!;

  return (
    <section className="panel">
      <header style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem 1.25rem", alignItems: "center" }}>
        <h2>Results over time</h2>
        <ul style={{ display: "flex", gap: "1rem", fontSize: "0.875rem" }} aria-label="Legend">
          {SERIES.map((s) => (
            <li key={s.key} style={{ display: "flex", alignItems: "center", gap: "0.375rem" }}>
              <span className="swatch" style={{ background: s.color }} /> {s.label}
            </li>
          ))}
        </ul>
        <button type="button" className="button quiet" style={{ marginLeft: "auto" }} onClick={() => setTable(!table)}>
          {table ? "Show chart" : "Show table"}
        </button>
      </header>
      {table ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Period</th>
                {SERIES.map((s) => (
                  <th key={s.key} className="number">
                    {s.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {groups
                .filter((g) => g.total)
                .map((g) => (
                  <tr key={g.label}>
                    <td>{g.label}</td>
                    {g.values.map((n, i) => (
                      <td key={i} className="number">
                        {n}
                      </td>
                    ))}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="chart">
          <div ref={frame} style={{ position: "relative" }} onMouseLeave={() => setHover(null)}>
            <svg height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} role="group" aria-label="Results over time, stacked columns">
              {ticks.map((t) => (
                <g key={t}>
                  <line className="grid" x1={LEFT} x2={width} y1={y(t)} y2={y(t)} />
                  <text x={LEFT - 8} y={y(t) + 4} textAnchor="end">
                    {t}
                  </text>
                </g>
              ))}
              {groups.map((g, i) => {
                const x = LEFT + slot * i + (slot - bar) / 2;
                const last = g.values.findLastIndex((n) => n > 0);
                let sum = 0;
                return (
                  <g key={g.label}>
                    {g.values.map((n, j) => {
                      if (!n) return null;
                      const y1 = y(sum) - (sum ? 2 : 0);
                      sum += n;
                      const y0 = Math.min(y(sum), y1 - 1);
                      const r = j === last ? Math.min(4, (y1 - y0) / 2, bar / 2) : 0;
                      return (
                        <path
                          key={j}
                          fill={SERIES[j]!.color}
                          d={`M${x} ${y1}V${y0 + r}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}V${y1}z`}
                        />
                      );
                    })}
                    {i % every === 0 && (
                      <text x={LEFT + slot * i + slot / 2} y={HEIGHT - 6} textAnchor={i === 0 && slot < 60 ? "start" : "middle"}>
                        {short(g.label)}
                      </text>
                    )}
                    <rect
                      className="band"
                      x={LEFT + slot * i}
                      y={8}
                      width={slot}
                      height={plot}
                      tabIndex={g.total ? 0 : undefined}
                      role="img"
                      aria-label={`${g.label}: ${SERIES.map((s, j) => `${g.values[j]} ${s.label.toLowerCase()}`).join(", ")}`}
                      onMouseEnter={() => setHover(i)}
                      onFocus={() => setHover(i)}
                      onBlur={() => setHover(null)}
                    />
                  </g>
                );
              })}
            </svg>
            {active && (
              <div
                className="tooltip"
                style={hover! < groups.length / 2 ? { left: LEFT + slot * (hover! + 1) + 6 } : { right: width - LEFT - slot * hover! + 6 }}
              >
                <strong>{active.label}</strong>
                {SERIES.map((s, j) => (
                  <div key={s.key}>
                    <span className="swatch" style={{ background: s.color }} /> {s.label} <b>{active.values[j]}</b>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
