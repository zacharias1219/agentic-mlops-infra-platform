"""Who may use which workspace. Every private route goes through one of these checks."""

from dataclasses import dataclass
import re
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request

from api import settings
from api.auth import OWNER, digest, enroll, user
from api.db.connection import db
from api.db.store import MAIN

router = APIRouter()
ROLES = ("owner", "member", "viewer")
HEADER = "x-workspace"
# What a new workspace may spend on a shared AI key, within the total for the platform.
SHARED_MICRO_USD = 1_000_000


@dataclass(frozen=True)
class Access:
    user: str
    workspace: str
    role: str


def member(request: Request, account=Depends(user)):
    """The caller names a workspace on every request. Membership is looked up each time."""
    workspace = request.headers.get(HEADER)
    if not workspace:
        raise HTTPException(400, "Choose a workspace.")
    with db() as conn:
        row = conn.execute(
            "SELECT role FROM members WHERE workspace=%s AND account=%s",
            (workspace, account),
        ).fetchone()
    # The same answer whether the workspace is someone else's or does not exist.
    if not row:
        raise HTTPException(403, "You don't have access to this workspace.")
    request.state.workspace = workspace  # Read by the prediction counters.
    return Access(account, workspace, row[0])


def editor(access: Access = Depends(member)):
    if access.role == "viewer":
        raise HTTPException(403, "Viewers can look around but not make changes.")
    return access


def owner(access: Access = Depends(member)):
    if access.role != "owner":
        raise HTTPException(403, "Only a workspace owner can do this.")
    return access


@router.get("/api/me")
def me(account=Depends(user)):
    with db() as conn:
        rows = conn.execute(
            """SELECT w.id, w.name, m.role FROM members m JOIN workspaces w ON w.id=m.workspace
               WHERE m.account=%s ORDER BY w.created, w.id""",
            (account,),
        ).fetchall()
    return dict(
        user=account,
        runs_platform=account == OWNER,
        # Only the person who runs the platform can lend out the AI key in .env.
        can_share_ai=account == OWNER and settings.ai_configured(),
        workspaces=[dict(id=i, name=n, role=r) for i, n, r in rows],
    )


@router.post("/api/workspaces")
def new_workspace(body: dict, account=Depends(user)):
    name = str(body.get("name") or "").strip()
    if not 1 <= len(name) <= 60:
        raise HTTPException(422, "Use a name of 1 to 60 characters.")
    share = body.get("share_ai") is True
    if share and account != OWNER:
        raise HTTPException(403, "Only the platform owner can share the AI key.")
    if not settings.ready(settings.starter()):
        raise HTTPException(503, "The sample model for new workspaces is not ready.")
    key = uuid.uuid4().hex
    with db() as conn:
        conn.execute(
            "INSERT INTO workspaces(id,name,budget) VALUES(%s,%s,%s)",
            (key, name, SHARED_MICRO_USD),
        )
        conn.execute("INSERT INTO members VALUES(%s,%s,'owner')", (key, account))
        for kind in settings.KINDS:
            shared = kind == "model" and share
            conn.execute(
                "INSERT INTO connections VALUES(%s,%s,%s)",
                (key, kind, "environment" if shared else "built-in"),
            )
    return dict(id=key, name=name, role="owner")


@router.get("/api/members")
def members(access: Access = Depends(member)):
    with db() as conn:
        rows = conn.execute(
            "SELECT account, role FROM members WHERE workspace=%s ORDER BY account",
            (access.workspace,),
        ).fetchall()
    return [dict(name=name, role=role) for name, role in rows]


