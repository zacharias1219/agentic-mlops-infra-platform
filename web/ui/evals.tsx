import { ReactNode } from "react";
import { Button, Status } from "./controls";
import { AppShell } from "./shell";

export type Check = { id: string; input: string; expected: string; output: string };

export function Evals({
  title,
  lastRun,
  summary,
  stats,
  models,
  cases,
  children,
  onRun,
  onCheck,
}: {
  title: string;
  lastRun: string;
  summary: string;
  stats: { label: string; value: string; note: string; good: boolean }[];
  models: { name: string; values: (string | number)[] }[];
  cases: Check[];
  children: ReactNode;
  onRun: () => void;
  onCheck: (check: Check) => void;
}) {
  return (
    <AppShell title={title} actions={<Button onClick={onRun}>Recheck</Button>}>
      <p>
        Evaluated {lastRun}. {summary}
      </p>
      <div className="tiles">
        {stats.map((s) => (
          <div className="tile" key={s.label}>
            <small>{s.label}</small>
            <strong>{s.value}</strong>
            <small>
              {s.good ? "▲" : "▼"} {s.note}
            </small>
          </div>
        ))}
      </div>
      <article className="panel">
        <h2>Models compared</h2>
        <table>
          <thead>
            <tr>
              {["Model", "Cutoff", "Caught", "Missed", "False alarms", "F1"].map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {models.map((m) => (
              <tr key={m.name}>
                <td>{m.name}</td>
                {m.values.map((v, i) => (
                  <td key={i}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {children}
      </article>
      <article className="panel">
        <h2>Checks</h2>
        <ul className="checks">
          {cases.map((c) => (
            <li key={c.id}>
              <button onClick={() => onCheck(c)}>
                <Status value={c.output} /> {c.input}
              </button>
            </li>
          ))}
        </ul>
      </article>
    </AppShell>
  );
}
