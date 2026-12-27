"""A workspace's own Tiger Data account, connected by its owner in the app.

A connection string names one service and one login. Only logins that cannot change
anything are accepted, and that is checked again each time the data is read.
"""

from contextlib import contextmanager
import re

import certifi
from fastapi import APIRouter, Depends, HTTPException
import psycopg
from psycopg import sql

from api import settings, vault
from api.connectors.source import FIELDS, SAMPLE_ROWS, Postgres
from api.workspaces import Access, member, owner

router = APIRouter()
PROVIDER = "tiger"
# Anyone with a workspace can enter an address, so the app only ever calls Tiger Data.
HOST = re.compile(r"([a-z0-9-]+\.)+cloud\.(timescale|tigerdata)\.com")
MOST_TABLES, MOST_COLUMNS, MOST_CHARACTERS = 1000, 50, 200
# Parts that PostgreSQL, TimescaleDB and other extensions bring along.
OWN = """n.nspname !~ '^(pg_|_?timescaledb|information_schema$)' AND NOT EXISTS (
    SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.deptype='e')"""


class Writable(PermissionError):
    """The login could change something. The message says what."""


class Missing(LookupError):
    """The table is gone, or this login may not read it."""


def parse(text):
    """The login in a connection string. Every other option in it is ignored."""
    if not isinstance(text, str):
        text = ""
    try:
        given = psycopg.conninfo.conninfo_to_dict(text)
        port = int(given.get("port") or 5432)
    except (psycopg.Error, ValueError):  # Its message can repeat the password.
        raise HTTPException(422, "That is not a connection string. It starts with postgres://") from None
    host = str(given.get("host") or "").lower()
    if not HOST.fullmatch(host):
        raise HTTPException(422, "Use a Tiger Data connection string. Its host ends in cloud.timescale.com.")
    if not given.get("user") or not given.get("password"):
        raise HTTPException(422, "Include the user name and password in the connection string.")
    login = dict(host=host, port=port, user=given["user"], password=given["password"])
    return login, given.get("dbname") or "tsdb"


def dial(login, database):
    """Encrypted, and only to a server that proves it is the named host."""
    return psycopg.connect(**login, dbname=database, sslmode="verify-full",
                           sslrootcert=certifi.where(), connect_timeout=10)


def writes(conn):
    """The first thing this login could change, or None. Counts every role it can use."""
    return conn.execute(f"""
        WITH mine AS (SELECT * FROM pg_roles WHERE pg_has_role(current_user, oid, 'MEMBER'))
        SELECT what FROM (
          SELECT 1, 'manage the service' FROM mine WHERE rolsuper OR rolcreaterole OR rolcreatedb
            OR rolreplication OR rolname IN ('pg_write_all_data','pg_write_server_files','pg_execute_server_program')
          UNION ALL
          SELECT 2, format('change %I.%I', n.nspname, c.relname)
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace, mine
            WHERE c.relkind IN ('r','p','v','m','f') AND {OWN} AND (c.relowner=mine.oid
              OR has_table_privilege(mine.oid, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
              OR has_any_column_privilege(mine.oid, c.oid, 'INSERT, UPDATE'))
          UNION ALL
          SELECT 3, format('create tables in %I', n.nspname) FROM pg_namespace n, mine
            WHERE n.nspname !~ '^(pg_|_?timescaledb|information_schema$)'
              AND has_schema_privilege(mine.oid, n.oid, 'CREATE')
          UNION ALL
          SELECT 4, 'create schemas' FROM mine WHERE has_database_privilege(mine.oid, current_database(), 'CREATE')
        ) found(rank, what) ORDER BY rank, what LIMIT 1""").fetchone()


class Account(Postgres):
    """The table an owner chose. The login is read at each connection, so a removed or
    replaced one is never used again, and an approval never reaches another table."""

    id = "connected-tiger-data"
    label = "Connected Tiger Data"
    protection = "Read-only login, checked at every read"

    def __init__(self, workspace, saved):
        self.workspace, self.saved = workspace, saved
        self.tables = (".".join((saved["schema"], saved["name"])),)
        self.target = target(saved)
        self.description = f"{self.table} in {saved['database']}, from your Tiger Data service."

    def connect(self):
        found = vault.unseal(self.workspace, PROVIDER)
        if not found or target(found[1]) != self.target:
            raise PermissionError("Connection changed")
        return dial(found[0], self.saved["database"])

    def session(self):
        return guarded(super().session())

    def parts(self, table):
        return self.saved["schema"], self.saved["name"]

    def read(self, table, limit):
        """Another kind of table can be sampled as text, but not used for a run."""
        if self.saved["fits"]:
            return super().read(table, limit)
        if limit > SAMPLE_ROWS:
            raise ValueError("Not the sample table")
        with self.session() as conn:
            return preview(conn, *self.parts(table), limit), self.target


