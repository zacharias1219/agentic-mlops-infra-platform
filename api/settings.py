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


def provider(workspace, kind):
    with db() as conn:
        row = conn.execute(
            "SELECT provider FROM connections WHERE workspace=%s AND kind=%s",
            (workspace, kind),
        ).fetchone()
    return row and row[0]


def environment(workspace, kind):
    """Whether the workspace may use the .env account. Unknown workspaces may not."""
    return provider(workspace, kind) == "environment"


def kit(workspace):
    return environment_kit() if chosen_registry(workspace) == "environment" else starter()


def home(workspace):
    """Where a workspace keeps its files. The first one stays where it always was."""
    from api.db.store import MAIN

    return ROOT if workspace == MAIN else ROOT / "workspaces" / workspace


def sources(workspace):
    """The data sources a workspace may choose, by the name saved in its connections.

    Only the first workspace may use the account in .env. Until there is one, the sample
    database stands in for it, so adding the account later is enough to switch to it.
    """
    from api.db.store import MAIN

    choices = {"built-in": builtin_source(), "file": file_source(workspace)}
    if workspace == MAIN:
        if not os.getenv("TIGER_READ_DSN"):
            del choices["built-in"]
        choices = {"environment": environment_source(), **choices}
    return choices


def chosen_source(workspace):
    choices, saved = sources(workspace), provider(workspace, "source")
    if saved in choices:
        return saved
    return "built-in" if "built-in" in choices else "environment"


def source(workspace):
    return sources(workspace)[chosen_source(workspace)]


def default_registry(workspace):
    from api.db.store import MAIN

    return "environment" if workspace == MAIN else "built-in"


def chosen_registry(workspace):
    saved = provider(workspace, "registry")
    if saved == "wandb":
        return saved if connected_registry(workspace) else default_registry(workspace)
    return "environment" if saved == "environment" else "built-in"


def settle_registry(workspace):
    """Save the registry in use after the W&B connection changed. Without this, an account that
    was removed would come back into use by itself once it is connected again."""
    with db() as conn:
        conn.execute(
            "UPDATE connections SET provider=%s WHERE workspace=%s AND kind='registry'",
            (chosen_registry(workspace), workspace),
        )


def registry(workspace):
    chosen = chosen_registry(workspace)
    if chosen == "wandb":
        return connected_registry(workspace)
    return environment_registry() if chosen == "environment" else builtin_registry()


def model(workspace, require_approval=False):
    from api.connectors.model import Offline

    if environment(workspace, "model"):
        return environment_model(require_approval)
    return Offline()


def builtin_source():
    from api.connectors.source import Bundled

    return Bundled()


def file_source(workspace=None):
    """The sample table, and the files that people added to this workspace."""
    from api.connectors.source import Files

    return Files(ROOT / "files", home(workspace) / "uploads" if workspace else None)


def connected_registry(workspace):
    """The W&B account an owner connected in the app, once it holds the model in use."""
    from api import vault
    from api.registry.account import PROVIDER, Connected

    found = vault.find(workspace, PROVIDER)
    if found and "model" in found["settings"]:
        return Connected(workspace, found["settings"])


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
