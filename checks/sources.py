"""Every data source keeps the same contract, and a workspace can switch between them.

Uses a temporary database. Set TIGER_READ_DSN to include your Tiger Data account.
"""

import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

import psycopg

from scratch import database

tiger = os.environ.pop("TIGER_READ_DSN", None)
for name in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "WANDB_API_KEY", "WANDB_PROJECT"):
    os.environ.pop(name, None)
GOAL = {"goal": "Predict which subscribers will cancel in the next 30 days."}


def denied(action):
    try:
        action()
    except PermissionError:
        return
    raise AssertionError("Expected PermissionError")


def contract(source, secrets):
    """What a run relies on. Returns the exact bytes a run would freeze."""
    (found,) = source.discover()
    assert found["table"] == TABLE
    assert [c["name"] for c in found["columns"]] == FIELDS.split(",")
    kinds = {c["name"]: c["kind"] for c in found["columns"]}
    dates = {n for n, k in kinds.items() if k == "date"}
    assert dates == {"as_of", "cancelled_at"} and kinds["plan"] == "text"
    assert set(kinds.values()) == {"number", "date", "text"}

    for consent in (False, None, "yes"):
        denied(lambda: source.sample(TABLE, approved=consent))
        denied(lambda: source.snapshot(TABLE, approved=consent))
    for table in ("accounts", "../db", TABLE + ";"):
        denied(lambda: source.sample(table, approved=True))
        denied(lambda: source.snapshot(table, approved=True))
    for limit in (0, -1, 6):
        denied(lambda: source.sample(TABLE, limit, approved=True))

    frame, lineage = source.snapshot(TABLE, approved=True)
    again, _ = source.snapshot(TABLE, approved=True)
    data = frame.to_csv(index=False)
    assert data == again.to_csv(index=False)
    sample = source.sample(TABLE, approved=True)
    assert data.startswith(sample.to_csv(index=False)) and len(sample) == 5

    assert (lineage["source"], lineage["label"]) == (source.id, source.label)
    assert (lineage["rows"], lineage["columns"]) == (9000, FIELDS.split(","))
    assert lineage["table"] == TABLE and lineage["origin"] and lineage["read_at"]
    json.dumps([lineage, source.discover(), source.capabilities()])
    assert not any(secret in str(lineage) for secret in secrets)
    return data


