"""A workspace's own W&B account, connected by its owner in the app.

The owner approves one place, and who can see it. That is compared with W&B again before
every upload and download, so a project that became public is never used by surprise.
"""

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, HTTPException

from api import settings, vault
from api.db.connection import db
from api.registry.models import Registry, hashes, verify
from api.registry.remote import NAME, TEST
from api.workspaces import Access, member, owner

router = APIRouter()
log = logging.getLogger(__name__)
PROVIDER = "wandb"
SERVER = None  # The W&B library's own default, which is W&B's cloud.
KEY = re.compile(r"[A-Za-z0-9_-]{40,200}")
CHECKS = ("tracking", "upload", "download", "visibility")
# Needed to reach the internet from some networks. Nothing else of the app's settings is passed on.
NETWORK = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
           "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")
PROBLEMS = {
    "key": "W&B rejected the API key.",
    "unreachable": "W&B did not answer. Try again.",
    "slow": "W&B took too long to answer. Try again.",
    "denied": "This key isn't allowed to do that in W&B.",
    "entity": "This key can't use that team.",
    "project": "This key can't open that project.",
    "read-only": "This key can only read that project, so nothing can be uploaded.",
    "registry": "This key can't open that registry.",
    "registry read-only": "This key can only read that registry, so nothing can be added to it.",
    "collection": "That registry has no such collection for models.",
    "tracking": "W&B recorded the test run but didn't show its value yet. Try again in a minute.",
    "link": "W&B stored the model but didn't add it to the registry.",
    "access": "Who can see it has changed in W&B. Review it first.",
    "version": "W&B returned another version than the one that was uploaded.",
    "contents": "The downloaded files are not the ones that were uploaded.",
    "model": "The model in use has changed. Choose to use this account again, which uploads it.",
    "gone": "The connection was changed. Reload the page.",
    "locked": "The saved key can't be opened any more. Enter it again.",
}


class Failed(Exception):
    """Something W&B or this module refused, as one of the codes above."""

    def __str__(self):
        return PROBLEMS.get(self.args[0], "W&B could not do that.")


