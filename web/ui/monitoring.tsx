import { ReactNode } from "react";
import { Bars, Line, Series } from "./chart";
import { Status } from "./controls";
import { AppShell } from "./shell";

export function Monitor({
  actions,
  stats,
  details,
  drift,
  batches,
  flagged,
  plans,
  latency,
  children,
}: {
  actions: ReactNode;
  stats: { label: string; value: string }[];
  details: { label: string; value: string }[];
  drift: { label: string; p: number }[];
  batches: string[];
  flagged: number[];
  plans: Series[];
  latency: [number, number][];
  children: ReactNode;
}) {
  return (
    <AppShell actions={actions}>
      <div className="tiles">
        {stats.map((s) => (
          <div className="tile" key={s.label}>
            <small>{s.label}</small>
            <strong>{s.value}</strong>
          </div>
        ))}
      </div>
      <div className="split even">
        <Bars
          title="Subscribers flagged per batch"
          labels={batches}
          series={[{ label: "Flagged", values: flagged }]}
          note="250 subscribers per batch. P6 is the held-out period, P7 is later data."
        />
        <Line
          title="95th percentile latency (ms)"
          labels={latency.map(([time]) => new Date(time * 1000).toLocaleTimeString())}
          series={[{ label: "p95", values: latency.map(([, ms]) => ms) }]}
          unit=" ms"
          note="Prometheus, last 15 minutes"
        />
      </div>
      <Bars title="Subscribers by plan" labels={batches} series={plans} />
      <div className="split even">
        <article className="panel">
          <h2>Input drift</h2>
          <table>
            <thead>
              <tr>
                <th>Feature</th>
                <th>p-value</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {drift.map(({ label, p }) => (
                <tr key={label}>
                  <td>{label}</td>
                  <td>{p < 0.001 ? "< 0.001" : p.toFixed(3)}</td>
                  <td>
                    <Status value={p < 0.05 ? "Shifted" : "Stable"} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </article>
        <article className="panel">
          <h2>Service and outcomes</h2>
          <dl>
            {details.map((d) => (
              <div key={d.label}>
                <dt>{d.label}</dt>
                <dd>{d.value}</dd>
              </div>
            ))}
          </dl>
        </article>
      </div>
      {children}
    </AppShell>
  );
}