def target(saved):
    """Which data an approval covers. A new password for the same table keeps it."""
    return "{host}:{port}/{database}/{schema}.{name}".format(**{"schema": None, "name": None, **saved})


def fits(columns):
    return set(FIELDS.split(",")) <= set(columns)


def guarded(conn):
    """Refuse a login that could write, although the session is read-only as well."""
    try:
        conn.execute("SET LOCAL statement_timeout='20s'")
        found = writes(conn)
        if found:
            raise Writable(found[0])
        return conn
    except BaseException:
        conn.close()
        raise


def opened(login, database):
    conn = dial(login, database)
    conn.read_only = True
    return guarded(conn)


def preview(conn, schema, name, limit):
    import pandas as pd

    columns = [r[0] for r in conn.execute(
        """SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
           JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped
             AND has_column_privilege(c.oid, a.attnum, 'SELECT') ORDER BY a.attnum LIMIT %s""",
        (schema, name, MOST_COLUMNS))]
    if not columns:
        raise Missing
    # Shortened by the server, so a huge value never travels.
    query = sql.SQL("SELECT {} FROM {} LIMIT %s").format(
        sql.SQL(",").join(
            sql.SQL("left({}::text, {})").format(sql.Identifier(c), MOST_CHARACTERS) for c in columns
        ),
        sql.Identifier(schema, name),
    )
    return pd.DataFrame(conn.execute(query, (limit,)).fetchall(), columns=columns, dtype=object)


def readable(conn, table=None):
    """Tables with at least one column this login can read. Only one of them if named."""
    rows = conn.execute(f"""
        SELECT n.nspname, c.relname, array_agg(a.attname::text)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        WHERE c.relkind IN ('r','p','v','m','f') AND NOT c.relispartition AND {OWN}
          AND has_schema_privilege(n.oid, 'USAGE') AND has_column_privilege(c.oid, a.attnum, 'SELECT')
          AND (%(all)s OR (n.nspname=%(schema)s AND c.relname=%(name)s))
        GROUP BY 1, 2 ORDER BY 1, 2 LIMIT {MOST_TABLES}""",
        dict(all=table is None, schema=table and table[0], name=table and table[1]))
    return [dict(schema=s, name=n, columns=len(columns), fits=fits(columns)) for s, n, columns in rows]


@contextmanager
def explained():
    """Say what went wrong in our own words. Database messages can hold private values."""
    try:
        yield
    except vault.Locked:
        raise HTTPException(409, "The saved login can't be opened any more. Enter the connection string again.") from None
    except Writable as exc:
        raise HTTPException(422, f"This login can {exc}. Use one that can only read.") from None
    except Missing:
        raise HTTPException(422, "This login can't read that table.") from None
    except psycopg.errors.QueryCanceled:
        raise HTTPException(504, "Tiger Data took too long to answer. Try again.") from None
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(422, "This login can't read that table.") from None
    except psycopg.OperationalError as exc:
        text = str(exc)
        if "authentication failed" in text:
            reason = "Tiger Data rejected the user name or password."
        elif "database" in text and ("does not exist" in text or "permission denied" in text):
            reason = "This login can't open that database."
        elif "certificate" in text:
            reason = "The server could not prove that it belongs to Tiger Data."
        else:
            reason = "Tiger Data did not answer. Check that the service is running and that the host and port are right."
        raise HTTPException(422, reason) from None
    except psycopg.Error:
        raise HTTPException(502, "Tiger Data could not answer that.") from None
    except PermissionError:
        raise HTTPException(409, "The connection was changed. Reload the page.") from None


def current(workspace):
    found = vault.find(workspace, PROVIDER)
    if not found:
        raise HTTPException(404, "No Tiger Data account is connected.")
    return found


def state(workspace):
    found = vault.find(workspace, PROVIDER)
    if not found:
        return {"connected": False}
    chosen = found["settings"]
    return dict(connected=True, by=found["author"], at=found["at"].isoformat(),
                **{k: chosen.get(k) for k in ("host", "database", "schema", "name", "fits")})


