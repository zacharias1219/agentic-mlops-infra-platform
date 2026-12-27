import { FormEvent, useEffect, useState } from "react";
import type { Api } from "../main";
import { Button, Status, TextField } from "./controls";

type State = {
  connected: boolean;
  host?: string;
  database?: string;
  schema?: string;
  name?: string;
  /** Whether runs can use the table, not only a sample. */
  fits?: boolean;
  by?: string;
  at?: string;
};
type Table = { schema: string; name: string; columns: number; fits: boolean };
type Found = { database: string; databases: string[]; tables: Table[]; more: boolean };
type Rows = { columns: string[]; rows: (string | null)[][] };

const grants = `CREATE USER mlops_reader WITH PASSWORD 'choose-a-password';
GRANT USAGE ON SCHEMA rehearsal TO mlops_reader;
GRANT SELECT ON rehearsal.subscriptions TO mlops_reader;`;

export function TigerAccount({
  api,
  manages,
  onChange,
}: {
  api: Api;
  manages: boolean;
  /** Called after anything that can change which sources are offered. */
  onChange: () => Promise<void>;
}) {
  const [state, setState] = useState<State>(),
    [text, setText] = useState(""),
    [replacing, setReplacing] = useState(false),
    [removing, setRemoving] = useState(false),
    [found, setFound] = useState<Found>(),
    [schema, setSchema] = useState(""),
    [name, setName] = useState(""),
    [allowed, setAllowed] = useState(false),
    [rows, setRows] = useState<Rows>(),
    [busy, setBusy] = useState(false),
    [notice, say] = useState("");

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
  useEffect(() => {
    act("", async () => setState(await api("tiger")));
  }, []);

  function changed(next: State) {
    setState(next);
    setRows(undefined);
    setAllowed(false);
    setReplacing(false);
    setRemoving(false);
  }
  function showTables(next: Found, keep?: State) {
    const start = next.tables.find((t) => t.schema === keep?.schema && t.name === keep?.name)
      ?? next.tables.find((t) => t.fits) ?? next.tables[0];
    setFound(next);
    setSchema(start?.schema ?? "");
    setName(start?.name ?? "");
  }
  const look = (database?: string) =>
    act("Looking for tables…", async () =>
      showTables(await api("tiger/tables", { database }), state),
    );
  function connect(e: FormEvent) {
    e.preventDefault();
    act("Checking the login…", async () => {
      const next: State = await api("tiger", { connection: text.trim() });
      setText("");
      changed(next);
      setFound(undefined);
      await onChange();
      if (next.name) return "The login was replaced. The earlier one is deleted here.";
      showTables(await api("tiger/tables", {}));
    });
  }
  function choose(e: FormEvent) {
    e.preventDefault();
    act("Checking the table…", async () => {
      changed(await api("tiger/table", { database: found!.database, schema, name }));
      setFound(undefined);
      await onChange();
    });
  }
  const test = () =>
    act("Testing…", async () => {
      await api("tiger/test", {});
      return "The connection works and the login can only read.";
    });
  const sample = () =>
    act("Reading up to five rows…", async () => {
      const target = { database: state!.database, schema: state!.schema, name: state!.name };
      setRows(await api("tiger/sample", { consent: true, target }));
    });
  const disconnect = () =>
    act("Disconnecting…", async () => {
      changed(await api("tiger/disconnect", {}));
      setFound(undefined);
      await onChange();
      return "Disconnected. The login is deleted here. Remove it in Tiger Data too if you no longer need it.";
    });

  if (!state) return null;
  const schemas = [...new Set(found?.tables.map((t) => t.schema))];
  const tables = found?.tables.filter((t) => t.schema === schema) ?? [];
  const entry = (
    <form className="stack" onSubmit={connect}>
      <label>
        {state.connected ? "New connection string" : "Connection string"}
        <TextField
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder="postgres://user:password@….tsdb.cloud.timescale.com:5432/tsdb"
          required
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <p>
        {state.connected
          ? "The saved login is kept until the new one works. A string for another service starts over, and you choose a table again."
          : "It is stored encrypted and never shown again. Logins that can change data are refused."}
      </p>
      <details>
        <summary>How to make a login that can only read</summary>
        <p>Run this in your service's SQL editor, with your own password and table:</p>
        <pre>{grants}</pre>
        <p>Then put that user name and password into the service's connection string.</p>
      </details>
      <div className="actions">
        <Button type="submit" disabled={busy}>
          {state.connected ? "Replace login" : "Connect"}
        </Button>
        {state.connected && (
          <Button variant="secondary" onClick={() => setReplacing(false)}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
  return (
    <section>
      <h2>Your Tiger Data account</h2>
      <div className="panel tiger">
        {!state.connected && (manages ? entry : <p>Not connected. Only owners can connect one.</p>)}
        {state.connected && (
          <>
            <dl>
              <div>
                <dt>Service</dt>
                <dd>{state.host}</dd>
              </div>
              <div>
                <dt>Database</dt>
                <dd>{state.database}</dd>
              </div>
              <div>
                <dt>Table</dt>
                <dd>{state.name ? state.schema + "." + state.name : "Not chosen yet"}</dd>
              </div>
              <div>
                <dt>Last changed</dt>
                <dd>
                  {new Date(state.at!).toLocaleString()} by {state.by}
                </dd>
              </div>
            </dl>
            {state.name &&
              (state.fits ? (
                <p>
                  This table has the columns that runs need, so it is listed under Data source. For
                  now a run also needs the sample rows in it.
                </p>
              ) : (
                <p>
                  <Status value="Sample only" /> This table doesn't have the columns that runs need,
                  so it can't be a data source yet.
                </p>
              ))}
          </>
        )}
        {state.connected && manages && !replacing && !found && !removing && (
          <div className="actions">
            <Button variant={state.name ? "secondary" : "primary"} disabled={busy} onClick={() => look()}>
              {state.name ? "Change table" : "Choose a table"}
            </Button>
            <Button variant="secondary" disabled={busy} onClick={test}>
              Test connection
            </Button>
            <Button variant="secondary" onClick={() => setReplacing(true)}>
              Replace login
            </Button>
            <Button variant="secondary" onClick={() => setRemoving(true)}>
              Disconnect
            </Button>
          </div>
        )}
        {replacing && entry}
        {removing && (
          <>
            <p>
              Disconnect this account? The login is deleted here at once. If it is the data source in
              use, the workspace goes back to its default, and requests that haven't read their data
              wait.
            </p>
            <div className="actions">
              <Button disabled={busy} onClick={disconnect}>
                Disconnect
              </Button>
              <Button variant="secondary" onClick={() => setRemoving(false)}>
                Keep it
              </Button>
            </div>
          </>
        )}
        {found && (
          <form className="stack" onSubmit={choose}>
            <label>
              Database
              <select
                className="field"
                disabled={busy}
                value={found.database}
                onChange={(e) => look(e.target.value)}
              >
                {found.databases.map((d) => (
                  <option key={d}>{d}</option>
                ))}
              </select>
            </label>
            {tables.length ? (
              <>
                <label>
                  Schema
                  <select
                    className="field"
                    value={schema}
                    onChange={(e) => {
                      setSchema(e.target.value);
                      setName(found.tables.find((t) => t.schema === e.target.value)!.name);
                    }}
                  >
                    {schemas.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Table
                  <select className="field" value={name} onChange={(e) => setName(e.target.value)}>
                    {tables.map((t) => (
                      <option key={t.name} value={t.name}>
                        {t.name} · {t.columns} columns{t.fits ? "" : " · sample only"}
                      </option>
                    ))}
                  </select>
                </label>
                {found.more && <p>Only the first {found.tables.length} tables are listed.</p>}
              </>
            ) : (
              <p>
                This login can't read any table here. Choose another database, or give the login
                access to a table and look again.
              </p>
            )}
            <div className="actions">
              {tables.length ? (
                <Button type="submit" disabled={busy}>
                  Use this table
                </Button>
              ) : (
                <Button disabled={busy} onClick={() => look(found.database)}>
                  Look again
                </Button>
              )}
              <Button variant="secondary" onClick={() => setFound(undefined)}>
                Cancel
              </Button>
            </div>
          </form>
        )}
        {manages && state.name && !found && !replacing && !removing && !rows && (
          <div className="stack">
            <label>
              <input
                type="checkbox"
                checked={allowed}
                onChange={(e) => setAllowed(e.target.checked)}
              />{" "}
              Allow reading up to five rows from {state.schema}.{state.name}. They are shown to you
              once and not kept.
            </label>
            <div className="actions">
              <Button variant="secondary" disabled={!allowed || busy} onClick={sample}>
                Show a sample
              </Button>
            </div>
          </div>
        )}
        {rows && !found && !replacing && !removing && (
          <div className="scroll">
            {rows.rows.length ? (
              <table>
                <thead>
                  <tr>
                    {rows.columns.map((c) => (
                      <th key={c}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.rows.map((row, i) => (
                    <tr key={i}>
                      {row.map((value, j) => (
                        <td key={j}>{value ?? "—"}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p>The table is empty.</p>
            )}
          </div>
        )}
        {notice && <p role="status">{notice}</p>}
      </div>
    </section>
  );
}
