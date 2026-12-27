import { useState } from "react";

export type Series = { label: string; values: number[] };
// Fixed order, checked for color-vision deficiency on a white surface.
const colors = ["#257de0", "#f47230", "#00b894"];

function Legend({ series }: { series: Series[] }) {
  if (series.length < 2) return null;
  return (
    <div className="legend">
      {series.map((s, i) => (
        <span key={s.label}>
          <i style={{ background: colors[i] }} /> {s.label}
        </span>
      ))}
    </div>
  );
}

function Table({ labels, series }: { labels: string[]; series: Series[] }) {
  return (
    <details>
      <summary>Table</summary>
      <table>
        <thead>
          <tr>
            <th />
            {series.map((s) => (
              <th key={s.label}>{s.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {labels.map((label, i) => (
            <tr key={label + i}>
              <td>{label}</td>
              {series.map((s) => (
                <td key={s.label}>{s.values[i]}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

function Tooltip({
  labels,
  series,
  index,
  unit,
}: {
  labels: string[];
  series: Series[];
  index: number;
  unit: string;
}) {
  const place = (100 * (index + 0.5)) / labels.length;
  return (
    <div className="tooltip" style={place > 50 ? { right: 100 - place + "%" } : { left: place + "%" }}>
      <small>{labels[index]}</small>
      {series.map((s) => (
        <div key={s.label}>
          <b>
            {s.values[index]}
            {unit}
          </b>{" "}
          {s.label}
        </div>
      ))}
    </div>
  );
}

type Props = { title: string; labels: string[]; series: Series[]; note?: string; unit?: string };

export function Bars({ title, labels, series, note, unit = "" }: Props) {
  const [index, hover] = useState<number>();
  const totals = labels.map((_, i) => series.reduce((sum, s) => sum + s.values[i], 0));
  const top = Math.max(1, ...totals);
  return (
    <figure className="panel" aria-label={title}>
      <h2>{title}</h2>
      <Legend series={series} />
      <div className="plot" onMouseLeave={() => hover(undefined)}>
        {labels.map((label, i) => (
          <button
            key={label}
            aria-label={label + ": " + series.map((s) => s.values[i] + unit + " " + s.label).join(", ")}
            onMouseEnter={() => hover(i)}
            onFocus={() => hover(i)}
            onBlur={() => hover(undefined)}
          >
            <span className="bar">
              {series.length === 1 && <small>{totals[i]}</small>}
              {series.map((s, n) => (
                <i
                  key={s.label}
                  style={{ height: (85 * s.values[i]) / top + "%", background: colors[n] }}
                />
              ))}
            </span>
            <small>{label}</small>
          </button>
        ))}
        {index != null && <Tooltip {...{ labels, series, index, unit }} />}
      </div>
      {note && <figcaption>{note}</figcaption>}
      <Table labels={labels} series={series} />
    </figure>
  );
}

export function Line({ title, labels, series, note, unit = "" }: Props) {
  const [index, hover] = useState<number>();
  const values = series[0]?.values ?? [];
  const top = Math.max(1, ...values) * 1.1;
  const x = (i: number) => (100 * (i + 0.5)) / values.length;
  const y = (v: number) => 100 - (100 * v) / top;
  return (
    <figure className="panel" aria-label={title}>
      <h2>{title}</h2>
      {values.length === 0 ? (
        <p>No requests in the last 15 minutes.</p>
      ) : (
        <>
          <div
            className="plot line"
            tabIndex={0}
            aria-label={title + ". Use the arrow keys to read values."}
            onMouseLeave={() => hover(undefined)}
            onBlur={() => hover(undefined)}
            onMouseMove={(e) => {
              const box = e.currentTarget.getBoundingClientRect();
              const at = Math.floor((values.length * (e.clientX - box.left)) / box.width);
              hover(Math.max(0, Math.min(values.length - 1, at)));
            }}
            onKeyDown={(e) => {
              const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
              if (move)
                hover(Math.max(0, Math.min(values.length - 1, (index ?? values.length - 1) + move)));
            }}
          >
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <polyline
                points={values.map((v, i) => x(i) + "," + y(v)).join(" ")}
                fill="none"
                stroke={colors[0]}
                strokeWidth="2"
                vectorEffect="non-scaling-stroke"
              />
            </svg>
            {(index != null || values.length === 1) && (
              <>
                {index != null && <hr style={{ left: x(index) + "%" }} />}
                <i
                  className="dot"
                  style={{ left: x(index ?? 0) + "%", top: y(values[index ?? 0]) + "%", background: colors[0] }}
                />
              </>
            )}
            {index != null && <Tooltip {...{ labels, series, index, unit }} />}
          </div>
          <div className="axis">
            <small>{labels[0]}</small>
            <small>{labels.at(-1)}</small>
          </div>
          <Table labels={labels} series={series} />
        </>
      )}
      {note && <figcaption>{note}</figcaption>}
    </figure>
  );
}