def call(key, action, seconds=60, **task):
    """Do one task in its own process. See api/registry/remote.py."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as home:
        env = {name: os.environ[name] for name in ("PATH", *NETWORK) if name in os.environ}
        env.update(HOME=home, WANDB_DIR=home, WANDB_SILENT="true", WANDB_ERROR_REPORTING="false",
                   PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        if SERVER:
            env["WANDB_BASE_URL"] = SERVER
        worker = subprocess.Popen([sys.executable, "-m", "api.registry.remote"], cwd=home, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True)
        try:
            out, _ = worker.communicate(json.dumps(dict(task, key=key, action=action)).encode(), seconds)
            reply = json.loads(out)
        except subprocess.TimeoutExpired:
            raise Failed("slow") from None
        except ValueError:
            raise Failed("other") from None
        finally:
            try:  # The library starts a helper process, which must not outlive this task.
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker.wait()
    if "problem" in reply:
        if "kind" in reply:  # Only the type. The text can repeat private values.
            log.warning("W&B task %s failed: %s", action, reply["kind"])
        raise Failed(reply["problem"])
    return reply["answer"]


def target(saved):
    """Which place an approval covers. A new key for the same place keeps it."""
    place = saved.get("place")
    if not place:
        return None
    path = f"{place['entity']}/{place['project']}"
    return f"{path}, {place['registry']}/{place['collection']}" if place["registry"] else path


def audience(place, seen):
    """Who can see the place, in words. None for a visibility this app does not know."""
    own = f"Everyone in the team {place['entity']}" if seen["team"] else f"Only the account {place['entity']}"
    everyone = {"USER_WRITE": "Anyone on the internet, and they can add to it", "USER_READ": "Anyone on the internet"}
    people = {**everyone, "PRIVATE": own, "RESTRICTED": "Only people invited to the project"}
    result = dict(project=people.get(seen["project"]), registry=None)
    if place["registry"]:
        shared = {**everyone, "PRIVATE": f"Everyone in the organization {seen['organization']}",
                  "RESTRICTED": "Only people invited to the registry"}
        result["registry"] = shared.get(seen["registry"])
    return result


def difference(place, approved, seen):
    """What changed since the approval, or None."""
    if approved == seen:
        return None
    before, now = audience(place, approved), audience(place, seen)
    names = dict(project=f"{place['entity']}/{place['project']}", registry=f"The registry {place['registry']}")
    for kind, name in names.items():
        if approved[kind + "_id"] != seen[kind + "_id"]:
            return f"{name} was replaced by another one with the same name."
        if before[kind] != now[kind]:
            return f"{name} was approved for: {before[kind]}. It is now visible to: {now[kind] or 'unknown'}."
    return PROBLEMS["access"]


class Connected(Registry):
    """The place an owner chose. The key is read for each task, so a removed or replaced one
    is never used again, and an approval never reaches another place."""

    label = "Connected W&B"

    def __init__(self, workspace, saved):
        self.workspace, self.saved = workspace, saved
        self.place, self.target = saved["place"], target(saved)
        self.project = f"{self.place['entity']}/{self.place['project']}"
        self.visibility = "organization" if self.place["registry"] else "project"

    def call(self, action, seconds=60, **task):
        found = unseal(self.workspace)
        if target(found[1]) != self.target:
            raise Failed("gone")
        return call(found[0]["key"], action, seconds, place=self.place, approved=self.saved["approved"], **task)

    def readiness(self):
        try:
            return dict(login=True, project=self.project, visibility=self.changed() or "as approved")
        except Failed as exc:
            return dict(login="unknown", project=self.project, error=str(exc))

    def changed(self):
        return difference(self.place, self.saved["approved"], self.call("inspect"))

    def blocked(self, served):
        """Why a run can't use this place now, or None."""
        try:
            self.receipt(served)
            return self.changed()
        except Failed as exc:
            return str(exc)

    def receipt(self, served):
        """The uploaded copy of the model in use. It has the same bytes and another name."""
        saved = self.saved["model"]
        if saved["hashes"] != served["hashes"]:
            raise Failed("model")
        return saved

    def publish(self, folder, metadata, visibility):
        if visibility != self.visibility:
            raise PermissionError("Only the approved place can be used")
        contents = hashes(folder)
        answer = self.call(
            "upload", 300, name=NAME, type="model", folder=str(Path(folder).resolve()), link=bool(self.place["registry"]),
            metrics={k: v for k, v in metadata["report"]["test"].items() if isinstance(v, (int, float))},
            metadata=dict(metadata, visibility=visibility, hashes=contents))
        return dict(answer, hashes=contents, visibility=visibility, collection=self.place["collection"])

    def fetch(self, receipt, destination):
        shutil.rmtree(destination, ignore_errors=True)
        Path(destination).mkdir(parents=True)
        self.call("download", 300, receipt=receipt, folder=str(Path(destination).resolve()))
        verify(destination, receipt, self.project)


def unseal(workspace):
    try:
        found = vault.unseal(workspace, PROVIDER)
    except vault.Locked:
        raise Failed("locked") from None
    if not found:
        raise Failed("gone")
    return found


def current(workspace):
    found = vault.find(workspace, PROVIDER)
    if not found:
        raise HTTPException(404, "No W&B account is connected.")
    return found


def chosen(workspace):
    found = current(workspace)
    if "place" not in found["settings"]:
        raise HTTPException(409, "Choose a project first.")
    return found


def now():
    return datetime.now(timezone.utc).isoformat()


def refuse(exc):
    return HTTPException(409 if exc.args[0] in ("gone", "locked", "access") else 422, str(exc))


def change(workspace, found, **values):
    if not vault.change(workspace, PROVIDER, {**found["settings"], **values}, found["at"]):
        raise refuse(Failed("gone"))


