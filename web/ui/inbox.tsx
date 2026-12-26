import { useState } from "react";
import { Button, TextField } from "./controls";
import { AppShell } from "./shell";

type Entry = {
  id: string;
  question: string;
  context: string;
  options?: { id: string; title: string; summary: string; pros: string[]; cons: string[] }[];
  facts?: { label: string; value: string }[];
};
type Task = { goal: string; steps: { label: string; done: boolean }[] };
export type Answer = "decline" | { option?: string; text?: string };

export function Inbox({
  items,
  task,
  onDecide,
}: {
  items: Entry[];
  task: Task;
  onDecide: (answer: Answer) => void;
}) {
  const [text, setText] = useState("");
  return (
    <AppShell>
      {items.length === 0 && <p>Nothing needs your answer.</p>}
      {items.map((entry) => (
        <article className="panel" key={entry.id}>
          <h2>{entry.question}</h2>
          <p>{entry.context}</p>
          {entry.options && (
            <>
              <div className="cards">
                {entry.options.map((option) => (
                  <button
                    key={option.id}
                    className="card"
                    onClick={() => onDecide({ option: option.id })}
                  >
                    <b>{option.title}</b>
                    <span>{option.summary}</span>
                    <small>
                      {[...option.pros, ...option.cons].join(" · ")}
                    </small>
                  </button>
                ))}
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (text.trim()) onDecide({ text: text.trim() });
                }}
              >
                <TextField
                  aria-label="Your own answer"
                  placeholder="Or describe the goal in your own words"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                />
                <Button type="submit" variant="secondary">
                  Send
                </Button>
              </form>
            </>
          )}
          {entry.facts && (
            <>
              <dl>
                {entry.facts.map((fact) => (
                  <div key={fact.label}>
                    <dt>{fact.label}</dt>
                    <dd>{fact.value}</dd>
                  </div>
                ))}
              </dl>
              <div className="actions">
                <Button onClick={() => onDecide({})}>Review</Button>
                <Button variant="secondary" onClick={() => onDecide("decline")}>
                  Decline
                </Button>
              </div>
            </>
          )}
        </article>
      ))}
      <article className="panel">
        <h2>Progress</h2>
        <p>{task.goal}</p>
        <ul className="checks">
          {task.steps.map((step) => (
            <li key={step.label}>
              {step.done ? "✓" : "○"} {step.label}
            </li>
          ))}
        </ul>
      </article>
    </AppShell>
  );
}
