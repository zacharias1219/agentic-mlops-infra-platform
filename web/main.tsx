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
  runs_platform: boolean;
  can_share_ai: boolean;
  workspaces: Membership[];
};

/** Bind calls to one workspace, so an open tab never acts on another one. */
export function client(workspace?: string): Api {
  return async (path, body) => {
    const headers: Record<string, string> = {};
    if (workspace) headers["X-Workspace"] = workspace;
    const file = body instanceof Blob; // A file is sent as it is.
    if (body !== undefined && !file) headers["Content-Type"] = "application/json";
    const r = await fetch("/api/" + path, {
      method: body === undefined ? "GET" : "POST",
      headers,
      body: file ? body : body === undefined ? undefined : JSON.stringify(body),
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
// The part after # is never sent to a server, so these tokens stay out of its logs.
const fromLink = (name: string) =>
  new URLSearchParams(location.hash.slice(1)).get(name);
const forget = () => history.replaceState(null, "", location.pathname);

function App() {
  const [me, setMe] = useState<Me | null>(),
    [current, choose] = useState<string>(),
    [token, setToken] = useState(() => fromLink("invite")),
    [resetting, setResetting] = useState(() => fromLink("reset")),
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
    const onHash = () => {
      setToken(fromLink("invite"));
      setResetting(fromLink("reset"));
    };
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
    setName("");
  }
  async function accept(path: string, body: object) {
    const { workspace } = await api(path, body);
    forget();
    setToken(null);
    localStorage.setItem("workspace", workspace);
    return workspace as string;
  }
  if (me === undefined) return null;
  if (resetting)
    return (
      <form
        onSubmit={(e) =>
          submit(e, async () => {
            const { user } = await api("reset", { token: resetting, password });
            await api("login", { name: user, password });
            setPassword("");
            forget();
            setResetting(null);
            await load();
          })
        }
      >
        <small>PASSWORD RESET</small>
        <h1>Choose a new password</h1>
        <TextField
          aria-label="New password"
          autoComplete="new-password"
          required
          minLength={12}
          type="password"
          placeholder="Password, 12 characters or more"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <Button type="submit">Save and sign in</Button>
        <Button
          variant="ghost"
          onClick={() => {
            forget();
            setResetting(null);
            say("");
          }}
        >
          Cancel
        </Button>
        <p role="status">{status}</p>
      </form>
    );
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
        <small>
          If you set up this platform, your username is owner. Forgot your password?
          Ask the person who runs the platform for a reset link.
        </small>
      )}
      <p role="status">{status}</p>
    </form>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
