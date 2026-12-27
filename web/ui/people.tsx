import { useState } from "react";
import { Button, TextField } from "./controls";
import { AppShell } from "./shell";

export type Role = "owner" | "member" | "viewer";
export type Person = { name: string; role: Role };
export type Invite = { id: string; role: Role; author: string; expires: string };
const roles: [Role, string][] = [
  ["owner", "Owner · also manages people"],
  ["member", "Member · can request and approve runs"],
  ["viewer", "Viewer · can only look"],
];

function RoleSelect({
  value,
  label,
  onChange,
}: {
  value: Role;
  label: string;
  onChange: (role: Role) => void;
}) {
  return (
    <select
      className="field"
      aria-label={label}
      value={value}
      onChange={(e) => onChange(e.target.value as Role)}
    >
      {roles.map(([role, text]) => (
        <option key={role} value={role}>
          {text}
        </option>
      ))}
    </select>
  );
}

function OneTimeLink({ label, value }: { label: string; value: string }) {
  return (
    <p>
      <input
        className="field"
        aria-label={label}
        readOnly
        value={value}
        onFocus={(e) => e.target.select()}
      />
      <small>Copy it now. It isn't shown again.</small>
    </p>
  );
}

export function People({
  people,
  me,
  manages,
  link,
  invites,
  resets,
  resetLink,
  onRole,
  onInvite,
  onCancel,
  onReset,
}: {
  people: Person[];
  me: string;
  manages: boolean;
  link?: string;
  invites: Invite[];
  resets: boolean;
  resetLink?: string;
  onRole: (name: string, role: Role | null) => void;
  onInvite: (role: Role) => void;
  onCancel: (id: string) => void;
  onReset: (name: string) => void;
}) {
  const [role, setRole] = useState<Role>("member"),
    [name, setName] = useState("");
  return (
    <AppShell>
      <p>Only these people can see this workspace's requests, results and spending.</p>
      <section className="panel">
        <table>
          <thead>
            <tr>
              <th>Person</th>
              <th>Role</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {people.map((p) => (
              <tr key={p.name}>
                <td>
                  {p.name}
                  {p.name === me && " (you)"}
                </td>
                <td>
                  {manages ? (
                    <RoleSelect
                      label={"Role of " + p.name}
                      value={p.role}
                      onChange={(r) => onRole(p.name, r)}
                    />
                  ) : (
                    roles.find(([r]) => r === p.role)![1]
                  )}
                </td>
                <td>
                  {(manages || p.name === me) && (
                    <Button variant="ghost" onClick={() => onRole(p.name, null)}>
                      {p.name === me ? "Leave" : "Remove"}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {manages && (
        <section className="panel">
          <h2>Invite someone</h2>
          <p>The link works once, for 7 days. They choose their own username and password.</p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              onInvite(role);
            }}
          >
            <RoleSelect label="Role for the new person" value={role} onChange={setRole} />
            <Button type="submit">Create invite link</Button>
          </form>
          {link && <OneTimeLink label="Invite link" value={link} />}
          {invites.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>Open invites</th>
                  <th>Works until</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {invites.map((i) => (
                  <tr key={i.id}>
                    <td>
                      {roles.find(([r]) => r === i.role)![1].split(" · ")[0]}, from{" "}
                      {i.author}
                    </td>
                    <td>{new Date(i.expires).toLocaleString()}</td>
                    <td>
                      <Button variant="ghost" onClick={() => onCancel(i.id)}>
                        Cancel invite
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
      {resets && (
        <section className="panel">
          <h2>Someone forgot their password?</h2>
          <p>
            Only you can do this, for anyone on the platform. Send them the link. It
            works once, for 24 hours. Their old password works until they use it.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              onReset(name.trim().toLowerCase());
            }}
          >
            <TextField
              aria-label="Username to reset"
              placeholder="Their username"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <Button type="submit">Create reset link</Button>
          </form>
          {resetLink && <OneTimeLink label="Reset link" value={resetLink} />}
        </section>
      )}
    </AppShell>
  );
}
