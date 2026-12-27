from fastapi import APIRouter, Depends, HTTPException
from .model import spending
from .source import TABLE
from api.db.connection import db
from api.settings import model, registry, source
from api.workspaces import Access, editor, member

router = APIRouter()


@router.get("/api/providers")
def providers(access: Access = Depends(member)):
    workspace = access.workspace
    with db() as conn:
        budget = conn.execute("SELECT budget FROM workspaces WHERE id=%s", (workspace,)).fetchone()[0]
        spent = spending(conn, workspace)
    return {"source": source(workspace).label, "registry": registry(workspace).label,
            "model": model(workspace).name, "spent": spent / 1e6, "budget": budget / 1e6}


@router.post("/api/connect")
def connect(body: dict, access: Access = Depends(editor)):
    if body.get("consent") is not True or body.get("table") != TABLE:
        raise HTTPException(403)
    status = {"source": TABLE, "read": "unknown", "sample": 0, "tracking": registry(access.workspace).readiness()}
    try:
        sample = source(access.workspace).read(TABLE, 5, approved=True)
        status.update(read="verified", sample=len(sample), fields=list(sample.columns))
    except Exception as exc:
        status["error"] = type(exc).__name__
    return status