@router.post("/api/members")
def change_member(body: dict, access: Access = Depends(member)):
    """Set a member's role, or remove them with a null role. Anyone may leave."""
    name, role = body.get("name"), body.get("role")
    leaving = name == access.user and role is None
    if access.role != "owner" and not leaving:
        raise HTTPException(403, "Only a workspace owner can do this.")
    if role is not None and role not in ROLES:
        raise HTTPException(422, "Choose owner, member or viewer.")
    if access.workspace == MAIN and name == OWNER and role != "owner":
        raise HTTPException(
            409, "This workspace uses the platform owner's accounts, so they stay."
        )
    with db() as conn:
        # Two owners leaving at the same moment must not leave the workspace without one.
        conn.execute(
            "SELECT 1 FROM workspaces WHERE id=%s FOR UPDATE", (access.workspace,)
        )
        roles = dict(
            conn.execute(
                "SELECT account, role FROM members WHERE workspace=%s",
                (access.workspace,),
            ).fetchall()
        )
        # The first check ran before the lock, so the caller may have been demoted since.
        if roles.get(access.user) != "owner" and not leaving:
            raise HTTPException(403, "Only a workspace owner can do this.")
        if name not in roles:
            raise HTTPException(404, "That person is not in this workspace.")
        if role != "owner" and [n for n, r in roles.items() if r == "owner"] == [name]:
            raise HTTPException(409, "A workspace needs at least one owner.")
        if role is None:
            conn.execute(
                "DELETE FROM members WHERE workspace=%s AND account=%s",
                (access.workspace, name),
            )
        else:
            conn.execute(
                "UPDATE members SET role=%s WHERE workspace=%s AND account=%s",
                (role, access.workspace, name),
            )
    return {"name": name, "role": role}


@router.get("/api/invites")
def invites(access: Access = Depends(owner)):
    """Invites that still work. The id is a digest, which cannot be used to join."""
    with db() as conn:
        rows = conn.execute(
            """SELECT i.token_hash, i.role, i.author, i.expires FROM invites i
               JOIN members m ON m.workspace=i.workspace AND m.account=i.author AND m.role='owner'
               WHERE i.workspace=%s AND i.expires>now() ORDER BY i.expires""",
            (access.workspace,),
        ).fetchall()
    return [
        dict(id=key, role=role, author=author, expires=expires.isoformat())
        for key, role, author, expires in rows
    ]


@router.post("/api/invites/cancel")
def cancel_invite(body: dict, access: Access = Depends(owner)):
    with db() as conn:
        if not conn.execute(
            "DELETE FROM invites WHERE token_hash=%s AND workspace=%s RETURNING 1",
            (str(body.get("id")), access.workspace),
        ).fetchone():
            raise HTTPException(404, "This invite was already used or has expired.")
    return {"cancelled": True}


@router.post("/api/invites")
def invite(body: dict, access: Access = Depends(owner)):
    role = body.get("role")
    if role not in ROLES:
        raise HTTPException(422, "Choose owner, member or viewer.")
    token = secrets.token_urlsafe()
    with db() as conn:
        conn.execute("DELETE FROM invites WHERE expires<=now()")
        conn.execute(
            "INSERT INTO invites VALUES(%s,%s,%s,%s,now()+interval '7 days')",
            (digest(token), access.workspace, role, access.user),
        )
    # Only the digest is stored, so the link cannot be shown again.
    return {"token": token, "role": role}


def redeem(conn, token, account):
    """Use the invite once. It stops working if its author is no longer an owner."""
    row = (
        conn.execute(
            """DELETE FROM invites i USING members m
               WHERE i.token_hash=%s AND i.expires>now()
                 AND m.workspace=i.workspace AND m.account=i.author AND m.role='owner'
               RETURNING i.workspace, i.role""",
            (digest(token),),
        ).fetchone()
        if isinstance(token, str)
        else None
    )
    if not row:
        raise HTTPException(404, "This invite was already used or has expired.")
    added = conn.execute(
        "INSERT INTO members VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1",
        (row[0], account, row[1]),
    ).fetchone()
    if not added:  # Raising also keeps the invite usable for someone else.
        raise HTTPException(409, "You are already in this workspace.")
    return {"workspace": row[0]}


@router.post("/api/join")
def join(body: dict, account=Depends(user)):
    with db() as conn:
        return redeem(conn, body.get("token"), account)


@router.post("/api/register")
def register(body: dict):
    """Create an account. Only a valid invite allows it, so there is no open sign-up."""
    name = body.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,31}", name):
        raise HTTPException(
            422, "Use 2 to 32 lowercase letters, digits, dots, dashes or underscores."
        )
    with db() as conn:
        # Check the invite before saying whether a name is taken.
        if not conn.execute(
            "SELECT 1 FROM invites WHERE token_hash=%s AND expires>now()",
            (digest(str(body.get("token"))),),
        ).fetchone():
            raise HTTPException(404, "This invite was already used or has expired.")
        if not enroll(conn, name, body.get("password")):
            raise HTTPException(409, "That username is taken.")
        return redeem(conn, body.get("token"), name)
