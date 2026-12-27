"""An empty database and working folder for one check, removed afterwards.

Uses the local PostgreSQL server from `ops/compose up -d db`. Enter this before importing
the app, because the app reads its settings on import.
"""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from api.db.connection import db


@contextmanager
def database(password):
    name = "check_" + secrets.token_hex(6)
    server = db()
    server.autocommit = True
    server.execute(f"CREATE DATABASE {name}")
    folder = os.getcwd()
    try:
        with TemporaryDirectory() as temp:
            os.environ["DB_NAME"] = name
            secret = Path(".local/db").read_bytes()
            os.chdir(temp)
            Path("web/dist").mkdir(parents=True)
            Path(".local").mkdir()
            Path(".local/db").write_bytes(secret)
            salt = secrets.token_bytes(16)
            Path(".local/workspace-verifier").write_bytes(
                salt
                + hashlib.scrypt(
                    password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2
                )
            )
            conn = db()
            conn.autocommit = True
            try:
                yield conn
            finally:
                conn.close()
                os.chdir(folder)
    finally:
        os.environ.pop("DB_NAME", None)
        server.execute(f"DROP DATABASE {name} WITH (FORCE)")
        server.close()
