"""An owner connects their own W&B account: connect, choose, test, use, change, replace, remove.

A small stand-in plays W&B, so this needs no account. To run the same story against a real
W&B server of your own, set WANDB_CHECK_SERVER to its address and WANDB_CHECK_KEY to the key
of an administrator there. It makes a new team, projects and a registry, and leaves them.
"""

import base64
import json
import os
from pathlib import Path
import secrets
import shutil
from unittest.mock import patch

import httpx

from scratch import database

server, admin = (os.environ.pop(n, None) for n in ("WANDB_CHECK_SERVER", "WANDB_CHECK_KEY"))
for name in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "TIGER_READ_DSN", "WANDB_API_KEY", "WANDB_PROJECT", "WANDB_COLLECTION"):
    os.environ.pop(name, None)
GOAL = {"goal": "Predict which subscribers will cancel in the next 30 days."}
TAG = secrets.token_hex(4)
TEAM, REGISTRY = "check-" + TAG, "models-" + TAG


class StandIn:
    """Answers like api/registry/remote.py, from memory."""

    organization = "server"

    def __init__(self):
        self.keys = [secrets.token_hex(20), secrets.token_hex(20)]
        self.projects = {name: dict(access="PRIVATE", id=name + "-1", readOnly=False) for name in ("churn", "other")}
        self.registry = dict(access="PRIVATE", id="r-1")
        self.versions, self.tasks = {}, []

    def set_access(self, name, access):
        (self.registry if name == REGISTRY else self.projects[name])["access"] = access

    def replace_project(self, name):
        self.projects[name] = dict(self.projects[name], id=name + "-2")

    def revoke(self, key):
        self.keys.remove(key)

    def look(self, place):
        from api.registry.account import Failed

        project = self.projects.get(place["project"]) if place["entity"] == TEAM else None
        if not project:
            raise Failed("project")
        if place["registry"] and place["registry"] != REGISTRY:
            raise Failed("registry")
        if place["registry"] and place["collection"] != "churn-models":
            raise Failed("collection")
        shared = bool(place["registry"])
        return dict(project=project["access"], project_id=project["id"], team=True,
                    organization=self.organization if shared else None,
                    registry=self.registry["access"] if shared else None,
                    registry_id=self.registry["id"] if shared else None)

    def call(self, key, action, seconds=60, **task):
        from api.registry.account import Failed

        self.tasks.append(action)
        if key not in self.keys:
            raise Failed("key")
        if action == "account":
            return dict(user="ann", entities=[TEAM])
        if action == "projects":
            return dict(entity=TEAM, team=True, projects=[dict(name=n, access=p["access"]) for n, p in self.projects.items()],
                        registries=[dict(name=REGISTRY, collections=["churn-models"])])
        place = task["place"]
        if action == "inspect":
            return self.look(place)
        if self.look(place) != task["approved"]:
            raise Failed("access")
        if action == "upload":
            name = f"{TEAM}/{place['project']}/{task['name']}"
            path = f"{name}:v{sum(v.startswith(name + ':') for v in self.versions)}"
            copy = Path("standin").resolve() / str(len(self.versions))
            shutil.copytree(task["folder"], copy)
            self.versions[path] = copy
            return dict(artifact=path, version=path, digest=path, run="https://wandb.example/run",
                        link="linked" if task["link"] else None)
        if action == "download":
            shutil.copytree(self.versions[task["receipt"]["artifact"]], task["folder"], dirs_exist_ok=True)
        return {}

    def damage(self, receipt):
        file = self.versions[receipt["artifact"]] / "model.pkl"
        file.write_bytes(b"changed")


