import { Button, Status } from "./controls";
import { AppShell, useShell } from "./shell";

export type PipelineNode = {
  id: string;
  title: string;
  owner: string;
  status: string;
  description: string;
  why: string;
};

export function Flow({ nodes }: { nodes: PipelineNode[] }) {
  const shell = useShell();
  return (
    <AppShell
      actions={
        <>
          <span>{shell.progress}</span>
          <Button onClick={shell.review}>
            {shell.finished ? "View approval" : "Review approvals"}
          </Button>
        </>
      }
    >
      <ol className="pipeline">
        {nodes.map((node) => (
          <li key={node.id}>
            <button className="card" onClick={() => shell.step(node.id)}>
              <b>{node.title}</b>
              <span>{node.why}</span>
              <small>
                {node.description} · {node.owner}
              </small>
              <Status value={node.status} />
            </button>
          </li>
        ))}
      </ol>
    </AppShell>
  );
}
