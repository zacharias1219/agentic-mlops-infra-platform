"""Password accounts. The platform owner's comes from .env, others join by invite."""

import hashlib
import os
from pathlib import Path
import secrets
from threading import Semaphore
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from api.db.connection import db, container

router = APIRouter()
origin = os.getenv("WORKSPACE_ORIGIN", "http://127.0.0.1:18180")
url = urlsplit(origin)
secure = url.scheme == "https"
if origin != "http://127.0.0.1:18180" and (
    not secure or not url.hostname or origin != "https://" + url.hostname
):
    raise RuntimeError("Expected a canonical HTTPS origin")
cookie = "__Host-workspace" if secure else "workspace"
verifier = Path("/dev/shm/owner" if container else ".local/workspace-verifier")
OWNER = "owner"
ATTEMPTS = 6  # Per minute and username.
hashing = Semaphore(2)  # Each password hash needs 32 MB.


def derive(password, salt):
    with hashing:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2
        )


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def initialize():
    """Load the owner's verifier. A new one signs the owner out everywhere."""
    record = verifier.read_bytes()
    if len(record) != 80:
        raise RuntimeError("Invalid owner verifier")
    with db() as conn:
        if conn.execute(
            "UPDATE accounts SET verifier=%s WHERE name=%s AND verifier<>%s RETURNING 1",
            (record, OWNER, record),
        ).fetchone():
            conn.execute("DELETE FROM sessions WHERE account=%s", (OWNER,))


def seal(password):
    """Check a new password and return the record to store for it."""
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise HTTPException(422, "Use a password of 12 characters or more.")
    salt = secrets.token_bytes(16)
    return salt + derive(password, salt)


def matches(password, record):
    return secrets.compare_digest(derive(password, record[:16]), record[16:])


def enroll(conn, name, password):
    return conn.execute(
        "INSERT INTO accounts VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING 1",
        (name, seal(password)),
    ).fetchone()


def replace(conn, name, record):
    """Set a new password. Every session and reset link of the account ends."""
    conn.execute("UPDATE accounts SET verifier=%s WHERE name=%s", (record, name))
    conn.execute("DELETE FROM sessions WHERE account=%s", (name,))
    conn.execute("DELETE FROM resets WHERE account=%s", (name,))
    conn.execute("DELETE FROM attempts WHERE name=%s", (name,))


def user(request: Request):
    token = request.cookies.get(cookie)
    if not token:
        raise HTTPException(401)
    with db() as conn:
        row = conn.execute(
            "SELECT account FROM sessions WHERE token_hash=%s AND expires>now()",
            (digest(token),),
        ).fetchone()
    if not row:
        raise HTTPException(401)
    return row[0]


def spend_attempt(name):
    """Count the attempt before checking it, so parallel guesses cannot slip through."""
    with db() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(483045)")
        conn.execute("DELETE FROM attempts WHERE at < now()-interval '1 minute'")
        if (
            conn.execute(
                "SELECT count(*) FROM attempts WHERE name=%s", (name,)
            ).fetchone()[0]
            >= ATTEMPTS
        ):
            raise HTTPException(
                429, "Try again in one minute.", headers={"Retry-After": "60"}
            )
        conn.execute("INSERT INTO attempts(name) VALUES(%s)", (name,))


def begin(conn, name, response):
    token = secrets.token_urlsafe()
    conn.execute(
        "INSERT INTO sessions VALUES (%s,%s,now()+interval '8 hours')",
        (digest(token), name),
    )
    response.set_cookie(
        cookie, token, httponly=True, secure=secure, samesite="strict", max_age=28800
    )


@router.post("/api/login")
def login(body: dict, response: Response):
    name, password = body.get("name"), body.get("password")
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 32
        or not isinstance(password, str)
        or not 1 <= len(password) <= 256
    ):
        raise HTTPException(401)
    spend_attempt(name)
    with db() as conn:
        row = conn.execute(
            # Hold off a password change until this session exists, so that it ends it too.
            "SELECT verifier FROM accounts WHERE name=%s FOR SHARE",
            (name,),
        ).fetchone()
        # An unknown name takes as long as a wrong password.
        record = row[0] if row else bytes(80)
        if not matches(password, record):
            raise HTTPException(401)
        conn.execute("DELETE FROM attempts WHERE name=%s", (name,))
        conn.execute("DELETE FROM sessions WHERE expires<=now()")
        begin(conn, name, response)
    return {"user": name}


@router.post("/api/password")
def change_password(body: dict, response: Response, account=Depends(user)):
    current = body.get("current")
    if account == OWNER:
        raise HTTPException(409, "Change OWNER_PASSWORD in .env and restart.")
    if not isinstance(current, str) or not 1 <= len(current) <= 256:
        raise HTTPException(403, "The current password is not right.")
    record = seal(body.get("password"))
    spend_attempt(account)
    with db() as conn:
        saved = conn.execute(
            "SELECT verifier FROM accounts WHERE name=%s FOR UPDATE", (account,)
        ).fetchone()[0]
        if not matches(current, saved):
            raise HTTPException(403, "The current password is not right.")
        replace(conn, account, record)
        begin(conn, account, response)
    return {"user": account}


@router.post("/api/resets")
def offer_reset(body: dict, account=Depends(user)):
    """Create a one-time link for someone who forgot their password.

    Only the platform owner can. An account can be in many workspaces, so the owner of
    one of them must not be able to take it over.
    """
    if account != OWNER:
        raise HTTPException(403, "Only the platform owner can do this.")
    name = body.get("name")
    if name == OWNER:
        raise HTTPException(409, "Change OWNER_PASSWORD in .env and restart.")
    token = secrets.token_urlsafe()
    with db() as conn:
        if (
            not isinstance(name, str)
            or not conn.execute(
                "SELECT 1 FROM accounts WHERE name=%s", (name,)
            ).fetchone()
        ):
            raise HTTPException(404, "There is no account with that username.")
        conn.execute("DELETE FROM resets WHERE account=%s OR expires<=now()", (name,))
        conn.execute(
            "INSERT INTO resets VALUES(%s,%s,now()+interval '1 day')",
            (digest(token), name),
        )
    return {"token": token, "name": name}


@router.post("/api/reset")
def reset(body: dict):
    token = body.get("token")
    with db() as conn:
        row = (
            conn.execute(
                "DELETE FROM resets WHERE token_hash=%s AND expires>now() RETURNING account",
                (digest(token),),
            ).fetchone()
            if isinstance(token, str)
            else None
        )
        if not row:
            raise HTTPException(404, "This link was already used or has expired.")
        # A password that is refused rolls back, so the link can be tried again.
        replace(conn, row[0], seal(body.get("password")))
    return {"user": row[0]}


@router.post("/api/logout")
def logout(request: Request, response: Response):
    with db() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE token_hash=%s",
            (digest(request.cookies.get(cookie, "")),),
        )
    response.delete_cookie(cookie, secure=secure, httponly=True, samesite="strict")
    return {"signed_out": True}
