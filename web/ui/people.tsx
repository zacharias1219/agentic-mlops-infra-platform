import { useState } from "react";
import { Button } from "./controls";
import { AppShell } from "./shell";

export type Role = "owner" | "member" | "viewer";
export type Person = { name: string; role: Role };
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

export function People({
  people,
  me,
  manages,
  link,
  onRole,
  onInvite,
}: {
  people: Person[];
  me: string;
  manages: boolean;
  link?: string;
  onRole: (name: string, role: Role | null) => void;
  onInvite: (role: Role) => void;
}) {
  const [role, setRole] = useState<Role>("member");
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
          {link && (
            <p>
              <input
                className="field"
                aria-label="Invite link"
                readOnly
                value={link}
                onFocus={(e) => e.target.select()}
              />
              <small>Copy it now. It isn't shown again.</small>
            </p>
          )}
        </section>
      )}
    </AppShell>
  );
}
