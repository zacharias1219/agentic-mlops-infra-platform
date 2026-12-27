"""Password accounts. The platform owner's comes from .env, others join by invite."""

import hashlib
import os
from pathlib import Path
import secrets
from threading import Semaphore
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response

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


def enroll(conn, name, password):
    salt = secrets.token_bytes(16)
    return conn.execute(
        "INSERT INTO accounts VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING 1",
        (name, salt + derive(password, salt)),
    ).fetchone()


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
            "SELECT verifier FROM accounts WHERE name=%s", (name,)
        ).fetchone()
        # An unknown name takes as long as a wrong password.
        record = row[0] if row else bytes(80)
        if not secrets.compare_digest(derive(password, record[:16]), record[16:]):
            raise HTTPException(401)
        conn.execute("DELETE FROM attempts WHERE name=%s", (name,))
        conn.execute("DELETE FROM sessions WHERE expires<=now()")
        token = secrets.token_urlsafe()
        conn.execute(
            "INSERT INTO sessions VALUES (%s,%s,now()+interval '8 hours')",
            (digest(token), name),
        )
    response.set_cookie(
        cookie, token, httponly=True, secure=secure, samesite="strict", max_age=28800
    )
    return {"user": name}


@router.post("/api/logout")
def logout(request: Request, response: Response):
    with db() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE token_hash=%s",
            (digest(request.cookies.get(cookie, "")),),
        )
    response.delete_cookie(cookie, secure=secure, httponly=True, samesite="strict")
    return {"signed_out": True}
