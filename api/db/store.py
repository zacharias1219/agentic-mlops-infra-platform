import hashlib
import json
import uuid
from psycopg.types.json import Jsonb
from api.db.connection import db

MAIN = "main"  # The first workspace. It holds everything made before workspaces existed.


def init():
    """Create the tables, or add accounts and workspaces to a database from before them."""
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(483046)")
        c.execute("""
        CREATE TABLE IF NOT EXISTS accounts(name text PRIMARY KEY, verifier bytea NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(
          token_hash text PRIMARY KEY, account text NOT NULL REFERENCES accounts, expires timestamptz NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts(name text NOT NULL, at timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS resets(
          token_hash text PRIMARY KEY, account text NOT NULL REFERENCES accounts, expires timestamptz NOT NULL);
        CREATE TABLE IF NOT EXISTS workspaces(
          id text PRIMARY KEY, name text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
          budget bigint NOT NULL DEFAULT 5000000);
        CREATE TABLE IF NOT EXISTS members(
          workspace text REFERENCES workspaces, account text REFERENCES accounts,
          role text NOT NULL CHECK (role IN ('owner','member','viewer')), PRIMARY KEY(workspace, account));
        CREATE TABLE IF NOT EXISTS invites(
          token_hash text PRIMARY KEY, workspace text NOT NULL REFERENCES workspaces, role text NOT NULL,
          author text NOT NULL REFERENCES accounts, expires timestamptz NOT NULL);
        CREATE TABLE IF NOT EXISTS connections(
          workspace text REFERENCES workspaces, kind text CHECK (kind IN ('source','registry','model')),
          provider text NOT NULL CHECK (provider IN ('environment','built-in','file','wandb')), PRIMARY KEY(workspace, kind));
        -- Logins entered in the app. Encrypted by api/vault.py.
        CREATE TABLE IF NOT EXISTS credentials(
          workspace text REFERENCES workspaces, provider text, secret bytea NOT NULL, settings jsonb NOT NULL,
          author text NOT NULL REFERENCES accounts, at timestamptz NOT NULL DEFAULT clock_timestamp(),
          PRIMARY KEY(workspace, provider));

        INSERT INTO accounts VALUES('owner','') ON CONFLICT DO NOTHING;
        WITH first AS (INSERT INTO workspaces(id,name) VALUES('main','Customer churn')
                       ON CONFLICT DO NOTHING RETURNING id),
             lead AS (INSERT INTO members SELECT id,'owner','owner' FROM first)
        INSERT INTO connections SELECT id, unnest(ARRAY['source','registry','model']), 'environment' FROM first;

        CREATE TABLE IF NOT EXISTS requests(
          id text PRIMARY KEY, plan jsonb NOT NULL, approval text, allowance int DEFAULT 0);
        CREATE TABLE IF NOT EXISTS events(
          seq bigserial PRIMARY KEY, request text REFERENCES requests, at timestamptz DEFAULT now(), data jsonb);
        CREATE TABLE IF NOT EXISTS operations(
          id text PRIMARY KEY, request text REFERENCES requests, step text, cost int, status text, receipt jsonb);
        CREATE TABLE IF NOT EXISTS calls(id text PRIMARY KEY, request text, cost bigint, confirmed bool);
        """)
        columns = {r[0] for r in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='requests'")}
        if "workspace" not in columns:
            c.execute("""
            ALTER TABLE requests ADD workspace text REFERENCES workspaces, ADD approver text REFERENCES accounts;
            UPDATE requests SET workspace='main', approver=CASE WHEN approval IS NOT NULL THEN 'owner' END;
            ALTER TABLE requests ALTER workspace SET NOT NULL;
            CREATE INDEX ON requests(workspace);
            -- Calls made outside any request, such as agent evaluations, belong to no workspace.
            ALTER TABLE calls ADD workspace text REFERENCES workspaces;
            UPDATE calls SET workspace='main' WHERE request IN (SELECT id FROM requests);
            DROP TABLE IF EXISTS owner_sessions, owner_attempts;
            """)
        allowed = c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                            "WHERE conrelid='connections'::regclass AND conname='connections_provider_check'").fetchone()
        if allowed and "wandb" not in allowed[0]:  # Made before every provider could be chosen.
            c.execute("""
            ALTER TABLE connections DROP CONSTRAINT connections_provider_check,
              ADD CONSTRAINT connections_provider_check CHECK (provider IN ('environment','built-in','file','wandb'))""")


def fingerprint(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def create(plan, workspace, by):
    key = uuid.uuid4().hex
    with db() as c:
        c.execute("INSERT INTO requests(id,plan,workspace) VALUES(%s,%s,%s)", (key, Jsonb(plan), workspace))
    log({"request": key, "step": "created", "plan": fingerprint(plan), "by": by})
    return key


def log(event):
    with db() as c:
        c.execute("INSERT INTO events(request,data) VALUES(%s,%s)", (event["request"], Jsonb(event)))


def approve(key, digest, allowance=0, *, by):
    with db() as c:
        plan = c.execute("SELECT plan FROM requests WHERE id=%s FOR UPDATE", (key,)).fetchone()[0]
        if digest and (digest != fingerprint(plan) or "question" in plan):
            raise PermissionError("Plan changed or incomplete")
        c.execute("UPDATE requests SET approval=%s, allowance=%s, approver=%s WHERE id=%s",
                  (digest, allowance, by if digest else None, key))
    log(dict(request=key, step="permission", approval=digest, allowance=allowance, by=by))


def permitted(c, key):
    """The plan is approved as it stands, by someone who may still run things in its workspace."""
    row = c.execute("""SELECT r.plan, r.approval, m.role FROM requests r
        LEFT JOIN members m ON m.workspace=r.workspace AND m.account=r.approver
        WHERE r.id=%s FOR NO KEY UPDATE OF r""", (key,)).fetchone()
    return bool(row) and row[1] == fingerprint(row[0]) and row[2] in ("owner", "member")


def belongs(key, workspace):
    with db() as c:
        return bool(c.execute("SELECT 1 FROM requests WHERE id=%s AND workspace=%s", (key, workspace)).fetchone())


def workspace_of(key):
    with db() as c:
        return c.execute("SELECT workspace FROM requests WHERE id=%s", (key,)).fetchone()[0]


def read(key):
    """Read any request. Routes must check belongs() first."""
    with db() as c:
        plan, approval = c.execute("SELECT plan,approval FROM requests WHERE id=%s", (key,)).fetchone()
        events = c.execute("SELECT at,data FROM events WHERE request=%s ORDER BY seq", (key,)).fetchall()
        ops = c.execute("SELECT step,status,receipt FROM operations WHERE request=%s ORDER BY step", (key,)).fetchall()
    return dict(id=key, plan=plan, approval=approval, digest=fingerprint(plan),
                events=[dict(data, at=str(at)) for at, data in events],
                operations={step: dict(status=status, receipt=receipt) for step, status, receipt in ops})
