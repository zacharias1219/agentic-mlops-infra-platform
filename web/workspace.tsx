import { useState, useEffect, useRef, ReactNode } from "react";
import {
  PencilEdit02Icon,
  Plug01Icon,
  Message01Icon,
  WorkflowSquare01Icon,
  AiBrain01Icon,
  CheckmarkBadge01Icon,
  Analytics01Icon,
  UserGroupIcon,
  Database01Icon,
} from "@hugeicons/core-free-icons";
import {
  Home,
  Connect,
  Data,
  Inbox,
  Flow,
  Agents,
  Evals,
  Monitor,
  People,
  AppShell,
  Shell,
  WandbAccount,
  type ShellState,
} from "./screens";
import { Button, TextField } from "./ui/controls";
import type { Check } from "./ui/evals";
import type { DataSource } from "./ui/integrations";
import { activity } from "./activity";
import type { Invite, Person, Role } from "./ui/people";
import { client, type Me, type Membership } from "./main";

const pages = [
  "New request",
  "Integrations",
  "Clarifications",
  "Pipeline",
  "Agent activity",
  "Experiments",
  "Monitoring",
  "People",
  "Data",
];
const nav = [
  PencilEdit02Icon,
  Plug01Icon,
  Message01Icon,
  WorkflowSquare01Icon,
  AiBrain01Icon,
  CheckmarkBadge01Icon,
  Analytics01Icon,
  UserGroupIcon,
  Database01Icon,
].map((icon, i) => ({ icon, label: pages[i] }));
const goal = "Predict which subscribers will cancel in the next 30 days.";
const percent = (v: number) => (v == null ? "—" : +(100 * v).toFixed(1) + "%");
const titles: Record<string, string> = {
  Prepare: "Prepare features",
  Version: "Version data",
  Experiment: "Train",
  "Detect change": "Check drift",
  Retrain: "Retrain and compare",
};
function Detail({ value }: { value: any }) {
  return <pre>{JSON.stringify(value, null, 2)}</pre>;
}

function NewWorkspace({
  canShare,
  onCreate,
}: {
  canShare: boolean;
  onCreate: (name: string, share: boolean) => void;
}) {
  const [name, setName] = useState(""),
    [share, setShare] = useState(false);
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onCreate(name, share);
      }}
    >
      <h2>New workspace</h2>
      <p>It starts empty, with the sample data. Only people you invite can see it.</p>
      <TextField
        aria-label="Workspace name"
        placeholder="Name"
        required
        maxLength={60}
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      {canShare && (
        <p>
          <label>
            <input
              type="checkbox"
              checked={share}
              onChange={(e) => setShare(e.target.checked)}
            />{" "}
            Let it use the AI key from .env, up to $1. Everyone who can approve runs
            there can spend it.
          </label>
        </p>
      )}
      <Button type="submit">Create workspace</Button>
    </form>
  );
}

function Account({
  user,
  onSave,
}: {
  user: string;
  onSave: (current: string, password: string) => void;
}) {
  const [current, setCurrent] = useState(""),
    [password, setPassword] = useState("");
  if (user === "owner")
    return (
      <>
        <h2>Your account</h2>
        <p>
          To change your password, set OWNER_PASSWORD in the .env file and start the
          platform again. That also signs you out everywhere.
        </p>
      </>
    );
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSave(current, password);
      }}
    >
      <h2>Change your password</h2>
      <TextField
        aria-label="Current password"
        autoComplete="current-password"
        placeholder="Current password"
        type="password"
        required
        value={current}
        onChange={(e) => setCurrent(e.target.value)}
      />
      <TextField
        aria-label="New password"
        autoComplete="new-password"
        placeholder="New password, 12 characters or more"
        type="password"
        minLength={12}
        required
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      <p>This signs you out on your other devices.</p>
      <Button type="submit">Change password</Button>
    </form>
  );
}