def state(workspace):
    found = vault.find(workspace, PROVIDER)
    if not found:
        return {"connected": False}
    saved = found["settings"]
    result = dict(connected=True, by=found["author"], since=saved["since"], user=saved["user"], place=None,
                  checks=saved.get("checks", {}), current=settings.chosen_registry(workspace) == PROVIDER)
    if "place" in saved:
        result.update(place=saved["place"], target=target(saved), audience=audience(saved["place"], saved["approved"]),
                      model=saved.get("model") and {k: saved["model"][k] for k in ("artifact", "run", "link")})
    return result


@router.get("/api/wandb")
def show(access: Access = Depends(member)):
    return state(access.workspace)


@router.post("/api/wandb")
def connect(body: dict, access: Access = Depends(owner)):
    """Connect an account, or replace its key. The saved key stays until the new one works."""
    key = body.get("key")
    key = key.strip() if isinstance(key, str) else ""
    if not KEY.fullmatch(key):
        raise HTTPException(422, "That is not a W&B API key. It has at least 40 letters and digits.")
    found = vault.find(access.workspace, PROVIDER)
    old = found["settings"] if found else {}
    try:
        saved = {**old, "user": call(key, "account")["user"], "since": now(), "checks": {}}
        if "place" in old:
            call(key, "inspect", place=old["place"])
    except Failed as exc:
        kept = f" {target(old) or 'The account'} still uses the earlier key." if found else ""
        raise HTTPException(422, str(exc) + kept) from None
    vault.save(access.workspace, PROVIDER, dict(key=key), saved, access.user)
    return state(access.workspace)


@router.post("/api/wandb/places")
def places(body: dict, access: Access = Depends(owner)):
    """The teams this key can use, with the projects and registries of one of them."""
    current(access.workspace)
    try:
        key = unseal(access.workspace)[0]["key"]
        entities = call(key, "account")["entities"]
        entity = body.get("entity") or next(iter(entities), None)
        if entity not in entities:
            raise Failed("entity")
        return dict(call(key, "projects", entity=entity), entities=entities)
    except Failed as exc:
        raise refuse(exc) from None


def asked(body):
    place = {k: body.get(k) or None for k in ("entity", "project", "registry", "collection")}
    if any(v is not None and (not isinstance(v, str) or len(v) > 200 or "/" in v or ":" in v) for v in place.values()):
        raise HTTPException(422, "Choose from the list.")
    if not place["entity"] or not place["project"] or bool(place["registry"]) != bool(place["collection"]):
        raise HTTPException(422, "Choose a project, and a collection if you choose a registry.")
    return place


def seen_now(workspace, place):
    current(workspace)
    try:
        seen = call(unseal(workspace)[0]["key"], "inspect", place=place)
    except Failed as exc:
        raise refuse(exc) from None
    people = audience(place, seen)
    if not people["project"] or (place["registry"] and not people["registry"]):
        raise HTTPException(422, "W&B reports a visibility that this app doesn't know, so it can't be used.")
    return seen, people


@router.post("/api/wandb/look")
def look(body: dict, access: Access = Depends(owner)):
    """Who can see a place now. The answer has to be sent back to approve it."""
    place = asked(body)
    seen, people = seen_now(access.workspace, place)
    return dict(place=place, seen=seen, audience=people)


@router.post("/api/wandb/place")
def choose(body: dict, access: Access = Depends(owner)):
    """Approve a place together with who can see it. Also used after that changed in W&B."""
    place = asked(body.get("place") if isinstance(body.get("place"), dict) else {})
    found = current(access.workspace)
    seen, _ = seen_now(access.workspace, place)
    if body.get("consent") is not True or body.get("seen") != seen:
        raise HTTPException(409, "Who can see it has changed. Look at it again.")
    old = found["settings"]
    kept = dict(old)
    ids = ("project_id", "registry_id")
    if old.get("place") != place or any(old["approved"][k] != seen[k] for k in ids):
        for name in ("model", "test", "checks"):
            kept.pop(name, None)
    kept["checks"] = {k: v for k, v in kept.get("checks", {}).items() if k != "visibility"}
    if not vault.change(access.workspace, PROVIDER, {**kept, "place": place, "approved": seen}, found["at"]):
        raise refuse(Failed("gone"))
    settings.settle_registry(access.workspace)
    return state(access.workspace)


