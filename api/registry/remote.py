"""One conversation with W&B, in a process of its own.

The W&B library keeps one login for the whole process, and the app serves many workspaces.
So each task starts this file with one key, an empty home folder and no other settings.
It reads a task from standard input and prints one JSON answer. Nothing else is reported,
because messages from W&B can repeat private values.
"""

import json
import os
from pathlib import Path
import sys
import time

NAME = "workspace-churn"  # The registered model.
TEST = "connection-check"  # What the tests in the app upload.
PROJECT = """query($entity: String!, $project: String!) {
  project(name: $project, entityName: $entity) { internalId access readOnly }
  entity(name: $entity) { isTeam organization { name orgEntity { name } } }
}"""
PROJECTS = """query($entity: String!, $cursor: String) {
  models(entityName: $entity, first: 100, after: $cursor) {
    pageInfo { endCursor hasNextPage } edges { node { name access readOnly isRegistryProject } }
  }
}"""
COLLECTION = """query($entity: String!, $project: String!, $name: String!) {
  project(name: $project, entityName: $entity) { artifactCollection(name: $name) { __typename } }
}"""
MOST = 1000
PATIENCE = 120  # Seconds. W&B's cloud took almost 60 to show the value of a new run.


class Problem(Exception):
    """The answer is one of the codes that api/registry/account.py explains."""


def connect(task):
    import wandb
    from wandb.errors import AuthenticationError

    try:
        api = wandb.Api(dict(entity="", project=""), timeout=15, api_key=task["key"])
        api.viewer
        return api
    except AuthenticationError as exc:
        # No connection arrives as this error too. An unknown key is named in the text, a
        # deleted one only has the status of the answer.
        status = getattr(getattr(exc.__cause__, "response", None), "http_status", None)
        rejected = exc.__cause__ is None or status in (401, 403) or "invalid credentials" in str(exc)
        raise Problem("key" if rejected else "unreachable") from None


def ask(api, query, **values):
    return api._service_api.execute_graphql(query, values)


def look(api, place):
    """Who can see the chosen project and registry at this moment, and whether they are still
    the ones that were chosen. A deleted project's name can be used again by another one."""
    found = ask(api, PROJECT, entity=place["entity"], project=place["project"])
    project, entity = found["project"], found["entity"]
    if not project or not entity:
        raise Problem("project")
    if project["readOnly"]:
        raise Problem("read-only")
    seen = dict(project=project["access"], project_id=project["internalId"], team=bool(entity["isTeam"]),
                organization=None, registry=None, registry_id=None)
    if place.get("registry"):
        organization = entity["organization"]
        if not entity["isTeam"] or not organization:
            raise Problem("registry")
        seen["organization"] = organization["name"]
        registry = ask(api, PROJECT, entity=organization["orgEntity"]["name"],
                       project="wandb-registry-" + place["registry"])["project"]
        if not registry:
            raise Problem("registry")
        if registry["readOnly"]:
            raise Problem("registry read-only")
        if not ask(api, COLLECTION, entity=organization["orgEntity"]["name"], name=place["collection"],
                   project="wandb-registry-" + place["registry"])["project"]["artifactCollection"]:
            raise Problem("collection")
        seen.update(registry=registry["access"], registry_id=registry["internalId"])
    return seen


def guard(api, task):
    """Stop unless everything is exactly as it was approved."""
    if look(api, task["place"]) != task["approved"]:
        raise Problem("access")


def account(api, task):
    viewer = api.viewer
    names = [viewer.entity, *viewer.teams]
    return dict(user=viewer.username, entities=list(dict.fromkeys(n for n in names if n)))


