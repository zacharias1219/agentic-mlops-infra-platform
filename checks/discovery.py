"""Find and check tables nobody wrote code for: subscriptions, and machines in a factory.

The two share no table, column or outcome. Both are read from a database and from files.
Uses a temporary database and no accounts.
"""

import json
import os
from pathlib import Path
import time
from unittest.mock import patch

import numpy as np
import pandas as pd

from scratch import database

for name in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "TIGER_READ_DSN", "WANDB_API_KEY", "WANDB_PROJECT"):
    os.environ.pop(name, None)
SECRET = "canary-5f1c"  # In cells, and in what the login may not read. It must never come out.
READINGS, MACHINES = 30_000, 100


def factory(conn):
    """30,000 daily readings of 100 machines, with one of each problem planted."""
    conn.execute(f"""
        CREATE SCHEMA factory;
        CREATE TYPE factory.line AS ENUM ('north','south');
        CREATE TABLE factory.staff (id int PRIMARY KEY, badge text);
        INSERT INTO factory.staff VALUES (1,'{SECRET}');
        CREATE TABLE factory.machines (
          machine_id int PRIMARY KEY, serial text UNIQUE NOT NULL, line factory.line, bought date,
          mechanic int REFERENCES factory.staff, "{SECRET}" text, manual jsonb);
        INSERT INTO factory.machines
          SELECT i, '{SECRET}-' || i, 'north', date '2020-01-01' + i, 1, '{SECRET}', '{{"a":"{SECRET}"}}'
          FROM generate_series(1,{MACHINES}) i;
        CREATE TABLE factory.readings (
          machine_id int REFERENCES factory.machines, reading_at timestamptz, entered_by int REFERENCES factory.staff,
          vibration numeric, heat text, broke_down boolean, "Repair done" timestamptz, repair_cost numeric,
          PRIMARY KEY (machine_id, reading_at));
        CREATE VIEW factory.recent AS SELECT * FROM factory.readings WHERE reading_at > '2025-10-01Z';
        CREATE VIEW factory.pairs AS SELECT a.reading_at, b.broke_down FROM factory.readings a, factory.readings b;
        CREATE TABLE factory.empty (id int, failed boolean);
        -- The outcome depends a little on vibration. The last 40 days have none yet.
        INSERT INTO factory.readings
          SELECT m, t, 1, CASE WHEN r < 0.2 THEN NULL WHEN r < 0.21 THEN 'NaN' ELSE v END,
            CASE WHEN r < 0.05 THEN 'N/A' ELSE round((60 + 10*r)::numeric, 1)::text END,
            CASE WHEN t < '2025-09-18Z' THEN broke END,
            CASE WHEN broke AND t < '2025-09-18Z' THEN t + interval '3 days' END,
            CASE WHEN broke AND t < '2025-09-18Z' THEN 100 + r END
          FROM (SELECT m, timestamptz '2025-01-01Z' + d * interval '1 day' t, random() r, v, random() < 0.05 + v/20 broke
                FROM (SELECT m, d, random() v FROM generate_series(1,{MACHINES}) m,
                      generate_series(0,{READINGS // MACHINES - 1}) d OFFSET 0) a) b;
        GRANT USAGE ON SCHEMA factory TO sample_reader;
        GRANT SELECT ON factory.readings, factory.recent, factory.pairs, factory.empty TO sample_reader;
        GRANT SELECT (machine_id, serial, line, bought, mechanic, manual) ON factory.machines TO sample_reader;
        ANALYZE factory.readings;
        """)


def denied(action):
    try:
        action()
    except PermissionError:
        return
    raise AssertionError("Expected PermissionError")


