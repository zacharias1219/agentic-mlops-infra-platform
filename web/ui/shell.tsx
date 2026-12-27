import { createContext, ReactNode, useContext } from "react";
import { HugeiconsIcon } from "@hugeicons/react";
import { Button } from "./controls";

type NavItem = { icon: any; label: string };
export type ShellState = {
  nav: NavItem[];
  groups: { label: string; items: NavItem[] }[];
  active: string;
  workspace: string;
  workspaces: { id: string; name: string }[];
  onWorkspace: (id: string) => void;
  onCreate: () => void;
  onAccount: () => void;
  workspaceMeta: string;
  user: string;
  runStatus: string;
  progress: string;
  finished: boolean;
  requests: { id: string; label: string; checked: boolean; onSelect: () => void }[];
  onNavigate: (page: string) => void;
  logout: () => void;
  send: (text: string) => void;
  step: (name: string) => void;
  review: () => void;
  inspect: (name: string) => void;
};

export const Shell = createContext<ShellState>(null!);
export const useShell = () => useContext(Shell);

export function AppShell({
  title,
  actions,
  children,
}: {
  title?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const shell = useShell();
  const link = ({ icon, label }: NavItem) => (
    <button
      key={label}
      className="nav-link"
      aria-current={shell.active === label ? "page" : undefined}
      onClick={() => shell.onNavigate(label)}
    >
      <HugeiconsIcon icon={icon} size={18} />
      {label}
    </button>
  );
  return (
    <div className="shell">
      <nav aria-label="Main">
        <header>
          <select
            aria-label="Workspace"
            value={shell.workspace}
            onChange={(e) =>
              e.target.value ? shell.onWorkspace(e.target.value) : shell.onCreate()
            }
          >
            {shell.workspaces.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
            <option value="">New workspace…</option>
          </select>
          <small>{shell.workspaceMeta}</small>
        </header>
        {shell.nav.map(link)}
        {shell.groups.map((group) => (
          <section key={group.label}>
            <small>{group.label}</small>
            {group.items.map(link)}
          </section>
        ))}
        {shell.requests.length > 0 && (
          <label className="request-picker">
            <small>Request</small>
            <select
              value={shell.requests.find((r) => r.checked)?.id ?? ""}
              onChange={(e) =>
                shell.requests.find((r) => r.id === e.target.value)?.onSelect()
              }
            >
              <option value="" disabled>
                Choose a request
              </option>
              {shell.requests.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
        )}
        <footer>
          <Button variant="ghost" onClick={shell.onAccount}>
            {shell.user}
          </Button>
          <Button variant="ghost" onClick={shell.logout}>
            Log out
          </Button>
        </footer>
      </nav>
      <main>
        <header className="page-head">
          <h1>{title ?? shell.active}</h1>
          <div className="actions">{actions}</div>
        </header>
        {children}
      </main>
    </div>
  );
}