with database("password of the owner") as conn:
    from fastapi.testclient import TestClient
    from api import settings, setup
    from api.connectors.source import FIELDS, TABLE, Bundled, Files, Tiger
    from api.db.store import MAIN, init
    from api.jobs import routes
    from api.jobs.stages import Steps
    from api.main import app

    init()
    # An older version only allowed two providers. Its choices survive the upgrade.
    conn.execute("""ALTER TABLE connections DROP CONSTRAINT connections_provider_check,
        ADD CONSTRAINT connections_provider_check CHECK (provider IN ('environment','built-in'))""")
    before = conn.execute("SELECT * FROM connections ORDER BY kind").fetchall()
    init()
    init()
    assert conn.execute("SELECT * FROM connections ORDER BY kind").fetchall() == before

    setup.bundled()
    setup.sample_file()
    secrets = [conn.info.password, Bundled.reader]
    built_in = [settings.builtin_source(), settings.file_source()]
    data = contract(built_in[0], secrets)
    assert all(contract(source, secrets) == data for source in built_in[1:])
    if tiger:
        with patch.dict(os.environ, TIGER_READ_DSN=tiger):
            info = psycopg.conninfo.conninfo_to_dict(tiger)
            assert contract(Tiger(), [info["password"], info["user"]]) == data
        print("Tiger Data account passed the same contract")

    # A connection that can write is still opened read-only.
    class Writer(Bundled):
        reader = "postgres"

    try:
        with Writer().session() as session:
            session.execute("UPDATE rehearsal.subscriptions SET tenure=0")
        raise AssertionError("Unexpected write")
    except psycopg.errors.ReadOnlySqlTransaction:
        pass

    # Row order in the file does not matter. A later setup leaves the file alone.
    shuffled = Files("shuffled")
    frame, _ = built_in[1].snapshot(TABLE, approved=True)
    shuffled.write(TABLE, frame.sample(frac=1, random_state=1))
    assert contract(shuffled, []) == data
    path = built_in[1].path(TABLE)
    changed = path.stat().st_mtime_ns
    setup.sample_file()
    assert path.stat().st_mtime_ns == changed

    # Switching, as people in the first workspace and in another one.
    Path(".local/registration.json").write_text("{}")
    Path(".local/snapshot").mkdir()
    digest = hashlib.sha256(data.encode()).hexdigest()
    Path(".local/snapshot/manifest.json").write_text(json.dumps({"data.csv": digest}))
    real, asked = Steps.invoke, []

    def invoke(self, name):
        return real(self, name) if name == "Ingest" else {"rows": 1}

    class Agent:
        """Follows the rules and keeps what it was asked."""

        name, label = "stand-in", "Stand-in"

        def __init__(self):
            from api.connectors.model import Offline

            self.rules = Offline()

        def ask(self, prompt, request):
            asked.append(prompt)
            return self.rules.ask(prompt, request)

    with (
        TestClient(app, base_url="http://127.0.0.1:18180") as owner,
        patch.object(Steps, "invoke", invoke),
        patch.object(routes, "model", lambda *a, **k: Agent()),
    ):
        owner.post("/api/login", json={"name": "owner", "password": "password of the owner"}).raise_for_status()
        owner.headers["X-Workspace"] = MAIN

        def using():
            return [s["label"] for s in owner.get("/api/sources").json() if s["current"]]

        def switch(key):
            return owner.post("/api/sources", json={"id": key}).status_code

        def run(item):
            body = {"consent": True, "digest": item["digest"]}
            owner.post("/api/requests/" + item["id"], json=body).raise_for_status()
            return owner.get("/api/requests/" + item["id"]).json()

        def prompts(item):
            asked.clear()
            done = run(item)
            assert done["events"][-1]["step"] == "finished"
            return done, list(asked)

        assert using() == ["Sample database"]
        listed = owner.get("/api/sources").json()
        assert [s["id"] for s in listed] == ["environment", "file"]
        assert all(set(s["capabilities"]) == set(listed[0]["capabilities"]) for s in listed)

        waiting = owner.post("/api/requests", json=GOAL).json()
        first, database_prompts = prompts(owner.post("/api/requests", json=GOAL).json())
        assert switch("file") == 200 and using() == ["CSV file"]
        assert owner.get("/api/providers").json()["source"] == "CSV file"
        checked = owner.post("/api/connect", json={"consent": True, "table": TABLE}).json()
        assert checked["read"] == "verified" and checked["tables"][0]["table"] == TABLE

        # The same agents get the same words, whatever the source.
        second, file_prompts = prompts(owner.post("/api/requests", json=GOAL).json())
        assert database_prompts and database_prompts == file_prompts
        receipts = [r["operations"]["Ingest"]["receipt"]["result"] for r in (first, second)]
        assert receipts[0]["sha256"] == receipts[1]["sha256"] == digest
        assert [r["lineage"]["source"] for r in receipts] == ["sample-database", "csv-file"]

        # An approval for one source never reads another. Switching back lets it run.
        asked.clear()
        held = run(waiting)
        assert "now uses CSV file" in held["events"][-1]["paused"]
        assert not held["operations"] and not asked
        assert switch("environment") == 200
        assert run(waiting)["events"][-1]["step"] == "finished"

        # The .env account is offered to the first workspace only.
        other = owner.post("/api/workspaces", json={"name": "Lab"}).json()["id"]
        with patch.dict(os.environ, TIGER_READ_DSN="d"):
            assert using() == ["Tiger Data"]
            assert switch("built-in") == 200 and using() == ["Sample database"]
            owner.headers["X-Workspace"] = other
            assert "Tiger Data" not in owner.get("/api/sources").text
            conn.execute("UPDATE connections SET provider='environment' WHERE workspace=%s AND kind='source'", (other,))
            assert using() == ["Sample database"]
        assert switch("environment") == switch("nope") == switch(None) == switch(["file"]) == 422
        assert switch("file") == 200 and using() == ["CSV file"]
        owner.headers["X-Workspace"] = MAIN
        assert using() == ["Sample database"]  # One workspace does not change another.

        # Members and viewers can look but not switch.
        token = owner.post("/api/invites", json={"role": "member"}).json()["token"]
        account = {"name": "bea", "password": "password of bea", "token": token}
        with TestClient(app, base_url="http://127.0.0.1:18180") as bea:
            assert bea.get("/api/sources").status_code == 401
            assert bea.post("/api/register", json=account).is_success
            bea.post("/api/login", json=account).raise_for_status()
            bea.headers["X-Workspace"] = MAIN
            assert bea.get("/api/sources").is_success
            assert bea.post("/api/sources", json={"id": "file"}).status_code == 403
            bea.headers["X-Workspace"] = other
            assert bea.get("/api/sources").status_code == 403

print("Contract, upgrade, switching, approval, lineage and unchanged agent prompts verified")