class Real:
    """The same questions, asked of a W&B server."""

    def __init__(self):
        self.tasks = []
        found = self.ask("{ viewer { username teams { edges { node { name } } } } }")
        self.user = found["viewer"]["username"]
        self.ask("""mutation($t: String!, $u: String) { createTeam(input: {teamName: $t, teamAdminUserName: $u}) { entity { name } } }""",
                 t=TEAM, u=self.user)
        self.organization = self.ask("query($t: String!) { entity(name: $t) { organization { name } } }", t=TEAM)["entity"]["organization"]["name"]
        for name in ("churn", "other"):
            self.project(TEAM, name, "PRIVATE")
        self.project(self.organization, "wandb-registry-" + REGISTRY, "PRIVATE", allowAllArtifactTypesInRegistry=True)
        where = dict(entityName=self.organization, projectName="wandb-registry-" + REGISTRY)
        kind = self.ask("mutation($i: CreateArtifactTypeInput!) { createArtifactType(input: $i) { artifactType { id } } }",
                        i=dict(where, name="model"))["createArtifactType"]["artifactType"]["id"]
        self.ask("mutation($i: CreateArtifactPortfolioInput!) { createArtifactPortfolio(input: $i) { artifactCollection { id } } }",
                 i=dict(where, name="churn-models", artifactTypeID=kind))
        self.keys = [self.new_key(), self.new_key()]

    def ask(self, query, **values):
        token = base64.b64encode(f"api:{admin}".encode()).decode()
        reply = httpx.post(server + "/graphql", json=dict(query=query, variables=values),
                           headers={"Authorization": "Basic " + token}, timeout=30).json()
        assert not reply.get("errors"), reply
        return reply["data"]

    def project(self, entity, name, access, **more):
        self.ask("mutation($i: UpsertModelInput!) { upsertModel(input: $i) { model { id } } }",
                 i=dict(entityName=entity, name=name, access=access, **more))

    def new_key(self):
        return self.ask("""mutation { generateApiKey(input: {description: "check"}) { secretApiKey } }""")["generateApiKey"]["secretApiKey"]

    def set_access(self, name, access):
        if name == REGISTRY:
            self.project(self.organization, "wandb-registry-" + name, access)
        else:
            self.project(TEAM, name, access)

    def replace_project(self, name):
        found = self.ask("query($e: String!, $n: String!) { project(name: $n, entityName: $e) { id } }", e=TEAM, n=name)
        self.ask("mutation($i: String!) { deleteModel(input: {id: $i}) { success } }", i=found["project"]["id"])
        self.project(TEAM, name, "PRIVATE")

    def revoke(self, key):
        edges = self.ask("{ viewer { apiKeys { edges { node { id name } } } } }")["viewer"]["apiKeys"]["edges"]
        self.ask("mutation($i: String!) { deleteApiKey(input: {id: $i}) { success } }",
                 i=next(e["node"]["id"] for e in edges if e["node"]["name"] in key))

    def call(self, key, action, seconds=60, **task):
        self.tasks.append(action)
        return self.actual(key, action, seconds, **task)


def slow_answers():
    """W&B's cloud took almost a minute to show the value of a run that was just recorded."""
    from contextlib import nullcontext
    from types import SimpleNamespace as Some

    from wandb.apis.public.runs import RunNotFoundError

    from api.registry import remote

    missing = RunNotFoundError("Could not find run")
    active = Some(path="team/churn/1", url="link", log=lambda values: None)

    def track(shown, before={}):
        """The value is there after so many seconds. Until then the answer is something else."""
        clock = [0]

        def sleep(seconds):
            clock[0] += seconds

        def run(path):
            clock[0] += 1  # Asking takes time too.
            answer = before if clock[0] < shown else {"check": 1}
            if isinstance(answer, Exception):
                raise answer
            return Some(summary=answer)

        with (patch.object(remote, "guard"), patch.object(remote, "run", return_value=nullcontext(active)),
              patch.object(remote, "time", Some(sleep=sleep, monotonic=lambda: clock[0]))):
            try:
                assert remote.track(Some(run=run, flush=lambda: None), {}) == {"run": "link"}
                return clock[0]
            except remote.Problem as exc:
                assert str(exc) == "tracking"
                assert clock[0] < 140, "Must end before the limit of the whole task"

    assert track(0) == 1
    for before in ({}, missing):
        assert 90 <= track(90, before) < 100
        assert track(1000, before) is None, "Passed without the value"


