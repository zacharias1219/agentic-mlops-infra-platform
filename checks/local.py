"""Check the account-free path. Needs no database, network or credentials."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from api import settings
from api.agents.graph import arrange, supervisor, SKILLS
from api.connectors.model import Offline
from api.jobs.stages import CATALOG, DEPENDENCIES
from api.ml.validation import validate
from api.registry.models import Local
from api.sample import generate


def denied(kind, action):
    try:
        action()
    except kind:
        return
    raise AssertionError("Expected " + kind.__name__)


data = generate()
assert data.equals(generate()) and len(data) == data.subscriber_id.nunique() == 9000
assert not validate(data[data.period <= 4], "2025-05-05")["issues"]

events = []
steps = [dict(name=name) for name, _, _ in CATALOG]
plan = [s["name"] for s in arrange(Offline(), "r", steps, DEPENDENCIES, events.append)]
assert all(plan.index(d) < plan.index(n) for n in plan for d in DEPENDENCIES[n])
state = supervisor(Offline(), events.append, SKILLS.parent / "v4").invoke(
    dict(id="r", owner="training", goal="Fit", actions=["RUN", "WAIT", "BLOCK"])
)
assert (state["route"], state["final"]) == ("training", "RUN")
assert not any("error" in e or e.get("choice") == "invalid" for e in events)

with (
    patch.dict(os.environ, clear=True),
    patch.object(settings, "provider", return_value="environment"),
    patch.object(settings, "connected_source", return_value=None),
):
    assert settings.source("main").label == "Sample database"
    assert settings.environment_source().label == "Sample database"
    assert settings.environment_registry().label == "Local registry"
    assert settings.environment_model().name == "offline-rules"
    assert settings.starter() == settings.environment_kit()
    os.environ["GROQ_API_KEY"] = "example"
    assert settings.environment_model().label == "Groq"
    os.environ["ANTHROPIC_API_KEY"] = "example"
    assert settings.environment_model().label == "Anthropic"
    os.environ["TIGER_READ_DSN"] = "postgresql://example"
    assert settings.environment_source().label == "Tiger Data"
    assert settings.source("main").label == "Tiger Data"
    assert settings.source("another").label == "Sample database"
    assert settings.starter() != settings.environment_kit()
    os.environ["WANDB_API_KEY"] = "example"
    denied(RuntimeError, settings.environment_registry)
    os.environ["WANDB_PROJECT"] = "example/churn"
    assert settings.environment_registry().label == "W&B"

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "bundle").mkdir()
    (root / "bundle/model.pkl").write_bytes(b"model")
    store = Local(root / "registry")
    denied(PermissionError, lambda: store.publish(root / "bundle", {}, "organization"))
    receipt = store.publish(root / "bundle", {}, "private")
    store.fetch(json.loads(json.dumps(receipt)), root / "download")
    # An interrupted copy has no .json file and is replaced.
    (root / "registry/v1").mkdir()
    assert store.publish(root / "bundle", {}, "private")["version"] == "v1"
    (root / "registry/v0/model.pkl").write_bytes(b"changed")
    denied(ValueError, lambda: store.fetch(receipt, root / "download"))
print("Sample data, offline plan, provider choice and local registry verified")
