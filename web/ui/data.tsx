import { useEffect, useRef, useState } from "react";
import type { Api } from "../main";
import { Button, Status } from "./controls";
import { AppShell, useShell } from "./shell";

type Column = {
  name: string;
  type: string;
  kind: string;
  key: "primary" | "unique" | null;
  with?: string[];
  references: string | null;
  likely_key?: boolean;
  missing?: number | null;
  distinct?: number | null;
};
type Table = {
  table: string;
  added: boolean;
  /** Columns beyond what the platform looks at. */
  left_out: number;
  columns: Column[];
};
type Listing = { source: string; label: string; tables: Table[] };
type Finding = {
  level: "blocker" | "warning" | "note";
  area: "outcome" | "leakage" | "quality";
  column: string | null;
  text: string;
};
type Report = {
  table: string;
  verdict: string;
  rows: { checked: number; total: number | null; spread: boolean };
  coverage: { column: string; first: string; last: string; whole: boolean }[];
  outcome: string | null;
  known: string | null;
  outcomes: string[];
  dates: string[];
  findings: Finding[];
  columns: Column[];
};

const FILES = "file"; // The data source that people can add tables to.
const areas = { outcome: "Outcome", leakage: "Gives away the answer", quality: "Data quality" };
const levels = { blocker: "Must fix", warning: "Look at this", note: "Good to know" };

function share(value: number) {
  if (value > 0 && value < 0.01) return "under 1%";
  if (value < 1 && value > 0.99) return "over 99%";
  return Math.round(100 * value) + "%";
}

function keyOf(c: Column) {
  const parts = [];
  if (c.key)
    parts.push(
      (c.key === "primary" ? "Primary key" : "Unique") +
        (c.with?.length ? ", with " + c.with.join(", ") : ""),
    );
  if (c.likely_key) parts.push("Probably the key");
  if (c.references) parts.push("Points to " + c.references);
  return parts.join(" · ");
}