with database("password of the owner") as conn:
    from fastapi.testclient import TestClient
    from api import settings, setup
    from api.connectors import source as sources
    from api.connectors.source import CHECK_ROWS, TABLE, Bundled
    from api.db.store import MAIN, init
    from api.jobs import routes
    from api.jobs.stages import Steps
    from api.main import app
    from api.ml.readiness import assess

    init()
    setup.bundled()
    setup.sample_file()
    conn.execute("SELECT setseed(0.4)")
    factory(conn)

    # Consent and the row limit come first, for every table.
    database_source = settings.builtin_source()
    for consent in (False, None, "yes"):
        denied(lambda: database_source.explore("factory.readings", approved=consent))
    for table in ("factory.staff", "public.accounts", "accounts", "factory.readings; SELECT 1", None):
        denied(lambda: database_source.explore(table, approved=True))
    seen = database_source.explore("factory.readings", approved=True)
    assert CHECK_ROWS / 2 < len(seen["frame"]) <= CHECK_ROWS and seen["total"] == READINGS and seen["spread"]
    assert seen["frame"].machine_id.nunique() == MACHINES
    # When counting takes too long, there is still a sample, and it says less about itself.
    with patch.object(sources, "CHECK_SECONDS", 1):
        seen = database_source.explore("factory.pairs", approved=True)
    assert len(seen["frame"]) == CHECK_ROWS and seen["total"] is seen["spans"] is None and not seen["spread"]

    with TestClient(app, base_url="http://127.0.0.1:18180") as owner:
        owner.post("/api/login", json={"name": "owner", "password": "password of the owner"}).raise_for_status()
        owner.headers["X-Workspace"] = MAIN
        replies = []

        def listed(client=owner):
            response = client.get("/api/data")
            replies.append(response.text)
            return {t["table"]: {c["name"]: c for c in t["columns"]} for t in response.json()["tables"]}

        def check(table, source="environment", client=owner, **more):
            body = {"consent": True, "source": source, "table": table, **more}
            response = client.post("/api/data/check", json=body)
            replies.append(response.text)
            return response

        def problems(report, area=None):
            return {(f["area"], f["column"]) for f in report["findings"]
                    if f["level"] != "note" and area in (None, f["area"])}

        def told(report, column):
            return " ".join(f["text"] for f in report["findings"] if f["column"] == column)

        # Discovery: types, keys and references, and nothing this login may not read.
        found = listed()
        assert set(found) == {TABLE, *("factory." + t for t in ("machines", "readings", "recent", "pairs", "empty"))}
        readings, machines = found["factory.readings"], found["factory.machines"]
        assert {n: c["kind"] for n, c in readings.items()} == {
            "machine_id": "number", "reading_at": "date", "entered_by": "number", "vibration": "number",
            "heat": "text", "broke_down": "boolean", "Repair done": "date", "repair_cost": "number"}
        assert readings["reading_at"]["type"] == "timestamp with time zone"
        assert readings["machine_id"]["key"] == readings["reading_at"]["key"] == "primary"
        assert readings["machine_id"]["references"] == "factory.machines.machine_id"
        assert machines["serial"]["key"] == "unique" and machines["line"]["kind"] == "text"
        assert machines["manual"]["kind"] == "other" and SECRET not in machines
        assert readings["entered_by"]["references"] is machines["mechanic"]["references"] is None
        assert found[TABLE]["subscriber_id"]["key"] == "primary"

        # The subscriptions: the cancellation date gives the answer away.
        churn = check(TABLE).json()
        assert (churn["outcome"], churn["known"], churn["verdict"]) == ("churn", "as_of", "Needs attention")
        assert problems(churn) == {("leakage", "cancelled_at"), ("quality", "cancelled_at")}
        assert churn["rows"] == {"checked": 9000, "total": 9000, "spread": True}
        spans = {c["column"]: (c["first"], c["last"]) for c in churn["coverage"]}
        assert spans["as_of"] == ("2025-01-01", "2025-09-06")

        # The machines: other names, types and problems, found by the same code.
        started = time.perf_counter()
        machine = check("factory.readings").json()
        assert time.perf_counter() - started < 20
        assert (machine["outcome"], machine["known"]) == ("broke_down", "reading_at") and machine["verdict"] == "Needs attention"
        assert problems(machine, "leakage") == {("leakage", "Repair done"), ("leakage", "repair_cost")}
        assert "after reading_at" in told(machine, "Repair done")
        assert "In the newest rows 100% have no outcome" in told(machine, "broke_down")
        assert "Numbers are stored as text" in told(machine, "heat") and "N/A" in told(machine, "heat")
        assert ("quality", "vibration") in problems(machine)
        assert "Keep its rows together" in told(machine, "machine_id")
        spans = {c["column"]: (c["first"], c["last"], c["whole"]) for c in machine["coverage"]}
        assert spans["reading_at"] == ("2025-01-01", "2025-10-27", True)
        assert machine["rows"]["total"] == READINGS and machine["rows"]["checked"] <= CHECK_ROWS

        # Missing outcomes stop a table from being called ready.
        view = check("factory.recent", outcome="broke_down").json()
        assert view["verdict"] == "Not ready" and "missing in every row" in told(view, "broke_down")
        assert check("factory.empty").json()["verdict"] == "Not ready"
        assets = check("factory.machines").json()
        assert assets["verdict"] == "Not ready" and "No column looks like an outcome" in told(assets, None)

        # Refusals.
        assert owner.post("/api/data/check", json={"source": "environment", "table": TABLE}).status_code == 403
        assert check("factory.staff").status_code == check("nope").status_code == 404
        assert check(TABLE, source="file").status_code == 409
        for wrong in ({"outcome": "nope"}, {"known": "plan"}, {"outcome": ["churn"]}):
            assert check(TABLE, **wrong).status_code == 422
        assert check("factory.machines", outcome="manual").status_code == 422
        with patch.object(Bundled, "connect", side_effect=ConnectionError(SECRET + conn.info.password)):
            assert owner.get("/api/data").status_code == check(TABLE).status_code == 502
            replies.append(owner.get("/api/data").text)

        # The same machines as a file, the way a spreadsheet would export them.
        def add(name, content, client=owner):
            return client.post("/api/data/files", params={"name": name}, content=content)

        frame = pd.DataFrame(conn.execute(
            """SELECT machine_id, reading_at::date::text "Read on", broke_down::int, repair_cost, heat
               FROM factory.readings ORDER BY 1, 2""").fetchall(),
            columns=["machine_id", "Read on", "broke_down", "repair_cost", "heat"])
        frame["note"] = SECRET
        export = frame.to_csv(index=False, sep=";").encode("utf-8-sig")
        assert add("../Factory Readings.CSV", export).json() == {"table": "factory_readings"}
        assert add("factory readings.csv", export).status_code == 422
        for bad in (b"", b"one\n1\n", b"a,b\n", b"\0\1\2\3" * 100, b'a,b\n"1,2\n', b"a,b\n" + b"\0" * 50):
            assert add("bad.csv", bad).status_code == 422, bad
        assert add("???.csv", b"a,b\n1,2\n").status_code == 422
        with patch("api.connectors.data.FILE_BYTES", 10):
            assert add("big.csv", b"a,b\n" + b"1,2\n" * 10).status_code == 413
        assert owner.post("/api/sources", json={"id": "file"}).is_success
        assert set(listed()) == {TABLE, "factory_readings"}
        from_file = check("factory_readings", "file", outcome="broke_down").json()
        assert from_file["known"] == "Read on" and from_file["rows"]["checked"] == CHECK_ROWS
        assert problems(from_file, "leakage") == {("leakage", "repair_cost")}
        assert "In the newest rows 100%" in told(from_file, "broke_down")
        same = check(TABLE, "file").json()
        assert (same["outcome"], problems(same)) == ("churn", problems(churn))

        # Adding and checking files leaves the agents' words alone.
        asked = []

        Path(".local/registration.json").write_text("{}")

        class Agent:
            name, label = "stand-in", "Stand-in"

            def ask(self, prompt, request):
                from api.connectors.model import Offline

                asked.append(prompt)
                return Offline().ask(prompt, request)

        with (
            patch.object(Steps, "invoke", lambda self, name: {"rows": 1}),
            patch.object(routes, "model", lambda *a, **k: Agent()),
        ):
            item = owner.post("/api/requests", json={"goal": "Predict who will cancel in the next 30 days."}).json()
            owner.post("/api/requests/" + item["id"], json={"consent": True, "digest": item["digest"]})
            assert owner.get("/api/requests/" + item["id"]).json()["events"][-1]["step"] == "finished"
        assert len(asked) > 30
        for word in (SECRET, conn.info.password, "factory", "machine", "broke_down"):
            assert not any(word in prompt for prompt in asked), word

        # Files belong to one workspace. Viewers see the tables but do not read rows or change files.
        other = owner.post("/api/workspaces", json={"name": "Lab"}).json()["id"]
        owner.headers["X-Workspace"] = other
        assert owner.post("/api/sources", json={"id": "file"}).is_success
        assert set(listed()) == {TABLE}
        assert check("factory_readings", "file").status_code == 404
        assert owner.post("/api/data/files/remove", json={"table": "factory_readings"}).status_code == 404
        owner.headers["X-Workspace"] = MAIN
        token = owner.post("/api/invites", json={"role": "viewer"}).json()["token"]
        account = {"name": "bea", "password": "password of bea", "token": token}
        with TestClient(app, base_url="http://127.0.0.1:18180") as bea:
            assert bea.get("/api/data").status_code == 401
            assert bea.post("/api/register", json=account).is_success
            bea.post("/api/login", json=account).raise_for_status()
            bea.headers["X-Workspace"] = MAIN
            assert "factory_readings" in listed(bea)
            assert check(TABLE, "file", bea).status_code == add("x.csv", b"a,b\n1,2\n", bea).status_code == 403
            assert bea.post("/api/data/files/remove", json={"table": "factory_readings"}).status_code == 403
            bea.headers["X-Workspace"] = other
            assert bea.get("/api/data").status_code == check(TABLE, "file", bea).status_code == 403
        for table in (TABLE, "../../db", None):
            assert owner.post("/api/data/files/remove", json={"table": table}).status_code == 404
        assert owner.post("/api/data/files/remove", json={"table": "factory_readings"}).is_success
        assert set(listed()) == {TABLE}

        # Nothing that left the platform held a cell, a hidden name or the login.
        for word in (SECRET, conn.info.password, "sample_reader", "badge"):
            assert not any(word in reply for reply in replies), word

