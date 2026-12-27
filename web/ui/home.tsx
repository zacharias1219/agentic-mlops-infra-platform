import { useState } from "react";
import { Button, TextField } from "./controls";
import { AppShell, useShell } from "./shell";

export function Home({ title }: { title: string }) {
  const shell = useShell();
  const [text, setText] = useState("");
  return (
    <AppShell>
      <div className="home">
        <h2>{title}</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) shell.send(text.trim());
          }}
        >
          <TextField
            aria-label="Prediction goal"
            maxLength={500}
            placeholder="Predict which subscribers will cancel in the next 30 days"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <Button type="submit">Send</Button>
        </form>
        <div className="actions">
          {["Predict churn", "Connect data", "Review pipeline", "View monitoring"].map(
            (label) => (
              <Button key={label} variant="secondary" onClick={() => shell.send(label)}>
                {label}
              </Button>
            ),
          )}
        </div>
      </div>
    </AppShell>
  );
}
