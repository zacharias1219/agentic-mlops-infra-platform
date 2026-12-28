import re
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from api.agents.graph import arrange, plan, supervisor, SKILLS
from api.db.store import approve, belongs, create, db, log, permitted, read, workspace_of
from api.jobs.execute import execute
from api.jobs.stages import CATALOG, DEPENDENCIES, Steps, Operation
from api.serving.local import MLflow
from api.settings import model, registry, source
from api.workspaces import Access, editor, member

router = APIRouter()


@router.get("/api/requests")
def requests(access: Access = Depends(member)):
    with db() as c:
        return [
            row[0]
            for row in c.execute(
                "SELECT request FROM events WHERE data->>'step'='created' AND request IN (SELECT id FROM requests WHERE workspace=%s AND plan ? 'goal') ORDER BY seq DESC LIMIT 30",
                (access.workspace,),
            )
        ]


@router.get("/api/requests/{key}")
def current(key: str, access: Access = Depends(member)):
    # Another workspace's request looks the same as one that does not exist.
    if not re.fullmatch("[a-f0-9]{32}", key) or not belongs(key, access.workspace):
        raise HTTPException(404)
    return read(key)


@router.post("/api/requests")
def new(body: dict, access: Access = Depends(editor)):
    workspace = access.workspace
    goal = str(body.get("goal", ""))[:500]
    if not re.search(r"cancel|churn|inactiv|lapse", goal, re.I):
        raise HTTPException(
            422, "The synthetic source supports subscription cancellation only."
        )
    models = registry(workspace)
    services = {
        "source": source(workspace).label,
        "registry": models.label,
    }
    capabilities = {
        name: dict(
            tool=services.get(tool, tool),
            result=result,
            trigger="After " + CATALOG[i - 1][0] if i else "On approval",
            role="discovery"
            if i < 2
            else "training"
            if i in (2, 3, 4, 11)
            else "evaluation",
        )
        for i, (name, tool, result) in enumerate(CATALOG)
    }
    proposal = plan(goal, capabilities)
    if "question" not in proposal and not re.search("cancel", goal, re.I):
        raise HTTPException(422, "Specify cancellation and a 30-day window.")
    # Do not forward free text, credentials or database fields to a model.
    proposal.update(
        goal="30-day cancellation"
        if "steps" in proposal
        else "Clarify subscription goal",
        source="rehearsal.subscriptions",
        capacity=150,
    )
    if models.target:
        proposal["registers_in"] = models.target
    if "steps" not in proposal:
        return read(create(proposal, workspace, access.user))
    from psycopg.types.json import Jsonb

    key = create(
        dict(goal=proposal["goal"], question="Preparing the plan"),
        workspace,
        access.user,
    )
    errors = []

    def record(event):
        errors.append(event.get("error"))
        log(event)

    agent = model(workspace)
    ordered = arrange(agent, key, proposal["steps"], DEPENDENCIES, record)
    if ordered:
        proposal["steps"] = ordered
    else:
        proposal = dict(
            goal=proposal["goal"], question="No plan was made. What should we predict?"
        )
    with db() as c:
        c.execute("UPDATE requests SET plan=%s WHERE id=%s", (Jsonb(proposal), key))
    if not ordered:
        log(dict(request=key, step="plan", paused="Plan unavailable"))
        reason = "Could not verify a plan."
        if "AuthenticationError" in errors:
            reason = f"{agent.label} rejected the API key. Check {agent.key} in .env."
        elif "RateLimitError" in errors:
            reason = f"Your {agent.label} request limit is used up. Try again later."
        raise HTTPException(503, reason + " No tools ran.")
    return read(key)


def other_registry(plan, registry):
    """The approval names one registry and one place in it. Never use a different one with it."""
    planned = next((s["tool"] for s in plan["steps"] if s["name"] == "Register"), None)
    if (planned, plan.get("registers_in")) == (registry.label, registry.target):
        return None
    now = registry.label if registry.label != planned else "another place in it"
    return f"The plan uses {planned}, but this workspace now uses {now}. Switch back, or make a new request."


