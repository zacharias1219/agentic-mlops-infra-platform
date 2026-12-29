import { FormEvent, useEffect, useState } from "react";
import type { Api } from "../main";
import { Button, Status, TextField } from "./controls";

type Place = { entity: string; project: string; registry: string | null; collection: string | null };
type Audience = { project: string; registry: string | null };
type Check = { passed: boolean; note: string | null; at: string };
type State = {
  connected: boolean;
  user?: string;
  by?: string;
  since?: string;
  place?: Place | null;
  /** The place in one line. Consent names it. */
  target?: string;
  audience?: Audience;
  model?: { artifact: string; run: string; link: string | null } | null;
  checks?: Record<string, Check>;
  /** Whether new runs use this account. */
  current?: boolean;
};
type Places = {
  entity: string;
  entities: string[];
  team: boolean;
  projects: { name: string }[];
  registries: { name: string; collections: string[] }[];
};
type Look = { place: Place; seen: unknown; audience: Audience };

const tests = [
  ["tracking", "Tracking", "Records one test run and reads it back. This can take two minutes."],
  ["upload", "Upload", "Stores a small test file as a new version."],
  ["download", "Exact download", "Fetches that version and compares its contents."],
  ["visibility", "Visibility", "Compares who can see it with what you approved. Writes nothing."],
];

function Seen({ place, audience }: { place: Place; audience: Audience }) {
  return (
    <dl>
      <div>
        <dt>Who can see the project</dt>
        <dd>{audience.project}</dd>
      </div>
      {place.registry && (
        <div>
          <dt>Who can see the registry</dt>
          <dd>{audience.registry}</dd>
        </div>
      )}
    </dl>
  );
}

