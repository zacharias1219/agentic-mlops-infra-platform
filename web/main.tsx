import { Workspace } from "./workspace";
import { createRoot } from "react-dom/client";
import { FormEvent, useEffect, useState } from "react";
import { Button, TextField } from "./ui/controls";
import type { Role } from "./ui/people";
import "./style.css";

export type Api = (path: string, body?: unknown) => Promise<any>;
export type Membership = { id: string; name: string; role: Role };
export type Me = {
  user: string;
  can_share_ai: boolean;
  workspaces: Membership[];
};

/** Bind calls to one workspace, so an open tab never acts on another one. */
export function client(workspace?: string): Api {
  return async (path, body) => {
    const headers: Record<string, string> = {};
    if (workspace) headers["X-Workspace"] = workspace;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const r = await fetch("/api/" + path, {
      method: body === undefined ? "GET" : "POST",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!r.ok) {
      const { detail } = await r.json().catch(() => ({}));
      throw Object.assign(
        Error(typeof detail === "string" ? detail : "Request denied"),
        { status: r.status },
      );
    }
    return r.json();
  };
}
const api = client();
// The part after # is never sent to a server, so the invite stays out of its logs.
const invite = () => new URLSearchParams(location.hash.slice(1)).get("invite");
const forget = () => history.replaceState(null, "", location.pathname);

function App() {
  const [me, setMe] = useState<Me | null>(),
    [current, choose] = useState<string>(),
    [token, setToken] = useState(invite),
    [joining, setJoining] = useState(true),
    [name, setName] = useState(""),
    [password, setPassword] = useState(""),
    [status, say] = useState("");
  async function load(open?: string) {
    const next: Me = await api("me");
    const saved = open ?? localStorage.getItem("workspace");
    setMe(next);
    choose((next.workspaces.find((w) => w.id === saved) ?? next.workspaces[0])?.id);
  }
  useEffect(() => {
    load().catch(() => setMe(null));
    const onHash = () => setToken(invite());
    addEventListener("hashchange", onHash);
    return () => removeEventListener("hashchange", onHash);
  }, []);
  function open(id: string) {
    localStorage.setItem("workspace", id);
    choose(id);
  }
  async function submit(e: FormEvent, work: () => Promise<void>) {
    e.preventDefault();
    say("");
    try {
      await work();
    } catch (error) {
      say(error instanceof Error ? error.message : String(error));
    }
  }
  async function signIn() {
    try {
      await api("login", { name: name.trim().toLowerCase(), password });
    } catch (error: any) {
      throw error.status === 401
        ? Error("Sign-in failed. Check the username and password.")
        : error;
    }
    setPassword("");
  }
  async function accept(path: string, body: object) {
    const { workspace } = await api(path, body);
    forget();
    setToken(null);
    localStorage.setItem("workspace", workspace);
    return workspace as string;
  }
  if (me === undefined) return null;
  if (me && token)
    return (
      <form onSubmit={(e) => submit(e, async () => load(await accept("join", { token })))}>
        <small>INVITE</small>
        <h1>Join a workspace</h1>
        <p>You are signed in as {me.user}.</p>
        <Button type="submit">Join</Button>
        <Button
          variant="ghost"
          onClick={() => {
            forget();
            setToken(null);
            say("");
          }}
        >
          Not now
        </Button>
        <p role="status">{status}</p>
      </form>
    );
  const workspace = me?.workspaces.find((w) => w.id === current);
  if (me && workspace)
    return (
      <Workspace
        key={workspace.id}
        me={me}
        workspace={workspace}
        onOpen={open}
        onReload={load}
      />
    );
  if (me)
    return (
      <form
        onSubmit={(e) =>
          submit(e, async () => {
            const made = await api("workspaces", { name });
            setName("");
            open(made.id);
            await load(made.id);
          })
        }
      >
        <small>{me.user}</small>
        <h1>Create a workspace</h1>
        <p>You are not in any workspace. Create one, or open an invite link.</p>
        <TextField
          aria-label="Workspace name"
          placeholder="Workspace name"
          required
          maxLength={60}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <Button type="submit">Create</Button>
        <Button
          variant="ghost"
          onClick={async () => {
            await api("logout", {});
            location.reload();
          }}
        >
          Log out
        </Button>
        <p role="status">{status}</p>
      </form>
    );
  const creating = !!token && joining;
  return (
    <form
      onSubmit={(e) =>
        submit(e, async () => {
          if (creating) await accept("register", { token, name, password });
          await signIn();
          await load();
        })
      }
    >
      <small>{token ? "INVITE" : "PRIVATE PLATFORM"}</small>
      <h1>{creating ? "Create your account" : "Sign in"}</h1>
      <TextField
        aria-label="Username"
        autoComplete="username"
        autoCapitalize="none"
        required
        placeholder="Username"
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <TextField
        aria-label="Password"
        autoComplete={creating ? "new-password" : "current-password"}
        required
        minLength={creating ? 12 : undefined}
        type="password"
        placeholder={creating ? "Password, 12 characters or more" : "Password"}
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      <Button type="submit">{creating ? "Create account and join" : "Sign in"}</Button>
      {token ? (
        <Button variant="ghost" onClick={() => setJoining(!joining)}>
          {creating ? "I already have an account" : "Create a new account"}
        </Button>
      ) : (
        <small>Set up this platform yourself? Your username is owner.</small>
      )}
      <p role="status">{status}</p>
    </form>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