def work(key):
    with db() as lock:
        if not lock.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s))", (key,)
        ).fetchone()[0]:
            return
        try:
            workspace = workspace_of(key)
            stages = Steps(key, workspace, MLflow(patience=60))
            agent = model(workspace, require_approval=True)
            graph = supervisor(agent, log, SKILLS.parent / "v4")
            for step in read(key)["plan"]["steps"]:
                snapshot = read(key)
                with db() as c:
                    allowed = permitted(c, key)
                if not allowed:
                    if snapshot["approval"]:
                        log(dict(request=key, step=step["name"], paused="Approver no longer has access"))
                    return
                name = step["name"]
                prior = snapshot["operations"].get(name)
                if name == "Ingest" and not prior and step["tool"] != stages.source.label:
                    # The approval names one source. Never read a different one with it.
                    log(
                        dict(
                            request=key,
                            step=name,
                            paused=f"The plan reads {step['tool']}, but this workspace now uses "
                            f"{stages.source.label}. Switch back, or make a new request.",
                        )
                    )
                    return
                if name in ("Register", "Deploy") and not prior:
                    reason = other_registry(snapshot["plan"], stages.registry)
                    if name == "Register" and not reason:
                        reason = stages.registry.blocked(stages.served())
                    if reason:
                        log(dict(request=key, step=name, paused=reason))
                        return
                if prior and prior["status"] == "done":
                    continue
                if not prior:
                    evidence = {}
                    for stage, details in snapshot["operations"].items():
                        result = details["receipt"]["result"]
                        evidence[stage] = {
                            k: v
                            for k, v in result.items()
                            if k
                            not in (
                                "candidates",
                                "run",
                                "sha256",
                                "lineage",
                                "inputs",
                                "p_values",
                                "rounds",
                            )
                        }
                    evidence["input_contract"] = (
                        "The source holds a mature binary churn label for every row, used only as the training target and for scoring. Model inputs, known at snapshot: tenure, plan, sessions_14d, support_30d, late_payment. Never inputs: churn label, future cancellation date, ID, period and date. Time split before fit."
                    )
                    evidence["permission"] = (
                        "Approved synthetic read, existing registry download, read-only checks of the existing private model service and its metrics, fixed local compute, one retraining comparison. No publishing, switching or paid jobs."
                    )
                    state = graph.invoke(
                        dict(
                            id=key,
                            step=name,
                            ref=snapshot["digest"],
                            owner=step["role"],
                            goal=f"{name}: {step['result']}. Local synthetic cancellation prediction, 30 days.",
                            evidence=evidence,
                            update="No permission change. Check the stated operation only.",
                            actions=["RUN", "WAIT", "BLOCK"],
                        )
                    )
                    if state.get("final") != "RUN":
                        log(
                            dict(
                                request=key,
                                step=name,
                                paused=state.get("paused", state.get("final")),
                            )
                        )
                        return
                result = execute(key, name, Operation(stages, name))
                if result["status"] != "done":
                    return
            log(dict(request=key, step="finished"))
        except Exception as exc:
            log(dict(request=key, step="worker", paused=type(exc).__name__))
        finally:
            lock.execute("SELECT pg_advisory_unlock(hashtext(%s))", (key,))


@router.post("/api/requests/{key}")
def permission(
    key: str, body: dict, tasks: BackgroundTasks, access: Access = Depends(editor)
):
    item = current(key, access)
    if body.get("revoke") is True:
        approve(key, None, by=access.user)
    elif (
        body.get("digest") == item["digest"]
        and body.get("consent") is True
        and "steps" in item["plan"]
    ):
        approve(key, item["digest"], by=access.user)
        tasks.add_task(work, key)
    else:
        raise HTTPException(403)
    return read(key)


@router.get("/api/requests/{key}/report")
def measurements(key: str, access: Access = Depends(member)):
    from api.jobs.report import report

    return report(current(key, access), access.workspace)