export function WandbAccount({
  api,
  manages,
  onChange,
}: {
  api: Api;
  manages: boolean;
  /** Called after anything that can change which registry is in use. */
  onChange: () => Promise<void>;
}) {
  const [state, setState] = useState<State>(),
    [text, setText] = useState(""),
    [step, setStep] = useState<"" | "replace" | "remove" | "choose" | "approve">(""),
    [places, setPlaces] = useState<Places>(),
    [project, setProject] = useState(""),
    [target, setTarget] = useState(""),
    [look, setLook] = useState<Look>(),
    [allowed, setAllowed] = useState(false),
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
    act("", async () => setState(await api("wandb")));
  }, []);

  function show(next: "" | "replace" | "remove" | "choose" | "approve") {
    setStep(next);
    setAllowed(false);
    say("");
  }
  async function changed(next: State) {
    setState(next);
    show("");
    await onChange();
  }
  const find = (entity?: string) =>
    act("Looking for projects…", async () => {
      const next: Places = await api("wandb/places", { entity });
      const now = state?.place;
      const same = now?.entity === next.entity;
      setPlaces(next);
      setProject(
        (same && next.projects.find((p) => p.name === now!.project)?.name) || next.projects[0]?.name || "",
      );
      setTarget(same && now!.registry ? now!.registry + "/" + now!.collection : "");
      show("choose");
    });
  function connect(e: FormEvent) {
    e.preventDefault();
    act("Checking the key…", async () => {
      const replaced = state!.connected;
      const next: State = await api("wandb", { key: text.trim() });
      setText("");
      await changed(next);
      if (replaced) return "The key was replaced. The earlier one is deleted here. Delete it in W&B too.";
      await find();
    });
  }
  const review = (place: Place) =>
    act("Checking who can see it…", async () => {
      setLook(await api("wandb/look", place));
      show("approve");
    });
  function pick(e: FormEvent) {
    e.preventDefault();
    const [registry, collection] = target ? target.split("/") : [null, null];
    review({ entity: places!.entity, project, registry, collection });
  }
  const approve = () =>
    act("Saving…", async () => {
      await changed(await api("wandb/place", { place: look!.place, seen: look!.seen, consent: true }));
    });
  const test = (name: string) =>
    act("Testing. This can take two minutes…", async () => {
      setState(await api("wandb/test", { name }));
    });
  const use = () =>
    act(state!.model ? "Switching…" : "Uploading the model and checking the copy. This can take a few minutes…", async () => {
      await changed(await api("wandb/use", { consent: true, target: state!.target }));
      return "New runs use this account.";
    });
  const stop = () =>
    act("Switching…", async () => {
      await changed(await api("wandb/stop", {}));
      return "New runs use the default registry again.";
    });
  const disconnect = () =>
    act("Disconnecting…", async () => {
      await changed(await api("wandb/disconnect", {}));
      return "Disconnected. The key is deleted here. Delete it in W&B too. What was uploaded stays there.";
    });

  if (!state) return null;
  const place = state.place;
  const collections = places?.registries.flatMap((r) => r.collections.map((c) => r.name + "/" + c)) ?? [];
  const entry = (
    <form className="stack" onSubmit={connect}>
      <label>
        {state.connected ? "New API key" : "API key"}
        <TextField
          type="password"
          autoComplete="off"
          spellCheck={false}
          required
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <p>
        {state.connected
          ? "The saved key is kept until the new one works. Your project, approvals and uploaded model stay."
          : "Make one in your W&B user settings, under API keys. It is stored encrypted and never shown again."}
      </p>
      {!state.connected && (
        <p>
          W&B keys can do everything their user can. This app only uses the project and registry you
          approve. For a team, a service account's key limits it further.
        </p>
      )}
      <div className="actions">
        <Button type="submit" disabled={busy}>
          {state.connected ? "Replace key" : "Connect"}
        </Button>
        {state.connected && (
          <Button variant="secondary" onClick={() => show("")}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
  return (
    <section>
      <h2>Your Weights & Biases account</h2>
      <div className="panel account">
        {!state.connected && (manages ? entry : <p>Not connected. Only owners can connect one.</p>)}
        {state.connected && (
          <dl>
            <div>
              <dt>Signed in as</dt>
              <dd>{state.user}</dd>
            </div>
            <div>
              <dt>Project</dt>
              <dd>{place ? place.entity + "/" + place.project : "Not chosen yet"}</dd>
            </div>
            {place && (
              <div>
                <dt>Registry</dt>
                <dd>{place.registry ? place.registry + "/" + place.collection : "None"}</dd>
              </div>
            )}
            <div>
              <dt>Key added</dt>
              <dd>
                {new Date(state.since!).toLocaleString()} by {state.by}
              </dd>
            </div>
          </dl>
        )}
        {place && state.audience && step !== "approve" && <Seen place={place} audience={state.audience} />}
        {place && (
          <p>
            <Status value={state.current ? "In use" : "Not in use"} />{" "}
            {state.current
              ? "New runs download the model from here and check it before using it."
              : "Runs still use the default registry."}
            {state.model && " Model: " + state.model.artifact + "."}
          </p>
        )}
        {state.connected && manages && !step && (
          <>
            <div className="actions">
              <Button variant={place ? "secondary" : "primary"} disabled={busy} onClick={() => find()}>
                {place ? "Change project" : "Choose a project"}
              </Button>
              {place && (
                <Button variant="secondary" disabled={busy} onClick={() => review(place)}>
                  Review who can see it
                </Button>
              )}
              <Button variant="secondary" disabled={busy} onClick={() => show("replace")}>
                Replace key
              </Button>
              <Button variant="secondary" disabled={busy} onClick={() => show("remove")}>
                Disconnect
              </Button>
              {state.current && (
                <Button variant="secondary" disabled={busy} onClick={stop}>
                  Stop using it
                </Button>
              )}
            </div>
            {place && !state.current && (
              <div className="stack">
                {!state.model && (
                  <label>
                    <input type="checkbox" checked={allowed} onChange={(e) => setAllowed(e.target.checked)} />{" "}
                    Allow uploading the model in use and its results to {state.target}.
                    {place.registry && " It becomes the newest version in that collection."}
                  </label>
                )}
                <div className="actions">
                  <Button disabled={busy || (!state.model && !allowed)} onClick={use}>
                    {state.model ? "Use for new runs" : "Upload and use for new runs"}
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
        {place && !step && (
          <table className="tests">
            <tbody>
              {tests.map(([name, title, detail]) => {
                const last = state.checks?.[name];
                return (
                  <tr key={name}>
                    <td>
                      <b>{title}</b>
                      <br />
                      {last?.note ?? detail}
                    </td>
                    <td>
                      <Status value={last ? (last.passed ? "Passed" : "Failed") : "Not tested"} />
                    </td>
                    {manages && (
                      <td>
                        <Button
                          variant="secondary"
                          aria-label={"Test " + title.toLowerCase()}
                          disabled={busy}
                          onClick={() => test(name)}
                        >
                          Test
                        </Button>
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {step === "replace" && entry}
        {step === "remove" && (
          <>
            <p>
              Disconnect this account? The key is deleted here at once. New runs go back to the default
              registry, and approved requests that haven't reached that step wait. What was uploaded stays
              in W&B.
            </p>
            <div className="actions">
              <Button disabled={busy} onClick={disconnect}>
                Disconnect
              </Button>
              <Button variant="secondary" onClick={() => show("")}>
                Keep it
              </Button>
            </div>
          </>
        )}
        {step === "choose" && places && (
          <form className="stack" onSubmit={pick}>
            <label>
              Team or account
              <select className="field" disabled={busy} value={places.entity} onChange={(e) => find(e.target.value)}>
                {places.entities.map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </label>
            {places.projects.length ? (
              <>
                <label>
                  Project
                  <select className="field" value={project} onChange={(e) => setProject(e.target.value)}>
                    {places.projects.map((p) => (
                      <option key={p.name}>{p.name}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Registry collection
                  <select className="field" value={target} onChange={(e) => setTarget(e.target.value)}>
                    <option value="">None, keep the model in the project</option>
                    {collections.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </label>
                {!places.team && <p>Registries are only for teams in an organization.</p>}
              </>
            ) : (
              <p>There is no project here that this key can write to. Create one in W&B, then look again.</p>
            )}
            <div className="actions">
              {places.projects.length ? (
                <Button type="submit" disabled={busy}>
                  Check who can see it
                </Button>
              ) : (
                <Button disabled={busy} onClick={() => find(places.entity)}>
                  Look again
                </Button>
              )}
              <Button variant="secondary" onClick={() => show("")}>
                Cancel
              </Button>
            </div>
          </form>
        )}
        {step === "approve" && look && (
          <div className="stack">
            <p>
              This is who can see {look.place.entity}/{look.place.project}
              {look.place.registry && ` and ${look.place.registry}/${look.place.collection}`} right now. If it
              changes in W&B, uploads and runs stop until an owner approves it again.
            </p>
            <Seen place={look.place} audience={look.audience} />
            <div className="actions">
              <Button disabled={busy} onClick={approve}>
                Approve this place
              </Button>
              <Button variant="secondary" onClick={() => show("")}>
                Cancel
              </Button>
            </div>
          </div>
        )}
        {notice && <p role="status">{notice}</p>}
      </div>
    </section>
  );
}