function Columns({ columns, checked }: { columns: Column[]; checked: boolean }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th>Column</th>
            <th>Type</th>
            <th>Key</th>
            {checked && <th>Missing</th>}
            {checked && <th>Different values</th>}
          </tr>
        </thead>
        <tbody>
          {columns.map((c) => (
            <tr key={c.name}>
              <td>{c.name}</td>
              <td>{c.type}</td>
              <td>{keyOf(c)}</td>
              {checked && <td>{c.missing == null ? "—" : share(c.missing)}</td>}
              {checked && <td>{c.distinct?.toLocaleString() ?? "—"}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function rowsRead({ checked, total, spread }: Report["rows"]) {
  const n = checked.toLocaleString();
  if (total === checked) return `All ${n} rows were checked.`;
  const of = total == null ? "" : ` of ${total.toLocaleString()}`;
  return `${n}${of} rows were checked, ${spread ? "taken from across the table" : "from the start of the table, which may not represent the rest"}. Percentages are about those rows.`;
}

export function Data({ api, readOnly, manages }: { api: Api; readOnly: boolean; manages: boolean }) {
  const shell = useShell();
  const [listing, setListing] = useState<Listing>(),
    [chosen, setChosen] = useState(""),
    [report, setReport] = useState<Report>(),
    [outcome, setOutcome] = useState(""),
    [known, setKnown] = useState(""),
    [removing, setRemoving] = useState(false),
    [busy, setBusy] = useState(false),
    [notice, say] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const table = listing?.tables.find((t) => t.table === chosen);

  async function act(working: string, work: () => Promise<string | void>) {
    setBusy(true);
    say(working);
    try {
      say((await work()) || "");
    } catch (e) {
      say(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  function open(name: string) {
    setChosen(name);
    setReport(undefined);
    setRemoving(false);
    say("");
  }
  async function load(name?: string) {
    const next: Listing = await api("data");
    setListing(next);
    const found = next.tables.find((t) => t.table === name) ?? next.tables[0];
    open(found?.table ?? "");
  }
  useEffect(() => {
    act("Looking for tables…", () => load());
  }, []);

  const check = (choice: { outcome?: string; known?: string } = {}) =>
    act("Checking the table. This can take half a minute…", async () => {
      const next: Report = await api("data/check", {
        source: listing!.source,
        table: chosen,
        consent: true,
        ...choice,
      });
      setReport(next);
      setOutcome(next.outcome ?? "");
      setKnown(next.known ?? "");
    });
  const add = (picked: File) =>
    act("Adding the file…", async () => {
      const { table } = await api("data/files?name=" + encodeURIComponent(picked.name), picked);
      await load(table);
    });
  const remove = () =>
    act("Removing the file…", async () => {
      await api("data/files/remove", { table: chosen });
      await load();
    });
  const changed = report && (outcome !== (report.outcome ?? "") || known !== (report.known ?? ""));

  return (
    <AppShell
      actions={
        listing?.source === FILES &&
        !readOnly && (
          <>
            <input
              ref={file}
              type="file"
              accept=".csv,text/csv"
              aria-label="CSV file"
              hidden
              onChange={(e) => {
                const picked = e.target.files?.[0];
                e.target.value = "";
                if (picked) add(picked);
              }}
            />
            <Button disabled={busy} onClick={() => file.current!.click()}>
              Add a CSV file
            </Button>
          </>
        )
      }
    >
      <p>
        {listing ? `Tables this workspace can read from its data source, ${listing.label}. ` : ""}
        Check one to see if it can teach a prediction. Runs still use the sample subscriptions.
      </p>
      {listing && listing.source !== FILES && (
        <p>
          To check a CSV file of your own,{" "}
          {manages ? "switch the data source to CSV file first." : "ask an owner to switch the data source to CSV file."}{" "}
          {manages && (
            <Button variant="ghost" onClick={() => shell.onNavigate("Integrations")}>
              Open Integrations
            </Button>
          )}
        </p>
      )}
      <p role="status">{notice}</p>
      {listing && !listing.tables.length && <p>There are no tables this connection may read.</p>}
      {table && (
        <div className="split">
          <ul className="tree" aria-label="Tables">
            {listing!.tables.map((t) => (
              <li key={t.table}>
                <button aria-pressed={t.table === chosen} disabled={busy} onClick={() => open(t.table)}>
                  <span>{t.table}</span>
                  <small>{t.columns.length + t.left_out} columns</small>
                </button>
              </li>
            ))}
          </ul>
          <div className="data">
            <section className="panel">
              <header>
                <h2>{table.table}</h2>
                {report && <Status value={report.verdict} />}
              </header>
              {!report && !readOnly && (
                <>
                  <p>
                    The check reads up to 10,000 rows. They stay inside the platform, are not saved,
                    and no AI model sees them.
                  </p>
                  <div className="actions">
                    <Button disabled={busy} onClick={() => check()}>
                      Allow and check
                    </Button>
                    {table.added && !removing && (
                      <Button variant="secondary" disabled={busy} onClick={() => setRemoving(true)}>
                        Remove file
                      </Button>
                    )}
                    {removing && (
                      <>
                        <Button variant="secondary" disabled={busy} onClick={remove}>
                          Yes, delete this copy
                        </Button>
                        <Button variant="ghost" disabled={busy} onClick={() => setRemoving(false)}>
                          Keep it
                        </Button>
                      </>
                    )}
                  </div>
                </>
              )}
              {!report && readOnly && <p>Only members and owners can check a table.</p>}
              {report && (
                <>
                  <p>{rowsRead(report.rows)}</p>
                  <form
                    className="choices"
                    onSubmit={(e) => {
                      e.preventDefault();
                      check({ outcome: outcome || undefined, known: known || undefined });
                    }}
                  >
                    <label>
                      <small>What happened (the outcome)</small>
                      <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
                        {!report.outcome && <option value="">Not found</option>}
                        {report.outcomes.map((name) => (
                          <option key={name}>{name}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <small>When the row was known</small>
                      <select value={known} onChange={(e) => setKnown(e.target.value)}>
                        {!report.known && <option value="">Not found</option>}
                        {report.dates.map((name) => (
                          <option key={name}>{name}</option>
                        ))}
                      </select>
                    </label>
                    <Button type="submit" variant="secondary" disabled={busy || !changed}>
                      Check again
                    </Button>
                  </form>
                  {report.coverage.length > 0 && (
                    <dl>
                      {report.coverage.map((c) => (
                        <div key={c.column}>
                          <dt>{c.column}</dt>
                          <dd>
                            {c.first} to {c.last}
                            {!c.whole && " in the rows checked"}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  )}
                </>
              )}
            </section>
            {report && (
              <section className="panel">
                <h2>Findings</h2>
                {!report.findings.length && (
                  <p>These checks found no problems. That doesn't prove the data is good.</p>
                )}
                <ul className="findings">
                  {report.findings.map((f, i) => (
                    <li key={i}>
                      <Status value={levels[f.level]} />
                      <div>
                        <b>{f.column ?? "Whole table"}</b> <small>{areas[f.area]}</small>
                        <p>{f.text}</p>
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <section className="panel">
              <h2>Columns</h2>
              {table.left_out > 0 && (
                <p>{table.left_out.toLocaleString()} more columns are not shown or checked.</p>
              )}
              <Columns columns={(report ?? table).columns} checked={!!report} />
            </section>
          </div>
        </div>
      )}
    </AppShell>
  );
}
