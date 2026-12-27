"""An owner connects their own Tiger Data account: connect, choose, sample, run, replace, remove.

Local databases stand in for two Tiger Data services, so this needs no account. Set
TIGER_READ_DSN to also try the real connection with your own read-only login.
"""

import hashlib
import json
import os
from pathlib import Path
import secrets
from unittest.mock import patch

import psycopg
from psycopg import sql

from scratch import database

real = os.environ.pop("TIGER_READ_DSN", None)
for name in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "WANDB_API_KEY", "WANDB_PROJECT"):
    os.environ.pop(name, None)
GOAL = {"goal": "Predict which subscribers will cancel in the next 30 days."}
TAG = secrets.token_hex(4)
READER, SECOND, WRITER, EMPTY, MANAGER = (f"check_{n}_{TAG}" for n in ("reader", "second", "writer", "empty", "manager"))
SHOP = f"check_shop_{TAG}"
PASSWORD = "p@ss/word " + TAG  # Needs escaping in a connection string.
HOST, OTHER = "one.proj.tsdb.cloud.timescale.com", "two.proj.tsdb.cloud.timescale.com"


def dsn(user, host=HOST, database="{main}", password=PASSWORD):
    from urllib.parse import quote

    return f"postgres://{user}:{quote(password, safe='')}@{host}:5432/{database.format(main=MAIN_DB)}?sslmode=require"


