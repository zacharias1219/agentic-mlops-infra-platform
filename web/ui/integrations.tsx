import { ReactNode } from "react";
import { Button, Status } from "./controls";
import { AppShell, useShell } from "./shell";

export type Integration = {
  name: string;
  description: string;
  connected: boolean;
};

export type DataSource = {
  id: string;
  label: string;
  description: string;
  capabilities: Record<string, string>;
  current: boolean;
};

export function Connect({
  sources,
  onChoose,
  sections,
  children,
}: {
  sources: DataSource[];
  /** Missing for people who may not change the source. */
  onChoose?: (id: string) => void;
  sections: { label: string; items: Integration[] }[];
  /** Shown between the data sources and the tools. */
  children?: ReactNode;
}) {
  const shell = useShell();
  return (
    <AppShell
      actions={
        <Button onClick={() => shell.inspect("Connections")}>Check connections</Button>
      }
    >
      <p>The data source and tools this workspace uses.</p>
      <section>
        <h2>Data source</h2>
        <p>
          New requests read from the source in use. If you switch, a request that hasn't
          started yet waits until you switch back.
          {!onChoose && " Only owners can switch."}
        </p>
        <div className="cards sources">
          {sources.map((source) => (
            <article key={source.id} className="panel">
              <header>
                <h3>{source.label}</h3>
                <Status value={source.current ? "In use" : "Available"} />
              </header>
              <p>{source.description}</p>
              <dl>
                {Object.entries(source.capabilities).map(([name, detail]) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd>{detail}</dd>
                  </div>
                ))}
              </dl>
              {onChoose && !source.current && (
                <Button variant="secondary" onClick={() => onChoose(source.id)}>
                  Use {source.label}
                </Button>
              )}
            </article>
          ))}
        </div>
      </section>
      {children}
      {sections.map((section) => (
        <section key={section.label}>
          <h2>{section.label}</h2>
          <div className="cards">
            {section.items.map((item) => (
              <button
                key={item.name}
                className="card"
                onClick={() => shell.inspect(item.name)}
              >
                <b>{item.name}</b>
                <span>{item.description}</span>
                <Status value={item.connected ? "Ready" : "Not checked"} />
              </button>
            ))}
          </div>
        </section>
      ))}
    </AppShell>
  );
}
