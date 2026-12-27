from fastapi import APIRouter, Depends, HTTPException
from .model import spending
from api.db.connection import db
from api.settings import chosen_source, model, registry, source, sources
from api.workspaces import Access, editor, member, owner

router = APIRouter()


@router.get("/api/providers")
def providers(access: Access = Depends(member)):
    workspace = access.workspace
    with db() as conn:
        budget = conn.execute("SELECT budget FROM workspaces WHERE id=%s", (workspace,)).fetchone()[0]
        spent = spending(conn, workspace)
    chosen = source(workspace)
    return {"source": chosen.label, "table": chosen.table, "registry": registry(workspace).label,
            "model": model(workspace).name, "spent": spent / 1e6, "budget": budget / 1e6}


@router.get("/api/sources")
def available(access: Access = Depends(member)):
    current = chosen_source(access.workspace)
    return [
        dict(id=key, label=item.label, description=item.description,
             capabilities=item.capabilities(), current=key == current)
        for key, item in sources(access.workspace).items()
    ]


@router.post("/api/sources")
def choose(body: dict, access: Access = Depends(owner)):
    """Change where new requests read from. Finished and running copies stay as they are."""
    key = body.get("id")
    if not isinstance(key, str) or key not in sources(access.workspace):
        raise HTTPException(422, "Choose a data source from the list.")
    with db() as conn:
        conn.execute(
            """INSERT INTO connections VALUES(%s,'source',%s)
               ON CONFLICT(workspace,kind) DO UPDATE SET provider=excluded.provider""",
            (access.workspace, key))
    return available(access)


@router.post("/api/connect")
def connect(body: dict, access: Access = Depends(editor)):
    chosen = source(access.workspace)
    if body.get("consent") is not True or body.get("table") != chosen.table:
        raise HTTPException(403)
    status = {"source": chosen.table, "read": "unknown", "sample": 0, "tracking": registry(access.workspace).readiness()}
    try:
        sample = chosen.sample(chosen.table, approved=True)
        status.update(read="verified", sample=len(sample), tables=chosen.discover())
    except Exception as exc:
        status["error"] = type(exc).__name__
    return status