@router.get("/api/tiger")
def show(access: Access = Depends(member)):
    return state(access.workspace)


@router.post("/api/tiger")
def connect(body: dict, access: Access = Depends(owner)):
    """Connect a service, or replace the login. The saved one stays until the new one works."""
    login, database = parse(body.get("connection"))
    saved = dict(host=login["host"], port=login["port"], database=database)
    found = vault.find(access.workspace, PROVIDER)
    old = found["settings"] if found else {}
    same = all(old.get(k) == saved[k] for k in ("host", "port")) and "name" in old
    with explained(), opened(login, old["database"] if same else database) as conn:
        if same:  # Same service, so the chosen table stays if this login can read it.
            match = readable(conn, (old["schema"], old["name"]))
            if not match:
                raise HTTPException(
                    422, f"This login can't read {old['schema']}.{old['name']}. The earlier login was kept.")
            saved = {**old, "fits": match[0]["fits"]}
    vault.save(access.workspace, PROVIDER, login, saved, access.user)
    settings.settle(access.workspace)
    return state(access.workspace)


@router.post("/api/tiger/tables")
def tables(body: dict, access: Access = Depends(owner)):
    """The databases on the service, and the tables this login can read in one of them."""
    chosen = current(access.workspace)["settings"]
    database = body.get("database") or chosen["database"]
    if not isinstance(database, str):
        raise HTTPException(422, "Choose a database from the list.")
    with explained():
        login, _ = vault.unseal(access.workspace, PROVIDER) or gone()
        with opened(login, database) as conn:
            databases = [r[0] for r in conn.execute(
                "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate "
                "AND has_database_privilege(oid, 'CONNECT') ORDER BY 1")]
            found = readable(conn)
            return dict(database=database, databases=databases, tables=found, more=len(found) == MOST_TABLES)


@router.post("/api/tiger/table")
def choose(body: dict, access: Access = Depends(owner)):
    found = current(access.workspace)
    database, schema, name = (body.get(k) for k in ("database", "schema", "name"))
    if not all(isinstance(v, str) and v for v in (database, schema, name)):
        raise HTTPException(422, "Choose a database, schema and table.")
    with explained():
        login, _ = vault.unseal(access.workspace, PROVIDER) or gone()
        with opened(login, database) as conn:
            match = readable(conn, (schema, name))
        if not match:
            raise Missing
        chosen = {**found["settings"], "database": database, "schema": schema, "name": name,
                  "fits": match[0]["fits"]}
        if not vault.change(access.workspace, PROVIDER, chosen, found["at"]):
            gone()
    settings.settle(access.workspace)
    return state(access.workspace)


@router.post("/api/tiger/test")
def test(access: Access = Depends(owner)):
    """Sign in, check the grants again and look for the table. Reads no rows."""
    chosen = current(access.workspace)["settings"]
    with explained():
        login, _ = vault.unseal(access.workspace, PROVIDER) or gone()
        with opened(login, chosen["database"]) as conn:
            if "name" in chosen and not readable(conn, (chosen["schema"], chosen["name"])):
                raise Missing
    return {"working": True}


@router.post("/api/tiger/sample")
def sample(body: dict, access: Access = Depends(owner)):
    """Up to five rows, shown once and not kept. Consent names the exact table."""
    chosen = current(access.workspace)["settings"]
    if "name" not in chosen:
        raise HTTPException(409, "Choose a table first.")
    source = Account(access.workspace, chosen)
    if body.get("consent") is not True or body.get("target") != dict(
        database=chosen["database"], schema=chosen["schema"], name=chosen["name"]
    ):
        raise HTTPException(403, "Allow reading this table first.")
    with explained():
        frame = source.sample(source.table, approved=True)
    rows = frame.astype(object).where(frame.notna(), None).values.tolist()
    return dict(columns=list(frame.columns), rows=[[v if v is None else str(v) for v in row] for row in rows])


@router.post("/api/tiger/disconnect")
def disconnect(access: Access = Depends(owner)):
    """Delete the login. A run that has not read its data yet can no longer read it."""
    vault.forget(access.workspace, PROVIDER)
    settings.settle(access.workspace)
    return state(access.workspace)


def gone():
    raise PermissionError("Connection changed")