def projects(api, task):
    """The projects of one entity, and the registries it can link to."""
    entity, found, cursor = task["entity"], [], None
    if entity not in account(api, task)["entities"]:
        raise Problem("entity")
    while len(found) < MOST:
        page = ask(api, PROJECTS, entity=entity, cursor=cursor)["models"]
        found += [dict(name=n["name"], access=n["access"]) for n in (e["node"] for e in page["edges"])
                  if not n["readOnly"] and not n["isRegistryProject"]]
        cursor = page["pageInfo"]["endCursor"]
        if not page["pageInfo"]["hasNextPage"]:
            break
    owner = ask(api, "query($entity: String!) { entity(name: $entity) { isTeam organization { name } } }",
                entity=entity)["entity"]
    registries = []
    if owner["isTeam"] and owner["organization"]:
        for registry in api.registries(owner["organization"]["name"]):
            if registry.allow_all_artifact_types or "model" in registry.artifact_types:
                registries.append(dict(name=registry.name, collections=[
                    c.name for c in registry.collections() if c.type == "model"]))
    return dict(entity=entity, team=bool(owner["isTeam"]), projects=sorted(found, key=lambda p: p["name"].lower()),
                registries=registries)


def inspect(api, task):
    return look(api, task["place"])


def run(task):
    """A run that records what it is given, and nothing about this computer or its code."""
    import wandb

    place = task["place"]
    return wandb.init(
        entity=place["entity"], project=place["project"], job_type=task["action"],
        settings=wandb.Settings(
            api_key=task["key"], disable_git=True, save_code=False, disable_code=True, console="off",
            host="mlops-platform", x_disable_meta=True, x_disable_stats=True, x_disable_machine_info=True))


def track(api, task):
    """Record a value and read it back. The recorded run stays, so only the reading is repeated."""
    from wandb.apis.public.runs import RunNotFoundError

    guard(api, task)
    with run(task) as active:
        active.log(dict(check=1))
        path, url = active.path, active.url
    until = time.monotonic() + PATIENCE
    while True:
        try:
            if api.run(path).summary.get("check") == 1:
                return dict(run=url)
        except RunNotFoundError:
            pass
        if time.monotonic() >= until:
            raise Problem("tracking")
        time.sleep(3)
        api.flush()  # Or the same answer comes back from memory.


def upload(api, task):
    """Store the folder as one new version. Linking shares it with the registry's people too."""
    import wandb

    place = task["place"]
    guard(api, task)
    with run(task) as active:
        for name, value in task.get("metrics", {}).items():
            active.log({name: value})
        artifact = wandb.Artifact(task["name"], type=task["type"], metadata=task["metadata"])
        artifact.add_dir(task["folder"])
        version = active.log_artifact(artifact, aliases=[]).wait()
        answer = dict(artifact=f"{place['entity']}/{place['project']}/{version.source_name}", version=version.id,
                      digest=version.digest, run=active.url, link=None)
        if task["link"]:
            target = f"{task['approved']['organization']}/wandb-registry-{place['registry']}/{place['collection']}"
            linked = active.link_artifact(version, target_path=target, aliases=[])
            if linked is None or linked.digest != version.digest:
                raise Problem("link")
            answer["link"] = linked.qualified_name
    guard(api, task)  # Someone may have changed who can see it meanwhile.
    return answer


def download(api, task):
    guard(api, task)
    receipt = task["receipt"]
    version = api.artifact(receipt["artifact"])
    if version.id != receipt["version"] or version.digest != receipt["digest"]:
        raise Problem("version")
    version.download(root=task["folder"])
    return {}


ACTIONS = dict(account=account, projects=projects, inspect=inspect, track=track, upload=upload, download=download)


def main():
    # The library prints to standard output now and then, so keep the real one for the answer.
    out = os.fdopen(os.dup(1), "w")
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    task = json.load(sys.stdin)
    os.chdir(Path.home())
    try:
        answer = dict(answer=ACTIONS[task["action"]](connect(task), task))
    except Problem as exc:
        answer = dict(problem=str(exc))
    except Exception as exc:
        text = str(exc).lower()
        denied = any(word in text for word in ("permission", "403", "not authorized", "access denied"))
        answer = dict(problem="denied" if denied else "other", kind=type(exc).__name__)
    out.write(json.dumps(answer))
    out.flush()


if __name__ == "__main__":
    main()