export function Workspace({
  me,
  workspace,
  onOpen,
  onReload,
}: {
  me: Me;
  workspace: Membership;
  onOpen: (id: string) => void;
  onReload: (open?: string) => Promise<void>;
}) {
  const [api] = useState(() => client(workspace.id));
  const storageKey = "request:" + workspace.id;
  const [people, setPeople] = useState<Person[]>([]),
    [invites, setInvites] = useState<Invite[]>([]),
    [link, setLink] = useState<string>(),
    [resetLink, setResetLink] = useState<string>();
  const manages = workspace.role === "owner";
  const readOnly = workspace.role === "viewer";
  async function loadPeople() {
    setPeople(await api("members"));
    if (manages) setInvites(await api("invites"));
  }
  const [page, setPage] = useState(0),
    [item, set] = useState<any>(),
    [ids, list] = useState<string[]>([]);
  const [report, measure] = useState<any>({}),
    [connection, connect] = useState<any>(),
    [notice, say] = useState("");
  const [providers, provide] = useState<any>(),
    [sources, setSources] = useState<DataSource[]>([]);
  const [panel, setPanel] = useState<ReactNode>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const id = item?.id,
    plan = item?.plan,
    ops = item?.operations || {},
    last = item?.events.at(-1);
  const tool = (name: string) =>
    plan?.steps?.find((s: any) => s.name === name)?.tool;
  const result = (name: string) => ops[name]?.receipt?.result;
  const done = Object.values(ops).filter(
      (o: any) => o.status === "done",
    ).length,
    finished = done === 12;
  const paused = last?.paused || last?.receipt?.status === "unknown";
  const version = result("Register")?.version.split(":").at(-1) ?? "Local";
  const active = !!item?.approval && !finished && !paused;
  // Count what the person asked for, so that a slow answer doesn't move them again.
  const moves = useRef(0),
    picks = useRef(0);
  function go(n: number) {
    moves.current++;
    setPage(n);
  }
  function open(content: ReactNode) {
    moves.current++;
    setPanel(content);
  }
  function close() {
    setPanel(null);
  }
  useEffect(() => {
    if (panel) dialog.current?.showModal();
    else dialog.current?.close();
  }, [panel]);
  async function act(fn: () => Promise<void>, msg = "") {
    say(msg);
    try {
      await fn();
      say("");
    } catch (e) {
      say(e instanceof Error ? e.message : String(e));
    }
  }
  function navigate(label: string) {
    const n = pages.indexOf(label);
    if (n >= 0) {
      close();
      go(n);
    } else if (label === "Tasks") go(3);
  }
  /** Show a request once it loads. Whatever the person did meanwhile wins. */
  async function choose(load: () => Promise<any>, since = moves.current) {
    const pick = ++picks.current;
    const r = await load();
    if (pick !== picks.current) return;
    set(r);
    measure({});
    localStorage.setItem(storageKey, r.id);
    if (since === moves.current) navigate(pages[r.plan.question ? 2 : 3]);
  }
  const select = (k: string, since?: number) =>
    choose(() => api("requests/" + k), since);
  useEffect(() => {
    act(async () => {
      provide(await api("providers"));
      setSources(await api("sources"));
      const keys: string[] = await api("requests");
      // Keep a request that was sent while this list was loading.
      list((known) => [...new Set([...known, ...keys])]);
      const k = localStorage.getItem(storageKey);
      if (k && keys.includes(k) && !picks.current) await select(k, 0);
    });
  }, []);
  useEffect(() => {
    if (!active) return;
    let ok = true;
    const timer = setInterval(
      () =>
        api("requests/" + id)
          .then((r) => {
            if (ok) set(r);
          })
          .catch(() => say("Connection interrupted. Refresh to reconcile.")),
      2000,
    );
    return () => {
      ok = false;
      clearInterval(timer);
    };
  }, [id, active]);
  useEffect(() => {
    if (!id || !result("Evaluate") || ![5, 6].includes(page)) return;
    let ok = true;
    act(async () => {
      const data = await api("requests/" + id + "/report");
      if (ok) measure(data);
    }, "Checking the saved results…");
    return () => {
      ok = false;
    };
  }, [id, page, done]);
  useEffect(() => {
    if (page !== 7) return;
    act(loadPeople);
    // Someone may join through an invite while this page is open.
    const timer = setInterval(() => loadPeople().catch(() => {}), 5000);
    return () => clearInterval(timer);
  }, [page]);
  function changeRole(name: string, role: Role | null) {
    act(async () => {
      await api("members", { name, role });
      if (name === me.user) await onReload();
      if (name !== me.user || role) await loadPeople();
    });
  }
  const invite = (role: Role) =>
    act(async () => {
      const { token } = await api("invites", { role });
      setLink(location.origin + "/#invite=" + token);
      await loadPeople();
    });
  const cancelInvite = (id: string) =>
    act(async () => {
      await api("invites/cancel", { id });
      setLink(undefined);
      await loadPeople();
    });
  const offerReset = (name: string) =>
    act(async () => {
      setResetLink(undefined);
      const { token } = await api("resets", { name });
      setResetLink(location.origin + "/#reset=" + token);
    });
  async function loadProviders() {
    connect(undefined); // The last check was of the earlier registry.
    provide(await api("providers"));
  }
  const chooseSource = (id: string) =>
    act(async () => {
      setSources(await api("sources", { id }));
      connect(undefined); // The last check was of the other source.
      provide(await api("providers"));
    }, "Switching the data source…");
  const account = () =>
    open(
      <Account
        user={me.user}
        onSave={(current, password) =>
          act(async () => {
            await api("password", { current, password });
            close();
          })
        }
      />,
    );
  const create = () =>
    open(
      <NewWorkspace
        canShare={me.can_share_ai}
        onCreate={(name, share_ai) =>
          act(async () => {
            const made = await api("workspaces", { name, share_ai });
            localStorage.setItem("workspace", made.id);
            await onReload(made.id);
          })
        }
      />,
    );
  const submit = (text: string) =>
    act(async () => {
      await choose(async () => {
        const r = await api("requests", { goal: text });
        list((known) => [r.id, ...known]);
        return r;
      });
    }, "Reading the request…");
  function send(text: string) {
    const shortcuts: Record<string, number> = {
      "Connect data": 1,
      "Review pipeline": 3,
      "Compare models": 5,
      "View monitoring": 6,
      "Watch agents": 4,
      "Choose tools": 1,
    };
    if (text in shortcuts) go(shortcuts[text]);
    else submit(text === "Predict churn" ? goal : text);
  }
  function permission(revoke = false) {
    act(async () => {
      set(
        await api("requests/" + id, {
          consent: true,
          digest: item.digest,
          revoke,
        }),
      );
      close();
      go(3);
    });
  }
  const review = () => {
    if (!id || plan.question) {
      go(id ? 2 : 0);
      return;
    }
    open(
      <>
        <h2>Review approvals</h2>
        <p>
          Request {id.slice(0, 8)} · {done}/12 verified
        </p>
        <p>
          Read 9,000 synthetic subscriptions (source: {tool("Ingest")}). Compare
          two classifiers locally, check the pinned model (registry:{" "}
          {tool("Register")}) and private MLflow service, and compare one
          retrained candidate.
        </p>
        <p>
          Demo only · 150 contacts per 1,000. Estimated benefit 10 units per
          cancellation caught and cost 2 per contact.{" "}
          {providers?.model === "offline-rules"
            ? "Fixed rules decide each step. No AI model is called."
            : `${providers?.model} calls count toward this workspace's limit: $${providers?.spent.toFixed(2)} of $${providers?.budget} used.`}{" "}
          No publication or promotion.
        </p>
        {paused && (
          <p>
            Paused ·{" "}
            {last.paused === "RateLimitError"
              ? "The AI provider's request limit is used up. Resume later."
              : last.paused || last.receipt?.error || "Unknown outcome"}
          </p>
        )}
        <footer>
          {readOnly && <p>Only members and owners can approve or stop runs.</p>}
          {!readOnly && !finished && !active && (
            <Button onClick={() => permission()}>
              {item.approval ? "Resume checks" : "Approve and run"}
            </Button>
          )}
          {!readOnly && active && (
            <Button onClick={() => permission(true)}>Revoke permission</Button>
          )}
          {finished && (
            <Button onClick={() => navigate("Experiments")}>
              View experiments
            </Button>
          )}
          <Button variant="secondary" onClick={() => navigate("New request")}>
            Revise goal
          </Button>
        </footer>
      </>,
    );
  };
  function inspect(name: string) {
    open(
      <>
        <h2>{name}</h2>
        <p>
          Read the schema and up to five rows from rehearsal.subscriptions in{" "}
          {providers?.source}. Check {providers?.registry} separately. Nothing is
          created or uploaded.
        </p>
        {connection && <Detail value={connection} />}
        <Button
          onClick={() =>
            act(async () => {
              const r = await api("connect", {
                table: "rehearsal.subscriptions",
                consent: true,
              });
              connect(r);
              open(
                <>
                  <h2>Connection checks</h2>
                  <Detail value={r} />
                </>,
              );
            }, "Checking connections…")
          }
        >
          Allow sample and check connections
        </Button>
      </>,
    );
  }
  const nodes = (plan?.steps || []).map((s: any, i: number) => {
    const state = ops[s.name]?.status;
    const role =
      item.events.findLast(
        (e: any) =>
          e.step === s.name && e.phase === "route" && e.choice !== "invalid",
      )?.choice || s.role;
    return {
      id: s.name,
      title: i + 1 + ". " + (titles[s.name] || s.name),
      owner: role + " agent",
      status:
        state === "done"
          ? "Done"
          : state === "pending"
            ? "Running"
            : state === "unknown"
              ? "Unknown"
              : last.step === s.name && paused
                ? "Paused"
                : "Planned",
      description:
        s.tool +
        " · " +
        (s.name === "Ingest"
          ? "9,000 rows"
          : s.name === "Serve"
            ? "Private API"
            : s.name === "Version"
              ? "Dated splits"
              : s.trigger),
      why: s.result,
    };
  });
  function step(name: string) {
    const s = plan.steps.find((x: any) => x.name === name);
    if (!s) return;
    const logs = item.events.filter((e: any) => e.step === name);
    const lineage = result(name)?.lineage;
    open(
      <>
        <h2>
          {name} · {s.tool}
        </h2>
        <p>
          {s.trigger} · {s.result}
        </p>
        <p>
          Input ·{" "}
          {s.trigger === "On approval"
            ? plan.source
            : s.trigger.replace("After ", "")}{" "}
          · Model usage $
          {(
            logs.reduce((a: number, e: any) => a + (e.cost || 0), 0) / 1e6
          ).toFixed(5)}
        </p>
        {lineage && (
          <p>
            {lineage.rows.toLocaleString()} rows read from {lineage.label} · {new Date(lineage.read_at).toLocaleString()}
          </p>
        )}
        {logs.map((e: any, i: number) => (
          <details key={i}>
            <summary>
              {e.at.slice(11, 19)} · {e.phase || e.role || "Tool"} ·{" "}
              {e.choice ||
                e.receipt?.status ||
                e.paused ||
                e.permission ||
                "Attempt"}
            </summary>
            <Detail value={e} />
          </details>
        ))}
        <footer>
          <Button onClick={() => navigate("Agent activity")}>
            View agent activity
          </Button>
        </footer>
      </>,
    );
  }
  const shell: ShellState = {
    nav: [nav[0], nav[1], nav[8], nav[7]],
    groups: [{ label: "Customer churn · Synthetic", items: nav.slice(2, 7) }],
    active: pages[page],
    workspace: workspace.id,
    workspaces: me.workspaces,
    onWorkspace: onOpen,
    onCreate: create,
    onAccount: account,
    workspaceMeta:
      workspace.role === "viewer"
        ? "You can look, not change"
        : "Private · You are " + (workspace.role === "owner" ? "an owner" : "a member"),
    user: me.user,
    onNavigate: navigate,
    logout: () => act(async () => {
      await api("logout", {});
      location.reload();
    }),
    send,
    step,
    review,
    inspect,
    finished,
    runStatus: finished
      ? "Done"
      : active
        ? "Live"
        : paused
          ? "Paused"
          : "Awaiting approval",
    progress: finished
      ? "12 verified steps"
      : active
        ? done + "/12 verified"
        : "12 proposed steps",
    requests: ids.map((k) => ({
      id: k,
      label: k.slice(0, 8),
      checked: k === id,
      onSelect: () => act(() => select(k)),
    })),
  };
  function render() {
    if (page === 0) return <Home title="What would you like to predict?" />;
    if (page === 1) {
      const sections = [
        {
          label: "Data versions",
          items: [
            {
              name: "DVC",
              description: "Freeze the exact data behind each model.",
              connected: true,
            },
          ],
        },
        {
          label: "Models",
          items: [
            {
              name: providers?.registry ?? "Model registry",
              description: "Keep registered model versions.",
              connected: connection?.tracking?.login === true || !!result("Register"),
            },
            {
              name: "MLflow",
              description: "Serve the pinned candidate privately.",
              connected: true,
            },
            {
              name: "Evidently",
              description: "Compare new inputs with the training period.",
              connected: true,
            },
            {
              name: providers?.model ?? "Agent model",
              description:
                providers?.model === "offline-rules"
                  ? "Fixed rules, no AI. This workspace has no AI key."
                  : `Plans the steps and reviews each one. $${providers?.spent.toFixed(2)} of $${providers?.budget} used.`,
              connected: !!providers,
            },
          ],
        },
      ];
      return (
        <Connect
          sources={sources}
          onChoose={manages ? chooseSource : undefined}
          sections={sections}
        >
          <WandbAccount api={api} manages={manages} onChange={loadProviders} />
        </Connect>
      );
    }
    if (page === 8)
      return (
        <Data
          key={sources.find((s) => s.current)?.id}
          api={api}
          readOnly={readOnly}
          manages={manages}
        />
      );
    if (page === 7)
      return (
        <People
          people={people}
          me={me.user}
          manages={manages}
          link={link}
          invites={invites}
          resets={me.runs_platform}
          resetLink={resetLink}
          onCancel={cancelInvite}
          onReset={offerReset}
          onRole={changeRole}
          onInvite={invite}
        />
      );
    if (!id)
      return (
        <AppShell>
          <div className="message">
            Select a request to inspect its evidence.
            <Button onClick={() => go(0)}>New request</Button>
          </div>
        </AppShell>
      );
    if (page === 2 || plan.question) {
      const question = plan.question;
      const options = [
        {
          id: "cancel",
          title: "Subscription cancellation",
          summary: "Predict who will cancel a paid plan.",
          pros: ["Billing event"],
          cons: ["Excludes inactivity"],
        },
        {
          id: "idle",
          title: "30 days without activity",
          summary: "Predict who will stop using the product.",
          pros: ["Captures disengagement"],
          cons: ["Requires later activity records"],
        },
      ];
      const entry = {
        id: "review",
        question: question || "Review the training plan",
        context: question
          ? "Choose the event to predict over the next 30 days. Inactivity requires future usage records."
          : "Review the exact source, model allowance and local scope before starting.",
        options: question ? options : undefined,
        facts: question
          ? undefined
          : [
              {
                label: "Source",
                value: tool("Ingest") + " · 9,000 synthetic rows",
              },
              { label: "Scope", value: "Local checks only" },
            ],
      };
      return (
        <Inbox
          key={id}
          items={finished ? [] : [entry]}
          task={{
            goal,
            steps: [
              { label: "Confirm the target", done: !question },
              { label: "Review the plan", done: !!item.approval },
              { label: "Verify all steps", done: finished },
            ],
          }}
          onDecide={(answer) => {
            if (!question) {
              if (answer === "decline") permission(true);
              else review();
            } else if (answer !== "decline")
              submit(
                answer.text ||
                  (answer.option === "idle" ? "Predict 30-day inactivity" : goal),
              );
          }}
        />
      );
    }
    if (page === 3)
      return <Flow nodes={nodes} />;
    if (page === 4)
      return (
        <Agents
          {...activity(item, nodes, finished)}
          onRunControl={(action) =>
            action === "stop" ? permission(true) : review()
          }
        />
      );
    const scores = result("Experiment"),
      test = result("Evaluate"),
      health = result("Monitor"),
      change = result("Detect change");
    if (!report.models || (page === 6 && (!health || !report.by_plan)))
      return (
        <AppShell>
          <div className="message">
            Waiting for verified {pages[page].toLowerCase()} results.
            <Button onClick={() => go(3)}>Review pipeline</Button>
          </div>
        </AppShell>
      );
    const { baseline, challenger } = report.models;
    if (page === 5) {
      const cases = report.checks.map(
        ([input, ok]: [string, boolean], i: number) => ({
          id: "C–" + (i + 1),
          input,
          expected: "Pass",
          output: ok ? "Pass" : "Fail",
        }),
      );
      const stats = ["recall", "precision", "f1", "auc"].map((k, i) => {
        const diff = 100 * (challenger[k] - baseline[k]);
        return {
          label: ["Recall", "Precision", "F1 score", "ROC AUC"][i],
          value: percent(challenger[k]),
          good: diff >= 0,
          note: `${(diff > 0 ? "+" : "") + diff.toFixed(1)} pts vs baseline`,
        };
      });
      const lastRun = new Date(
        item.events.find((e: any) => e.step === "Evaluate" && e.receipt).at,
      ).toLocaleString();
      const summary =
        test.caught +
        " of " +
        (test.caught + test.missed) +
        " cancellations found · " +
        test.missed +
        " missed · " +
        test.false_alarms +
        " false alarms";
      const row = (name: string, m: any) => ({
        name,
        values: [m.cutoff, m.caught, m.missed, m.false_alarms, percent(m.f1)],
      });
      const recheck = () =>
        act(async () => {
          const r = await api("requests/" + id + "/report");
          measure(r);
          open(
            <>
              <h2>Validation checks</h2>
              {r.checks.map(([n, ok]: any) => (
                <p key={n}>
                  {ok ? "✓" : "×"} {n}
                </p>
              ))}
            </>,
          );
        }, "Rechecking frozen data…");
      const inspectCheck = (c: Check) =>
        open(
          <>
            <h2>{c.input}</h2>
            <p>
              Expected {c.expected} · Observed {c.output}
            </p>
            <Button onClick={() => step("Validate")}>Inspect validation</Button>
          </>,
        );
      return (
        <Evals
          title={"Churn " + version}
          lastRun={lastRun}
          summary={summary}
          stats={stats}
          models={[
            row("Baseline · logistic regression", baseline),
            row("Challenger · boosted trees", challenger),
          ]}
          cases={cases}
          onRun={recheck}
          onCheck={inspectCheck}
        >
          <p>
            Both models used the same five features and 1,000 held-out
            subscribers. Validation selected the {scores.winner.name} under the
            150-contact limit.{" "}
            <Button variant="ghost" onClick={() => step("Experiment")}>
              Compare all cutoffs
            </Button>
          </p>
        </Evals>
      );
    }
    const flagged = report.flagged,
      success = health.success,
      errors = health.errors;
    const stats = [
      ["Scrape availability", health.availability == null ? "—" : percent(health.availability)],
      ["Flagged later", change.outcomes.metrics.contacts],
      ["Input drift", percent(change.drift.share)],
      [
        "Error rate",
        success != null && errors != null && success + errors ? percent(errors / (success + errors)) : "—",
      ],
    ].map(([label, value]) => ({ label, value: String(value) }));
    const breakdown = [
      ["Successful requests", success],
      ["Failed requests", errors],
      ["Scrapes", health.samples],
      ["Known outcomes", change.outcomes.known],
      ["Unknown outcomes", change.outcomes.unknown],
      ["Later F1", percent(change.outcomes.metrics.f1)],
    ].map(([label, value]) => ({ label, value: String(value ?? "—") }));
    const drift = Object.entries<number>(change.drift.p_values).map(
      ([label, p]) => ({ label, p }),
    );
    const actions = (
      <>
        <Button variant="secondary" onClick={() => step("Monitor")}>
          Service details
        </Button>
        <Button
          onClick={() =>
            act(async () =>
              open(
                <>
                  <h2>Test prediction</h2>
                  <Detail
                    value={await api("predict", [
                      {
                        tenure: 30,
                        plan: "pro",
                        sessions_14d: 8,
                        support_30d: 0,
                        late_payment: 0,
                      },
                    ])}
                  />
                </>,
              ),
            )
          }
        >
          Test prediction
        </Button>
      </>
    );
    const batches = flagged.map(
      (_: any, i: number) =>
        "P" + (6 + Math.floor(i / 4)) + " · " + ((i % 4) + 1),
    );
    return (
      <Monitor
        actions={actions}
        stats={stats}
        details={breakdown}
        drift={drift}
        batches={batches}
        flagged={flagged}
        plans={Object.entries<number[]>(report.by_plan).map(
          ([label, values]) => ({ label, values }),
        )}
        latency={report.latency || []}
      >
        <p>
          Drift checks use p &lt; 0.05. F1 changed from {percent(test.f1)} to{" "}
          {percent(change.outcomes.metrics.f1)}.{" "}
          <Button variant="ghost" onClick={() => step("Retrain")}>
            Retraining · {result("Retrain")?.decision || "Pending"}
          </Button>
        </p>
      </Monitor>
    );
  }
  return (
    <Shell.Provider value={shell}>
      {render()}
      {notice && !panel && (
        <button className="notice" onClick={() => say("")}>
          {notice}
        </button>
      )}
      <dialog ref={dialog} onClose={close}>
        {panel}
        {notice && <p role="status">{notice}</p>}
        <footer>
          <Button variant="secondary" onClick={close}>
            Close
          </Button>
        </footer>
      </dialog>
    </Shell.Provider>
  );
}
