"""Prepare a new workspace: password, sample data, first model and its registration.

Every step is skipped when its result exists, so this runs before each start.
"""

import hashlib
import json
import os
import secrets
import shutil

from api.auth import verifier
from api.connectors.source import Bundled, TABLE
from api.db.connection import db
from api.ml.compare import compare
from api.registry.models import package
from api.sample import load
from api.serving.local import write
from api import settings
from api.settings import ROOT
from api.storage.snapshot import Dvc


def owner():
    password = os.environ.get("OWNER_PASSWORD", "")
    if len(password) < 12:
        raise SystemExit("Set OWNER_PASSWORD in .env to at least 12 characters")
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2
    )
    verifier.write_bytes(salt + key)
    verifier.chmod(0o600)


def bundled():
    from psycopg import sql

    with db() as conn:
        load(conn)
        if not conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname=%s", (Bundled.reader,)
        ).fetchone():
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(Bundled.reader))
            )
        role = sql.Identifier(Bundled.reader)
        conn.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                role, sql.Literal(conn.info.password)
            )
        )
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA rehearsal TO {}").format(role))
        conn.execute(
            sql.SQL("GRANT SELECT ON rehearsal.subscriptions TO {}").format(role)
        )


def sample_file():
    """Offer the sample table as a CSV file too, for the file source."""
    files = settings.file_source()
    if not files.path(TABLE).exists():
        files.write(TABLE, settings.builtin_source().snapshot(TABLE, approved=True)[0])


def first_model(kit, source, provider):
    root = kit.root
    root.mkdir(parents=True, exist_ok=True)
    receipt = root / "registration.json"
    if receipt.exists():
        saved = json.loads(receipt.read_text())
        if not saved["artifact"].startswith(provider.project + "/"):
            raise SystemExit(
                "The model was registered in another project. Restore the earlier "
                "W&B settings, or reset the workspace (see README)."
            )
        return
    if (root / "published.json").exists():
        raise SystemExit(
            "An earlier upload was not confirmed. Check it in W&B, then reset the "
            "workspace (see README)."
        )
    # An interrupted first start can leave a half-finished model behind.
    shutil.rmtree(root / "bundle", ignore_errors=True)
    csv = root / "source.csv"
    source.snapshot(TABLE, approved=True)[0].to_csv(csv, index=False)
    archive = Dvc(root / "snapshot", root / "archive")
    archive.freeze(csv)
    compare(archive)
    metadata = package(archive.root, root / "bundle")
    saved = provider.publish(root / "bundle", metadata, provider.visibility)
    provider.fetch(saved, root / "download")
    write(
        dict(
            version=saved["artifact"],
            slot=kit.slot,
            destination="loopback",
            visibility="private",
        ),
        root,
    )
    # Written last. The model service starts once this file appears.
    pending = receipt.with_suffix(".tmp")
    pending.write_text(json.dumps(saved))
    pending.replace(receipt)


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    owner()
    bundled()
    sample_file()
    first_model(
        settings.environment_kit(),
        settings.environment_source(),
        settings.environment_registry(),
    )
    if settings.accounts_configured():
        # Workspaces that may not use the accounts in .env need a model of their own.
        first_model(
            settings.starter(), settings.builtin_source(), settings.builtin_registry()
        )
    print("Platform ready")