# Edge cases in the judgement itself, without a source.
rng = np.random.default_rng(3)


def judge(frame, kinds, **choices):
    columns = [dict(name=n, kind=k) for n, k in zip(frame, kinds.split())]
    return assess(frame, columns, now=2e9, whole=True, **choices)


def texts(report):
    return " | ".join(f"{f['level']} {f['column']}: {f['text']}" for f in report["findings"])


n = 600
size = rng.normal(100, 20, n)
houses = pd.DataFrame(dict(id=np.arange(n), sold_at=np.arange(n) * 86400.0, size=size,
                           price=size * 3000 + rng.normal(0, 60000, n)))
clean = judge(houses, "number date number number", outcome="price")
assert clean["verdict"] == "No problems found", texts(clean)
assert [c["name"] for c in clean["columns"] if c["likely_key"]] == ["id"]
houses["tax"] = houses.price * 0.02
assert "warning tax: It predicts" in texts(judge(houses, "number date number number number", outcome="price"))
one = pd.DataFrame(dict(a=rng.normal(size=n), failed=np.zeros(n)))
assert judge(one, "number number")["verdict"] == "Not ready"
rare = one.assign(failed=np.arange(n) < 3)
assert "rarest outcome appears in only 3" in texts(judge(rare, "number boolean"))
three = pd.DataFrame(dict(size=rng.normal(size=n), result=rng.choice(["win", "draw", "lose"], n)))
three["code"] = three.result.map(dict(win=3, draw=1, lose=0))
assert "warning code: It predicts" in texts(judge(three, "number text number"))
odd = pd.DataFrame(dict(id=[1.0, 1, *range(2, n)], when=["31/12/2024"] * n, flat=1.0, gone=np.nan,
                        late=[4e9] * n, far=[np.inf, *range(n - 1)], failed=rng.integers(0, 2, n)))
report = texts(judge(odd, "number text number number date number number"))
for part in ("warning id: Looks like an ID", "warning when: Dates are stored as text", "note flat: There is only one value",
             "warning gone: Every value is missing", "note late: 100% of the dates are in the future",
             "warning far: under 1% of the values can't be used"):
    assert part in report, (part, report)
json.dumps(judge(odd, "number text number number date number number"), allow_nan=False)
print("Two unrelated schemas, keys, coverage, outcomes, leakage, defects, limits, files and privacy verified")
