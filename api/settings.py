"""Choose each provider for a workspace.

The accounts in .env belong to the first workspace. Others use the built-in sample
database, registry and rules, unless the platform owner shared the AI key with them.
"""

from dataclasses import dataclass
import os
from pathlib import Path

from api.db.connection import db

ROOT = Path(".local")
KINDS = ("source", "registry", "model")


@dataclass(frozen=True)
class Kit:
    """The registered starter model and data that requests are checked against. Read-only."""

    root: Path
    slot: int


def environment_kit():
    return Kit(ROOT, 18501)


def accounts_configured():
    return any(os.getenv(k) for k in ("TIGER_READ_DSN", "WANDB_API_KEY", "WANDB_PROJECT"))


def starter():
    """Without accounts in .env, every workspace can use the same kit."""
    return Kit(ROOT / "builtin", 18502) if accounts_configured() else environment_kit()


def ready(kit):
    return (kit.root / "registration.json").exists()


def ai_configured():
    from api.connectors.model import Groq, Haiku

    return any(os.getenv(provider.key) for provider in (Haiku, Groq))


def environment(workspace, kind):
    """Whether the workspace may use the .env account. Unknown workspaces may not."""
    with db() as conn:
        row = conn.execute(
            "SELECT provider FROM connections WHERE workspace=%s AND kind=%s",
            (workspace, kind),
        ).fetchone()
    return bool(row) and row[0] == "environment"


def kit(workspace):
    return environment_kit() if environment(workspace, "registry") else starter()


def home(workspace):
    """Where a workspace keeps its files. The first one stays where it always was."""
    from api.db.store import MAIN

    return ROOT if workspace == MAIN else ROOT / "workspaces" / workspace


def source(workspace):
    return environment_source() if environment(workspace, "source") else builtin_source()


def registry(workspace):
    if environment(workspace, "registry"):
        return environment_registry()
    return builtin_registry()


def model(workspace, require_approval=False):
    from api.connectors.model import Offline

    if environment(workspace, "model"):
        return environment_model(require_approval)
    return Offline()


def builtin_source():
    from api.connectors.source import Bundled

    return Bundled()


def builtin_registry():
    from api.registry.models import Local

    return Local(starter().root / "registry")


def environment_source():
    from api.connectors.source import Tiger

    return Tiger() if os.getenv("TIGER_READ_DSN") else builtin_source()


def environment_registry():
    from api.registry.models import Local, Wandb

    configured = [bool(os.getenv(k)) for k in ("WANDB_API_KEY", "WANDB_PROJECT")]
    if any(configured) and not all(configured):
        raise RuntimeError("Set both WANDB_API_KEY and WANDB_PROJECT, or neither")
    return Wandb() if all(configured) else Local(ROOT / "registry")


def environment_model(require_approval=False):
    from api.connectors.model import Groq, Haiku, Offline

    for provider in (Haiku, Groq):
        if os.getenv(provider.key):
            return provider(require_approval=require_approval)
    return Offline()
