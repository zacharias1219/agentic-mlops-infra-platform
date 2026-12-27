import { useState } from "react";
import type { activity } from "../activity";
import { Button, Status } from "./controls";
import { AppShell, useShell } from "./shell";

const seconds = (ms?: number) => (ms == null ? "–" : (ms / 1000).toFixed(1) + " s");
const label = (state: string) => state[0].toUpperCase() + state.slice(1);

export function Agents({
  agents,
  spans,
  events,
  elapsed,
  live,
  runId,
  onRunControl,
}: ReturnType<typeof activity> & { onRunControl: (action: "stop" | "resume") => void }) {
  const shell = useShell();
  const [selected, select] = useState("root");
  const agent = agents.find((a) => a.id === selected) ?? agents[0];
  const depth = (id?: string): number =>
    id ? 1 + depth(agents.find((a) => a.id === id)?.parent) : 0;
  return (
    <AppShell
      actions={
        <>
          <span>
            Run {runId} · {shell.runStatus}
          </span>
          {shell.finished ? (
            <Button onClick={() => shell.onNavigate("Experiments")}>View experiments</Button>
          ) : (
            <Button onClick={() => onRunControl(live ? "stop" : "resume")}>
              {live ? "Stop" : "Review and run"}
            </Button>
          )}
        </>
      }
    >
      <div className="split">
        <ul className="tree" aria-label="Agents">
          {agents.map((a) => (
            <li key={a.id} style={{ paddingLeft: 16 * depth(a.parent) }}>
              <button aria-pressed={a.id === agent.id} onClick={() => select(a.id)}>
                <span>{a.name}</span>
                <Status value={label(a.status)} />
              </button>
            </li>
          ))}
        </ul>
        <article className="panel">
          <h2>{agent.name}</h2>
          <p>{agent.task}</p>
          <dl>
            <div>
              <dt>Model</dt>
              <dd>{agent.model}</dd>
            </div>
            <div>
              <dt>Cost</dt>
              <dd>{agent.cost == null ? "–" : "$" + agent.cost.toFixed(5)}</dd>
            </div>
            <div>
              <dt>Tokens in / out</dt>
              <dd>
                {agent.tokensIn ?? "–"} / {agent.tokensOut ?? "–"}
              </dd>
            </div>
            <div>
              <dt>Active</dt>
              <dd>
                {seconds(agent.start)} to {seconds(agent.end)}
              </dd>
            </div>
          </dl>
          {agent.tasks.map((task, i) => (
            <details key={i}>
              <summary>
                {task.task} {task.status === "failed" && <Status value="Failed" />}
              </summary>
              <pre>{task.result}</pre>
            </details>
          ))}
        </article>
      </div>
      <h2>Trace · {seconds(elapsed)}</h2>
      <div className="trace">
        {spans.map((span) => (
          <div key={span.id} title={span.detail}>
            <span>{span.name}</span>
            <i>
              <b
                data-kind={span.kind}
                style={{
                  left: (100 * (span.start ?? 0)) / elapsed + "%",
                  width:
                    Math.max(
                      0.4,
                      (100 * ((span.end ?? elapsed) - (span.start ?? 0))) / elapsed,
                    ) + "%",
                }}
              />
            </i>
            <small>{seconds((span.end ?? elapsed) - (span.start ?? 0))}</small>
          </div>
        ))}
      </div>
      <details>
        <summary>Event log · {events.length} events</summary>
        <ul>
          {events.map((event) => (
            <li key={event.id}>
              {seconds(event.at)} · {event.agent} · {event.text}
            </li>
          ))}
        </ul>
      </details>
    </AppShell>
  );
}
