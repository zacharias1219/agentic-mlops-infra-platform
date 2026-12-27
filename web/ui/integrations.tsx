import { Button, Status } from "./controls";
import { AppShell, useShell } from "./shell";

export type Integration = {
  name: string;
  description: string;
  connected: boolean;
};

export function Connect({
  sections,
}: {
  sections: { label: string; items: Integration[] }[];
}) {
  const shell = useShell();
  return (
    <AppShell
      actions={
        <Button onClick={() => shell.inspect("Connections")}>Check connections</Button>
      }
    >
      <p>The data source and tools this workspace uses.</p>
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