with database("password of the owner") as conn:
    from fastapi.testclient import TestClient
    from api import settings, setup, vault
    from api.connectors import tiger
    from api.connectors.source import FIELDS, TABLE
    from api.db.connection import db
    from api.db.store import MAIN, init
    from api.jobs.stages import Steps
    from api.main import app

    MAIN_DB = conn.info.dbname
    init()
    setup.bundled()
    setup.sample_file()
    server = db()
    server.autocommit = True
    calls, frozen = [], []

    def dial(login, name):
        """The same login, on the local server."""
        calls.append((login["host"], login["user"], name))
        local = {**login, "host": server.info.host, "port": server.info.port}
        return psycopg.connect(**local, dbname=name)

    def run_sql(target, *statements):
        for statement in statements:
            target.execute(statement)

    try:
        for role in (READER, SECOND, WRITER, EMPTY, MANAGER):
            server.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(PASSWORD)))
        server.execute(f"CREATE DATABASE {SHOP}")
        server.execute(f"ALTER ROLE {MANAGER} CREATEROLE")
        for role in (READER, SECOND, WRITER, EMPTY):
            conn.execute(f"GRANT USAGE ON SCHEMA rehearsal TO {role}")
        for role in (READER, SECOND, WRITER):
            conn.execute(f"GRANT SELECT ON {TABLE} TO {role}")
        shop = psycopg.connect(host=server.info.host, port=server.info.port, user="postgres",
                               password=server.info.password, dbname=SHOP, autocommit=True)
        run_sql(shop, 'CREATE SCHEMA "Sales.EU"', 'CREATE TABLE "Sales.EU"."order items"(id int, note text, cost numeric, hidden text)',
                'CREATE TABLE public.private_notes(id int)',
                """INSERT INTO "Sales.EU"."order items" SELECT i, repeat('x', 100000), NULL, 'secret-cell' FROM generate_series(1,20) i""",
                f'GRANT USAGE ON SCHEMA "Sales.EU" TO {READER}',
                f'GRANT SELECT(id, note, cost) ON "Sales.EU"."order items" TO {READER}')

        # What can go in a connection string.
        def rejected(text):
            try:
                tiger.parse(text)
            except tiger.HTTPException as exc:
                assert exc.status_code == 422 and PASSWORD not in exc.detail
                return
            raise AssertionError("Accepted " + str(text))

        for host in ("db", "127.0.0.1", "example.com", "cloud.timescale.com.example.com", "evilcloud.timescale.com.",
                     HOST + ",127.0.0.1", "169.254.169.254", "xcloud.timescale.com"):
            rejected(dsn(READER, host))
        for text in (None, 5, {}, "", "nonsense " + PASSWORD, "postgres://", f"postgres://u@{HOST}/x",
                     f"postgres://{HOST}/x", f"host={HOST} user=u password=p port=x"):
            rejected(text)
        login, name = tiger.parse(dsn(READER) + "&hostaddr=127.0.0.1&passfile=/etc/passwd&options=-csearch_path%3Dx")
        assert set(login) == {"host", "port", "user", "password"} and login["password"] == PASSWORD
        with patch.object(psycopg, "connect") as used:
            tiger.dial(login, name)
            assert used.call_args.kwargs["sslmode"] == "verify-full" and used.call_args.kwargs["host"] == HOST

        Path(".local/registration.json").write_text("{}")
        Path(".local/snapshot").mkdir()
        digest = hashlib.sha256(settings.builtin_source().snapshot(TABLE, approved=True)[0].to_csv(index=False).encode()).hexdigest()
        Path(".local/snapshot/manifest.json").write_text(json.dumps({"data.csv": digest}))
        actual = Steps.invoke

        def invoke(self, name):
            return actual(self, name) if name == "Ingest" else {"rows": 1}

        with (
            TestClient(app, base_url="http://127.0.0.1:18180") as owner,
            TestClient(app, base_url="http://127.0.0.1:18180") as bea,
            patch.object(Steps, "invoke", invoke),
            patch.object(tiger, "dial", dial),
        ):
            owner.post("/api/login", json={"name": "owner", "password": "password of the owner"}).raise_for_status()
            owner.headers["X-Workspace"] = MAIN
            replies = []

            def call(path, body=None, client=owner):
                answer = client.post("/api/" + path, json=body or {})
                replies.append(answer.text)
                return answer

            def sources():
                return {s["id"]: s["current"] for s in owner.get("/api/sources").json()}

            def refused(path, body, status, words):
                answer = call(path, body)
                assert answer.status_code == status and words in answer.json()["detail"], answer.text

            def finish(item):
                call("requests/" + item["id"], {"consent": True, "digest": item["digest"]}).raise_for_status()
                return owner.get("/api/requests/" + item["id"]).json()

            def request():
                return owner.post("/api/requests", json=GOAL).json()

            table = dict(database=MAIN_DB, schema="rehearsal", name="subscriptions")
            assert owner.get("/api/tiger").json() == {"connected": False}
            for path in ("tables", "table", "test", "sample"):
                assert call("tiger/" + path, table).status_code == 404

            # Logins that could change something are refused, however they got the right.
            def cannot(user, words):
                refused("tiger", {"connection": dsn(user)}, 422, words)
                assert owner.get("/api/tiger").json() == {"connected": False}

            cannot(MANAGER, "manage the service")
            for grant, undo, words in [
                (f"GRANT UPDATE ON {TABLE} TO {WRITER}", f"REVOKE UPDATE ON {TABLE} FROM {WRITER}", "change rehearsal.subscriptions"),
                (f"GRANT INSERT(tenure) ON {TABLE} TO {WRITER}", f"REVOKE INSERT(tenure) ON {TABLE} FROM {WRITER}", "change rehearsal"),
                (f"GRANT CREATE ON SCHEMA rehearsal TO {WRITER}", f"REVOKE CREATE ON SCHEMA rehearsal FROM {WRITER}", "create tables in rehearsal"),
                (f"GRANT CREATE ON DATABASE {MAIN_DB} TO {WRITER}", f"REVOKE CREATE ON DATABASE {MAIN_DB} FROM {WRITER}", "create schemas"),
                (f"GRANT pg_write_all_data TO {WRITER}", f"REVOKE pg_write_all_data FROM {WRITER}", "manage the service"),
                # Only after SET ROLE, which the login could run itself.
                (f"GRANT {MANAGER} TO {WRITER} WITH INHERIT FALSE", f"REVOKE {MANAGER} FROM {WRITER}", "manage the service"),
            ]:
                conn.execute(grant)
                cannot(WRITER, words)
                conn.execute(undo)
            refused("tiger", {"connection": dsn(READER, password="wrong")}, 422, "rejected the user name or password")
            refused("tiger", {"connection": dsn(READER, database="nowhere")}, 422, "can't open that database")

            # An empty account connects and says there is nothing to choose.
            assert call("tiger", {"connection": dsn(EMPTY)}).is_success
            seen = call("tiger/tables").json()
            assert seen["tables"] == [] and MAIN_DB in seen["databases"]
            assert call("tiger/test").is_success and "tiger" not in sources()
            refused("tiger/sample", {"consent": True, "target": table}, 409, "Choose a table")
            refused("tiger/table", table, 422, "can't read that table")

            # Connect, find, choose. Rows are read only with consent for this exact table.
            assert call("tiger", {"connection": dsn(READER)}).is_success
            seen = call("tiger/tables").json()
            assert seen["tables"] == [dict(schema="rehearsal", name="subscriptions", columns=10, fits=True)]
            assert {MAIN_DB, SHOP} <= set(seen["databases"])
            chosen = call("tiger/table", table).json()
            assert chosen["fits"] and chosen["by"] == "owner"
            for body in ({}, {"consent": True}, {"consent": "yes", "target": table},
                         {"consent": True, "target": {**table, "name": "other"}}):
                assert call("tiger/sample", body).status_code == 403
            rows = call("tiger/sample", {"consent": True, "target": table}).json()
            assert rows["columns"] == FIELDS.split(",") and len(rows["rows"]) == 5

            # The login is encrypted, and bound to its workspace.
            stored = conn.execute("SELECT * FROM credentials").fetchall()
            assert len(stored) == 1 and PASSWORD.encode() not in bytes(stored[0][2]) and READER.encode() not in bytes(stored[0][2])
            assert PASSWORD not in str(stored) and READER not in str(stored)
            assert vault.KEY.stat().st_mode & 0o777 == 0o600
            lab = call("workspaces", {"name": "Lab"})
            if lab.status_code == 503:
                raise AssertionError(lab.text)
            lab = lab.json()["id"]
            conn.execute("INSERT INTO credentials SELECT %s, provider, secret, settings, author FROM credentials", (lab,))
            owner.headers["X-Workspace"] = lab
            refused("tiger/test", {}, 409, "Enter the connection string again")
            assert call("tiger/disconnect").json() == {"connected": False}
            owner.headers["X-Workspace"] = MAIN
            assert owner.get("/api/tiger").json()["connected"]

            # A run reads the connected table. Its record names the place, never the login.
            assert sources() == {"environment": True, "file": False, "tiger": False}
            assert call("sources", {"id": "tiger"}).is_success and sources()["tiger"]
            assert owner.get("/api/providers").json()["table"] == TABLE
            checked = call("connect", {"consent": True, "table": TABLE}).json()
            assert checked["read"] == "verified" and checked["sample"] == 5
            done = finish(request())
            assert done["events"][-1]["step"] == "finished"
            receipt = done["operations"]["Ingest"]["receipt"]["result"]
            assert receipt["sha256"] == digest and receipt["lineage"]["source"] == "connected-tiger-data"
            assert PASSWORD not in json.dumps(done) and READER not in json.dumps(done)

            # Replacing the login keeps the table and earlier approvals. A bad one changes nothing.
            waiting = request()
            before = conn.execute("SELECT secret FROM credentials").fetchone()
            conn.execute(f"GRANT DELETE ON {TABLE} TO {WRITER}")
            for user in (WRITER, EMPTY):
                assert call("tiger", {"connection": dsn(user)}).status_code == 422
            assert conn.execute("SELECT secret FROM credentials").fetchone() == before
            assert call("tiger", {"connection": dsn(SECOND)}).json()["name"] == "subscriptions"
            assert conn.execute("SELECT count(*) FROM credentials").fetchone() == (1,)
            calls.clear()
            assert finish(waiting)["events"][-1]["step"] == "finished"
            assert {c[1] for c in calls} == {SECOND}

            # Grants are checked at every read, not only on the day it was connected.
            conn.execute(f"GRANT UPDATE ON {TABLE} TO {SECOND}")
            refused("tiger/test", {}, 422, "can change rehearsal.subscriptions")
            held = finish(request())
            assert held["operations"]["Ingest"]["receipt"]["error"] == "Writable"
            conn.execute(f"REVOKE UPDATE ON {TABLE} FROM {SECOND}")
            conn.execute(f"REVOKE SELECT ON {TABLE} FROM {SECOND}")
            refused("tiger/test", {}, 422, "can't read that table")
            conn.execute(f"GRANT SELECT ON {TABLE} TO {SECOND}")

            # Approval for one table never reads the same table somewhere else.
            waiting = request()
            assert call("tiger", {"connection": dsn(READER, OTHER)}).json()["name"] is None
            assert not sources().get("tiger") and sources()["environment"]
            assert call("tiger/table", table).json()["host"] == OTHER
            assert sources() == {"environment": True, "file": False, "tiger": False}  # Not back by itself.
            assert call("sources", {"id": "tiger"}).is_success
            calls.clear()
            held = finish(waiting)
            assert "another table" in held["events"][-1]["paused"] and not held["operations"] and not calls

            # A second database that has nothing to do with the first one.
            seen = call("tiger/tables", {"database": SHOP}).json()
            assert seen["tables"] == [dict(schema="Sales.EU", name="order items", columns=3, fits=False)]
            unrelated = dict(database=SHOP, schema="Sales.EU", name="order items")
            assert call("tiger/table", unrelated).json()["fits"] is False
            assert "tiger" not in sources() and call("sources", {"id": "tiger"}).status_code == 422
            assert call("tiger/sample", {"consent": True, "target": table}).status_code == 403
            rows = call("tiger/sample", {"consent": True, "target": unrelated}).json()
            assert rows["columns"] == ["id", "note", "cost"] and len(rows["rows"]) == 5
            assert all(len(r[1]) == 200 and r[2] is None for r in rows["rows"])
            try:
                tiger.Account(MAIN, vault.find(MAIN, "tiger")["settings"]).snapshot("Sales.EU.order items", approved=True)
                raise AssertionError("Copied an unrelated table")
            except ValueError:
                pass
            assert call("tiger/table", {**unrelated, "name": "private_notes", "schema": "public"}).status_code == 422
            assert call("tiger/table", {**unrelated, "name": '"; DROP TABLE x; --'}).status_code == 422

            # Two owners at once: the slower choice does not overwrite the newer one.
            seen_at = vault.find(MAIN, "tiger")["at"]
            assert call("tiger/table", table).is_success
            assert not vault.change(MAIN, "tiger", {}, seen_at)

            # Members see the state and change nothing. Other workspaces see nothing.
            token = call("invites", {"role": "member"}).json()["token"]
            account = {"name": "bea", "password": "password of bea", "token": token}
            assert bea.get("/api/tiger").status_code == 401
            assert bea.post("/api/register", json=account).is_success
            bea.post("/api/login", json=account).raise_for_status()
            bea.headers["X-Workspace"] = MAIN
            assert bea.get("/api/tiger").json()["name"] == "subscriptions"
            for path in ("", "/tables", "/table", "/test", "/sample", "/disconnect"):
                assert call("tiger" + path, {"consent": True, "target": table}, bea).status_code == 403
            bea.headers["X-Workspace"] = lab
            assert bea.get("/api/tiger").status_code == 403

            # Removing it takes effect for a request that was already approved.
            assert call("sources", {"id": "tiger"}).is_success
            waiting = request()
            stale = settings.source(MAIN)
            assert call("tiger/disconnect").json() == {"connected": False}
            assert conn.execute("SELECT count(*) FROM credentials").fetchone() == (0,)
            assert sources() == {"environment": True, "file": False}
            calls.clear()
            try:
                stale.snapshot(TABLE, approved=True)
                raise AssertionError("Read after it was removed")
            except PermissionError:
                pass
            held = finish(waiting)
            assert "now uses Sample database" in held["events"][-1]["paused"] and not calls

            # A lost key asks for the login again, and entering it works.
            assert call("tiger", {"connection": dsn(READER)}).is_success
            vault.KEY.unlink()
            refused("tiger/test", {}, 409, "Enter the connection string again")
            assert call("tiger", {"connection": dsn(READER)}).is_success and call("tiger/test").is_success

            assert not any(PASSWORD in r or READER in r or SECOND in r for r in replies)
            assert "secret-cell" not in str(replies)
        shop.close()
        if real:
            login, name = tiger.parse(real)
            with tiger.opened(login, name) as session:
                print("Real Tiger Data login passed.", len(tiger.readable(session)), "readable tables")
    finally:
        server.execute(f"DROP DATABASE IF EXISTS {SHOP} WITH (FORCE)")
        for role in (READER, SECOND, WRITER, EMPTY, MANAGER):
            conn.execute(f"DROP OWNED BY {role}")
            server.execute(f"DROP ROLE {role}")
        server.close()

print("Connect, read-only logins, consent, unrelated and empty databases, replacing and removing verified")