slow_answers()
with database("password of the owner") as conn:
    from fastapi.testclient import TestClient
    from api import settings, setup, vault
    from api.db.store import MAIN, init
    from api.jobs.stages import Steps
    from api.main import app
    from api.registry import account

    init()
    setup.bundled()
    setup.first_model(settings.environment_kit(), settings.builtin_source(), settings.builtin_registry())
    served = json.loads(Path(".local/registration.json").read_text())
    Real.actual, account.SERVER = staticmethod(account.call), server
    world = Real() if server else StandIn()
    key, second = world.keys
    actual = Steps.invoke

    def invoke(self, name):
        """The real Register and Deploy. The other steps have their own checks."""
        if name == "Ingest":
            shutil.copy(self.kit.root / "source.csv", self.root)
        if name == "Version":
            shutil.copytree(self.kit.root / "snapshot", self.root / "snapshot")
        return actual(self, name) if name in ("Register", "Deploy") else {"rows": 1}

    with (
        TestClient(app, base_url="http://127.0.0.1:18180") as owner,
        TestClient(app, base_url="http://127.0.0.1:18180") as bea,
        patch.object(Steps, "invoke", invoke),
        patch.object(account, "call", world.call),
    ):
        owner.post("/api/login", json={"name": "owner", "password": "password of the owner"}).raise_for_status()
        owner.headers["X-Workspace"] = MAIN
        replies = []

        def call(path, body=None, client=owner):
            answer = client.post("/api/" + path, json=body or {})
            replies.append(answer.text)
            return answer

        def ok(path, body=None):
            answer = call(path, body)
            assert answer.is_success, (path, answer.text)
            return answer.json()

        def refused(path, body, status, words):
            answer = call(path, body)
            assert answer.status_code == status and words in answer.json()["detail"], answer.text

        def label():
            return owner.get("/api/providers").json()["registry"]

        def request():
            return ok("requests", GOAL)

        def finish(item):
            ok("requests/" + item["id"], {"consent": True, "digest": item["digest"]})
            return owner.get("/api/requests/" + item["id"]).json()

        def paused(item, words):
            assert words in item["events"][-1].get("paused", ""), item["events"][-1]

        def approve(place):
            seen = ok("wandb/look", place)
            return ok("wandb/place", {"place": seen["place"], "seen": seen["seen"], "consent": True})

        def check(name):
            return ok("wandb/test", {"name": name})["checks"][name]

        churn = dict(entity=TEAM, project="churn", registry=None, collection=None)
        linked = {**churn, "registry": REGISTRY, "collection": "churn-models"}
        assert owner.get("/api/wandb").json() == {"connected": False}
        for path in ("places", "look", "test", "use", "stop"):
            assert call("wandb/" + path, {**churn, "name": "tracking"}).status_code == 404

        # Keys that don't work change nothing.
        for bad in (None, 5, "", "short", "x" * 39, "a b" * 20, "é" * 40):
            refused("wandb", {"key": bad}, 422, "not a W&B API key")
        refused("wandb", {"key": "0" * 40}, 422, "rejected the API key")
        assert owner.get("/api/wandb").json() == {"connected": False}

        # Connect and look around. Nothing is used until a place and its audience are approved.
        assert ok("wandb", {"key": f"  {key}\n"})["place"] is None and label() == "Local registry"
        found = ok("wandb/places", {"entity": TEAM})
        assert {p["name"] for p in found["projects"]} == {"churn", "other"} and TEAM in found["entities"]
        assert dict(name=REGISTRY, collections=["churn-models"]) in found["registries"]
        refused("wandb/places", {"entity": "someone-else"}, 422, "can't use that team")
        for bad in ({}, {"entity": TEAM}, {**churn, "registry": REGISTRY}, {**churn, "project": "a/b"}, {**churn, "project": 5}):
            assert call("wandb/look", bad).status_code == 422
        refused("wandb/look", {**churn, "project": "missing"}, 422, "can't open that project")
        refused("wandb/look", {**linked, "registry": "missing"}, 422, "can't open that registry")
        refused("wandb/look", {**linked, "collection": "missing"}, 422, "no such collection")
        refused("wandb/test", {"name": "tracking"}, 409, "Choose a project")

        # The answer that is approved has to be the one that is true now.
        seen = ok("wandb/look", churn)
        assert seen["audience"] == dict(project=f"Everyone in the team {TEAM}", registry=None)
        assert call("wandb/place", {"place": churn, "seen": seen["seen"]}).status_code == 409
        world.set_access("churn", "USER_READ")
        refused("wandb/place", {"place": churn, "seen": seen["seen"], "consent": True}, 409, "has changed")
        assert ok("wandb/look", churn)["audience"]["project"] == "Anyone on the internet"
        world.set_access("churn", "ENTITY_READ")
        refused("wandb/look", churn, 422, "doesn't know")
        world.set_access("churn", "PRIVATE")
        assert approve(churn)["audience"]["project"] == f"Everyone in the team {TEAM}"
        assert label() == "Local registry"

        # Each of the four can be tried alone, and says so when it fails.
        refused("wandb/test", {"name": "download"}, 409, "upload test first")
        refused("wandb/test", {"name": "everything"}, 422, "Choose one")
        for name in account.CHECKS:
            assert check(name)["passed"], name
        world.set_access("churn", "USER_WRITE")
        failed = check("visibility")
        assert not failed["passed"] and "now visible to: Anyone on the internet, and they can add to it" in failed["note"]
        for name in ("tracking", "upload", "download"):
            assert "Review it first" in check(name)["note"]
        world.set_access("churn", "PRIVATE")
        assert check("visibility")["passed"] and check("upload")["passed"] and check("download")["passed"]

        # Uploading the model needs consent for this exact place.
        place = f"{TEAM}/churn"
        for body in ({}, {"consent": True}, {"consent": True, "target": f"{TEAM}/other"}, {"target": place}):
            assert call("wandb/use", body).status_code == 403
        waiting_local = request()
        used = ok("wandb/use", {"consent": True, "target": place})
        assert used["current"] and used["model"]["artifact"] == f"{TEAM}/churn/workspace-churn:v0" and label() == "Connected W&B"
        assert owner.get("/api/requests").is_success and settings.kit(MAIN) == settings.starter()
        checked = ok("connect", {"consent": True, "table": "rehearsal.subscriptions"})["tracking"]
        assert checked == dict(login=True, project=place, visibility="as approved")

        # An approval for the local registry doesn't reach the account.
        paused(finish(waiting_local), "now uses Connected W&B")

        # A run downloads the account's copy and checks it against the model in use.
        world.tasks.clear()
        done = finish(request())
        assert done["events"][-1]["step"] == "finished", done["events"][-1]
        assert done["plan"]["registers_in"] == place and "download" in world.tasks and "upload" not in world.tasks
        register, deploy = (done["operations"][n]["receipt"]["result"] for n in ("Register", "Deploy"))
        assert register["version"] == deploy["live"] == used["model"]["artifact"] != served["artifact"]
        assert register["files"] == len(served["hashes"])

        # A change of who can see it stops runs before they download, until an owner approves it.
        world.set_access("churn", "USER_READ")
        world.tasks.clear()
        held = finish(waiting := request())
        paused(held, "now visible to: Anyone on the internet")
        assert "Register" not in held["operations"] and "download" not in world.tasks
        refused("wandb/use", {"consent": True, "target": place}, 409, "now visible to")
        assert approve(churn)["current"]  # The model and the earlier approvals stay.
        assert finish(waiting)["events"][-1]["step"] == "finished"
        world.set_access("churn", "PRIVATE")
        assert "now visible to: Everyone in the team" in check("visibility")["note"]
        approve(churn)

        # A new key for the same place keeps approvals. A key that fails leaves the old one.
        waiting = request()
        before = conn.execute("SELECT secret FROM credentials").fetchone()
        refused("wandb", {"key": "1" * 40}, 422, "still uses the earlier key")
        assert conn.execute("SELECT secret FROM credentials").fetchone() == before
        replaced = ok("wandb", {"key": second})
        assert replaced["current"] and replaced["target"] == place and replaced["checks"] == {}
        assert conn.execute("SELECT count(*) FROM credentials").fetchone() == (1,)
        world.revoke(key)
        assert finish(waiting)["events"][-1]["step"] == "finished"
        assert all(check(name)["passed"] for name in account.CHECKS)

        # The key is encrypted, and bound to its workspace.
        stored = str(conn.execute("SELECT * FROM credentials").fetchall())
        assert key not in stored and second not in stored
        lab = ok("workspaces", {"name": "Lab"})["id"]
        conn.execute("INSERT INTO credentials SELECT %s, provider, secret, settings, author FROM credentials", (lab,))
        owner.headers["X-Workspace"] = lab
        refused("wandb/places", {}, 409, "Enter it again")
        assert ok("wandb/disconnect") == {"connected": False}
        owner.headers["X-Workspace"] = MAIN

        # Another place, with a registry, needs its own approval and its own upload.
        waiting = request()
        assert approve(linked)["model"] is None and label() == "Local registry"
        shown = owner.get("/api/wandb").json()
        assert shown["audience"]["registry"] == f"Everyone in the organization {world.organization}"
        used = ok("wandb/use", {"consent": True, "target": f"{place}, {REGISTRY}/churn-models"})
        assert used["model"]["link"]
        paused(finish(waiting), "another place in it")
        assert finish(request())["events"][-1]["step"] == "finished"
        world.set_access(REGISTRY, "USER_READ")
        paused(finish(waiting := request()), f"registry {REGISTRY} was approved for")
        world.set_access(REGISTRY, "PRIVATE")
        assert finish(waiting)["events"][-1]["step"] == "finished"

        # Changed files are never accepted as the model.
        if not server:
            world.damage(vault.find(MAIN, "wandb")["settings"]["model"])
            broken = finish(request())
            assert broken["operations"]["Register"]["receipt"]["error"] == "ValueError"

        # A different project under the same name is not the approved one.
        world.replace_project("churn")
        paused(finish(request()), "replaced by another one with the same name")
        assert approve(linked)["model"] is None and label() == "Local registry"

        # Turning it off and on again needs no second upload.
        other = {**churn, "project": "other"}
        approve(other)
        ok("wandb/use", {"consent": True, "target": f"{TEAM}/other"})
        assert not ok("wandb/stop")["current"] and label() == "Local registry"
        world.tasks.clear()
        assert ok("wandb/use", {"consent": True, "target": f"{TEAM}/other"})["current"] and "upload" not in world.tasks

        # Two owners at once: the slower one does not overwrite the newer choice.
        at = vault.find(MAIN, "wandb")["at"]
        approve(other)
        assert not vault.change(MAIN, "wandb", {}, at)

        # Members see the state and change nothing. Other workspaces see nothing.
        token = ok("invites", {"role": "member"})["token"]
        person = {"name": "bea", "password": "password of bea", "token": token}
        assert bea.get("/api/wandb").status_code == 401
        assert bea.post("/api/register", json=person).is_success
        bea.post("/api/login", json=person).raise_for_status()
        bea.headers["X-Workspace"] = MAIN
        assert bea.get("/api/wandb").json()["target"] == f"{TEAM}/other"
        for path in ("", "/places", "/look", "/place", "/test", "/use", "/stop", "/disconnect"):
            assert call("wandb" + path, {}, bea).status_code == 403
        bea.headers["X-Workspace"] = lab
        assert bea.get("/api/wandb").status_code == 403

        # Removing it stops a run that was approved, and an object made before can't go on.
        waiting, stale = request(), settings.registry(MAIN)
        assert ok("wandb/disconnect") == {"connected": False} and label() == "Local registry"
        assert conn.execute("SELECT count(*) FROM credentials").fetchone() == (0,)
        world.tasks.clear()
        paused(finish(waiting), "now uses Local registry")
        assert "connection was changed" in stale.blocked(served) and not world.tasks
        assert finish(request())["events"][-1]["step"] == "finished"
        ok("wandb", {"key": second})
        assert label() == "Local registry"  # Not back by itself.

        # A lost encryption file asks for the key again, and a revoked key is reported.
        vault.KEY.unlink()
        refused("wandb/places", {}, 409, "Enter it again")
        ok("wandb", {"key": second})
        world.revoke(second)
        refused("wandb/places", {}, 422, "rejected the API key")

        assert not any(k in r for r in replies for k in (key, second))

print("Connect, choose, four tests, visibility changes, replacing and removing verified",
      "on a real W&B server" if server else "with a stand-in for W&B")
