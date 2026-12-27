"""Logins that people enter in the app, encrypted before they reach the database.

The key is a file next to the app's other local files, so a copy of the database alone
does not reveal a login. Each one is tied to its workspace and cannot be opened for another.
"""

import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg.types.json import Jsonb

from api.db.connection import db
from api.settings import ROOT

KEY = ROOT / "connections.key"


class Locked(Exception):
    """The key file was lost or replaced. The login has to be entered again."""


def cipher(create=False):
    if create:
        try:
            handle = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(handle, "wb") as file:
                file.write(AESGCM.generate_key(256))
    try:
        return AESGCM(KEY.read_bytes())
    except (FileNotFoundError, ValueError):
        raise Locked from None


def bound(workspace, provider):
    return json.dumps([workspace, provider]).encode()


def save(workspace, provider, login, settings, author):
    nonce = os.urandom(12)
    sealed = nonce + cipher(create=True).encrypt(
        nonce, json.dumps(login).encode(), bound(workspace, provider)
    )
    with db() as conn:
        conn.execute(
            """INSERT INTO credentials VALUES(%s,%s,%s,%s,%s)
               ON CONFLICT(workspace,provider) DO UPDATE SET secret=excluded.secret,
                 settings=excluded.settings, author=excluded.author, at=excluded.at""",
            (workspace, provider, sealed, Jsonb(settings), author),
        )


def find(workspace, provider):
    """What was saved, without the login. None when nothing is connected."""
    with db() as conn:
        row = conn.execute(
            "SELECT settings, author, at FROM credentials WHERE workspace=%s AND provider=%s",
            (workspace, provider),
        ).fetchone()
    return row and dict(settings=row[0], author=row[1], at=row[2])


def unseal(workspace, provider):
    """The login and the settings saved with it, or None when nothing is connected."""
    with db() as conn:
        row = conn.execute(
            "SELECT secret, settings FROM credentials WHERE workspace=%s AND provider=%s",
            (workspace, provider),
        ).fetchone()
    if not row:
        return None
    try:
        opened = cipher().decrypt(row[0][:12], row[0][12:], bound(workspace, provider))
    except InvalidTag:
        raise Locked from None
    return json.loads(opened), row[1]


def change(workspace, provider, settings, seen):
    """Change the settings, unless someone changed the connection since it was seen."""
    with db() as conn:
        return bool(
            conn.execute(
                """UPDATE credentials SET settings=%s, at=clock_timestamp()
                   WHERE workspace=%s AND provider=%s AND at=%s RETURNING 1""",
                (Jsonb(settings), workspace, provider, seen),
            ).fetchone()
        )


def forget(workspace, provider):
    with db() as conn:
        conn.execute(
            "DELETE FROM credentials WHERE workspace=%s AND provider=%s",
            (workspace, provider),
        )