@router.post("/api/wandb/test")
def test(body: dict, access: Access = Depends(owner)):
    """Try one thing. A failure is an answer too, and is kept until the next try."""
    name = body.get("name")
    if name not in CHECKS:
        raise HTTPException(422, "Choose one of the tests.")
    found = chosen(access.workspace)
    saved = found["settings"]
    if name == "download" and "test" not in saved:
        raise HTTPException(409, "Run the upload test first. This one downloads what it uploaded.")
    account, extra = Connected(access.workspace, saved), {}
    try:
        if name == "visibility":
            note = account.changed()
        elif name == "tracking":
            note = None
            account.call("track", 200)
        else:
            with TemporaryDirectory() as folder:
                if name == "upload":
                    # New contents each time, or W&B would answer with the earlier version.
                    (Path(folder) / "check.txt").write_text(secrets.token_hex(16))
                    answer = account.call("upload", 180, name=TEST, type=TEST, folder=folder, metadata={}, link=False)
                    extra["test"] = dict(answer, hashes=hashes(Path(folder)))
                else:
                    account.call("download", 180, receipt=saved["test"], folder=folder)
                    if hashes(Path(folder)) != saved["test"]["hashes"]:
                        raise Failed("contents")
            note = None
    except Failed as exc:
        if exc.args[0] in ("gone", "locked"):
            raise refuse(exc) from None
        note = str(exc)
    result = dict(passed=note is None, note=note, at=now())
    change(access.workspace, found, checks={**saved.get("checks", {}), name: result}, **extra)
    return state(access.workspace)


@router.post("/api/wandb/use")
def use(body: dict, access: Access = Depends(owner)):
    """Upload the model in use to the approved place, check the copy, and use it for new runs."""
    found = chosen(access.workspace)
    saved = found["settings"]
    if body.get("consent") is not True or body.get("target") != target(saved):
        raise HTTPException(403, "Allow the upload to this place first.")
    starter, local = settings.starter(), settings.builtin_registry()
    if not settings.ready(starter):
        raise HTTPException(503, "The first model is still being prepared. Try again in a minute.")
    served = json.loads((starter.root / "registration.json").read_text())
    account = Connected(access.workspace, saved)
    try:
        if "model" in saved and saved["model"]["hashes"] == served["hashes"]:
            note = account.changed()
            if note:
                raise HTTPException(409, note)
        else:
            with TemporaryDirectory() as folder:
                bundle, copy = Path(folder) / "bundle", Path(folder) / "copy"
                local.fetch(served, bundle)
                metadata = json.loads((local.root / (served["version"] + ".json")).read_text())
                receipt = account.publish(bundle, metadata, account.visibility)
                account.fetch(receipt, copy)
            change(access.workspace, found, model=receipt)
    except Failed as exc:
        raise refuse(exc) from None
    with db() as conn:
        # Only if the account is still there. It may have been removed during the upload.
        conn.execute(
            """INSERT INTO connections SELECT workspace, 'registry', provider FROM credentials
               WHERE workspace=%s AND provider=%s
               ON CONFLICT(workspace,kind) DO UPDATE SET provider=excluded.provider""",
            (access.workspace, PROVIDER))
    settings.settle_registry(access.workspace)
    return state(access.workspace)


@router.post("/api/wandb/stop")
def stop(access: Access = Depends(owner)):
    """Go back to the default registry. The account stays connected."""
    current(access.workspace)
    with db() as conn:
        conn.execute("UPDATE connections SET provider=%s WHERE workspace=%s AND kind='registry'",
                     (settings.default_registry(access.workspace), access.workspace))
    return state(access.workspace)


@router.post("/api/wandb/disconnect")
def disconnect(access: Access = Depends(owner)):
    """Delete the key. What was uploaded stays in W&B."""
    vault.forget(access.workspace, PROVIDER)
    settings.settle_registry(access.workspace)
    return state(access.workspace)
