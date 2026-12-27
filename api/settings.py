"""Choose each provider from the environment. With no accounts, everything runs locally."""

import os


def source():
    from api.connectors.source import Bundled, Tiger

    return Tiger() if os.getenv("TIGER_READ_DSN") else Bundled()


def registry():
    from api.registry.models import Local, Wandb

    configured = [bool(os.getenv(k)) for k in ("WANDB_API_KEY", "WANDB_PROJECT")]
    if any(configured) and not all(configured):
        raise RuntimeError("Set both WANDB_API_KEY and WANDB_PROJECT, or neither")
    return Wandb() if all(configured) else Local()


def model(require_approval=False):
    from api.connectors.model import Groq, Haiku, Offline

    for provider in (Haiku, Groq):
        if os.getenv(provider.key):
            return provider(require_approval=require_approval)
    return Offline()
