"""Two people, two workspaces: neither can reach the other's data by any route.

Also upgrades a database from before workspaces existed. Uses a temporary database.
"""

import json
import os
from pathlib import Path
from unittest.mock import patch

from scratch import database

for name in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "TIGER_READ_DSN", "WANDB_API_KEY", "WANDB_PROJECT"):
    os.environ.pop(name, None)
GOAL = {"goal": "Predict which subscribers will cancel in the next 30 days."}
OLD, OLD_PLAN = "0" * 32, {"goal": "30-day cancellation", "steps": [{"name": "Ingest"}]}

with database("password of the owner") as conn:
    from fastapi.testclient import TestClient
    from api import settings
    from api.connectors.model import Paid
    from api.db import store
    from api.db.store import MAIN, fingerprint
    from api.jobs import execute as execution, routes
    from api.jobs.stages import Steps
    from api.main import app

    # What an earlier version leaves behind.
    conn.execute("""
        CREATE TABLE requests(id text PRIMARY KEY, plan jsonb NOT NULL, approval text, allowance int DEFAULT 0);
        CREATE TABLE events(seq bigserial PRIMARY KEY, request text REFERENCES requests,
          at timestamptz DEFAULT now(), data jsonb);
        CREATE TABLE operations(id text PRIMARY KEY, request text REFERENCES requests, step text, cost int,
          status text, receipt jsonb);
        CREATE TABLE calls(id text PRIMARY KEY, request text, cost bigint, confirmed bool);
        CREATE TABLE owner_sessions(token_hash text PRIMARY KEY, expires timestamptz NOT NULL);
        """)
    conn.execute(
        "INSERT INTO requests VALUES(%s,%s,%s,0)", (OLD, json.dumps(OLD_PLAN), fingerprint(OLD_PLAN))
    )
    conn.execute("INSERT INTO events(request,data) VALUES(%s,%s)", (OLD, json.dumps({"step": "created"})))
    conn.execute("INSERT INTO calls VALUES('a',%s,700,true),('b','an evaluation',300,true)", (OLD,))
    Path(".local/registration.json").write_text("{}")
    Path(".local/active.json").write_text(json.dumps({"slot": 18501, "version": "v"}))

    def person(name, password):
        c = TestClient(app, base_url="http://127.0.0.1:18180")
        c.post("/api/login", json={"name": name, "password": password}).raise_for_status()
        return c

    def into(client, workspace):
        client.headers["X-Workspace"] = workspace
        return client

    def ran(self, name):
        """Stands in for the real step, and records which workspace it ran in."""
        trace.append((name, self.workspace, str(self.root)))
        return {"rows": 1}

    trace = []
    with (
        TestClient(app, base_url="http://127.0.0.1:18180") as visitor,
        patch.object(Steps, "invoke", ran),
    ):
        owner = into(person("owner", "password of the owner"), MAIN)
        store.init()  # Running the upgrade again changes nothing.
        assert owner.get("/api/requests").json() == [OLD]
        assert owner.get("/api/requests/" + OLD).json()["plan"] == OLD_PLAN
        assert owner.get("/api/providers").json()["spent"] == 0.0007
        with conn.transaction():
            assert store.permitted(conn, OLD)

        # Accounts exist only by invite, and an invite works once.
        account = {"name": "bea", "password": "password of bea"}
        assert visitor.post("/api/register", json={**account, "token": "guess"}).status_code == 404
        token = owner.post("/api/invites", json={"role": "viewer"}).json()["token"]
        short = {"name": "bea", "password": "short", "token": token}
        assert visitor.post("/api/register", json=short).status_code == 422
        taken = {"name": "owner", "password": "password of the owner", "token": token}
        assert visitor.post("/api/register", json=taken).status_code == 409
        assert visitor.post("/api/register", json={**account, "token": token}).is_success
        again = {"name": "cy", "password": "password of cy", "token": token}
        assert visitor.post("/api/register", json=again).status_code == 404
        bea = into(person("bea", "password of bea"), MAIN)

        # A viewer reads and changes nothing.
        assert bea.get("/api/requests").json() == [OLD]
        for path, body in [
            ("requests", GOAL),
            ("requests/" + OLD, {"revoke": True}),
            ("connect", {}),
            ("predict", [{}]),
            ("invites", {"role": "owner"}),
            ("invites/cancel", {"id": "x"}),
            ("members", {"name": "bea", "role": "owner"}),
            ("members", {"name": "owner", "role": None}),
        ]:
            assert bea.post("/api/" + path, json=body).status_code == 403, path
        assert bea.post("/api/workspaces", json={"name": "x", "share_ai": True}).status_code == 403

        # Bea's own workspace, and a run in it.
        own = bea.post("/api/workspaces", json={"name": "Bea's"}).json()["id"]
        into(bea, own)
        assert bea.get("/api/requests").json() == []
        theirs = bea.post("/api/requests", json=GOAL).json()
        key = theirs["id"]
        consent = {"consent": True, "digest": theirs["digest"]}

        # The platform owner is a stranger there. So is a visitor, everywhere.
        reads = ["requests", "requests/" + key, f"requests/{key}/report", "members", "providers", "invites"]
        writes = [
            ("requests", GOAL),
            ("requests/" + key, consent),
            ("requests/" + key, {"revoke": True}),
            ("connect", {"consent": True, "table": "rehearsal.subscriptions"}),
            ("predict", [{}]),
            ("invites", {"role": "owner"}),
            ("invites/cancel", {"id": "x"}),
            ("members", {"name": "owner", "role": "owner"}),
        ]
        into(visitor, own)
        for workspace, expected in [(own, 403), ("no-such-workspace", 403), ("", 400)]:
            into(owner, workspace)
            for path in reads:
                assert owner.get("/api/" + path).status_code == expected, path
                assert visitor.get("/api/" + path).status_code == 401, path
            for path, body in writes:
                assert owner.post("/api/" + path, json=body).status_code == expected, path
                assert visitor.post("/api/" + path, json=body).status_code == 401, path
        # Naming a workspace you are in does not open a request from another one.
        into(owner, MAIN)
        for path in reads[1:3]:
            assert owner.get("/api/" + path).status_code == 404
        for path, body in writes[1:3]:
            assert owner.post("/api/" + path, json=body).status_code == 404
        into(bea, own)
        assert bea.get("/api/requests/" + OLD).status_code == 404
        assert OLD not in bea.get("/api/requests").text

        # The job runs in the workspace of its request, wherever its files go.
        assert not trace
        assert bea.post("/api/requests/" + key, json=consent).is_success
        assert len(trace) == 12
        assert {row[1:] for row in trace} == {(own, f".local/workspaces/{own}/requests/{key}")}
        done = bea.get("/api/requests/" + key).json()
        assert done["events"][-1]["step"] == "finished" and done["events"][0]["by"] == "bea"

        # A job stops once the person who approved it loses access.
        token = bea.post("/api/invites", json={"role": "member"}).json()["token"]
        assert owner.post("/api/join", json={"token": token}).is_success
        into(owner, own)
        second = owner.post("/api/requests", json=GOAL).json()
        trace.clear()

        def remove(self, name):
            assert bea.post("/api/members", json={"name": "owner", "role": None}).is_success
            return ran(self, name)

        with patch.object(Steps, "invoke", remove):
            digest = {"consent": True, "digest": second["digest"]}
            owner.post("/api/requests/" + second["id"], json=digest)
        assert len(trace) == 1
        assert owner.get("/api/requests").status_code == 403
        halted = bea.get("/api/requests/" + second["id"]).json()
        assert halted["events"][-1]["paused"] == "Approver no longer has access"
        try:
            execution.execute(second["id"], "Validate", None)
            raise AssertionError("Ran without a valid approver")
        except PermissionError:
            pass
        # Bea can take it over.
        assert bea.post("/api/requests/" + second["id"], json=digest).is_success
        assert bea.get("/api/requests/" + second["id"]).json()["events"][-1]["step"] == "finished"

        # Open invites are listed for owners, can be cancelled, and stay in their workspace.
        token = bea.post("/api/invites", json={"role": "member"}).json()["token"]
        (listed,) = bea.get("/api/invites").json()
        assert token not in str(listed) and listed["role"] == "member"
        assert owner.post("/api/join", json={"token": listed["id"]}).status_code == 404
        into(owner, MAIN)
        assert owner.get("/api/invites").json() == []
        cancel = {"id": listed["id"]}
        assert owner.post("/api/invites/cancel", json=cancel).status_code == 404
        assert bea.post("/api/invites/cancel", json=cancel).is_success
        assert owner.post("/api/join", json={"token": token}).status_code == 404

        # An invite dies with its author's ownership. The last owner cannot leave.
        assert bea.post("/api/members", json={"name": "bea", "role": None}).status_code == 409
        assert bea.post("/api/members", json={"name": "bea", "role": "viewer"}).status_code == 409
        into(owner, MAIN)
        assert owner.post("/api/members", json={"name": "owner", "role": None}).status_code == 409
        assert owner.post("/api/members", json={"name": "bea", "role": "owner"}).is_success
        into(bea, MAIN)
        token = bea.post("/api/invites", json={"role": "owner"}).json()["token"]
        assert owner.post("/api/members", json={"name": "bea", "role": None}).is_success
        assert bea.get("/api/requests").status_code == 403
        assert bea.post("/api/join", json={"token": token}).status_code == 404

        # Accounts and money. .env accounts are for the first workspace unless shared.
        with patch.dict(os.environ, GROQ_API_KEY="k", TIGER_READ_DSN="d", WANDB_API_KEY="k", WANDB_PROJECT="a/b"):
            shared = owner.post("/api/workspaces", json={"name": "Lab", "share_ai": True})
            assert shared.status_code == 503  # The built-in model is not there yet.
            Path(".local/builtin").mkdir()
            Path(".local/builtin/registration.json").write_text("{}")
            shared = owner.post("/api/workspaces", json={"name": "Lab", "share_ai": True}).json()["id"]

            def choices(workspace):
                return (
                    settings.source(workspace).label,
                    settings.registry(workspace).label,
                    settings.model(workspace).name,
                    settings.kit(workspace).slot,
                )

            builtin = ("Sample database", "Local registry")
            assert choices(MAIN) == ("Tiger Data", "W&B", "openai/gpt-oss-120b", 18501)
            assert choices(own) == (*builtin, "offline-rules", 18502)
            assert choices("no-such-workspace") == choices(own)
            assert choices(shared) == (*builtin, "openai/gpt-oss-120b", 18502)

        class Costly(Paid):
            max_tokens, output_price = 1, 600_000

            def complete(self, prompt):
                return "ok", 0, 1

        def denied(request):
            try:
                Costly().ask("", request)
            except PermissionError as exc:
                return str(exc)

        in_shared = store.create(OLD_PLAN, shared, "owner")
        assert denied(in_shared) is None  # 0.60 of 1.00
        assert denied(in_shared) == "Workspace allowance exhausted"
        assert all(denied(OLD) is None for _ in range(7))  # 4.80 in total
        assert denied(OLD) == "Allowance exhausted"
        assert into(owner, shared).get("/api/providers").json()["spent"] == 0.6
        assert into(bea, own).get("/api/providers").json()["spent"] == 0

        # Predictions are counted per workspace, and strangers are not counted at all.
        from prometheus_client import REGISTRY

        def counted(status, workspace):
            labels = dict(status=status, workspace=workspace)
            return REGISTRY.get_sample_value("prediction_requests_total", labels)

        before = counted("403", own)
        with patch("api.serving.local.MLflow.predict", return_value=[0]):
            assert bea.post("/api/predict", json=[{}]).is_success
            assert into(owner, own).post("/api/predict", json=[{}]).status_code == 403
        assert counted("200", own) == 1 and counted("200", MAIN) is None
        assert counted("403", own) == before

print("Upgrade, invites, roles, direct access, background jobs, spending and metrics isolated")
