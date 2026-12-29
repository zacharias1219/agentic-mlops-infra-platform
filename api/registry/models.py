import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Protocol

from api.registry.access import PROJECT, COLLECTION, readiness
from api.storage.snapshot import sha


class Registry(Protocol):
    target = None  # The exact place in the account, when an owner chose it in the app.

    def publish(self, folder, metadata, visibility): ...
    def fetch(self, receipt, destination): ...

    def receipt(self, served):
        """This registry's record of the model in use."""
        return served

    def blocked(self, served):
        """Why a run can't use this registry now, or None."""
        return None


def hashes(folder):
    return {str(p.relative_to(folder)): sha(p) for p in folder.rglob("*") if p.is_file()}


def verify(folder, receipt, project=PROJECT):
    if not re.fullmatch(re.escape(project) + r"/workspace-churn:v[0-9]+", receipt["artifact"]):
        raise PermissionError("Untrusted origin or mutable alias")
    if hashes(folder) != receipt["hashes"] or "model.pkl" not in receipt["hashes"]:
        raise ValueError("Artifact contents changed")


def revision():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return os.getenv("GIT_SHA") or "unknown"  # The image has no Git checkout.


def package(root, folder):
    import joblib
    import mlflow.sklearn
    import pandas as pd
    import sklearn
    from mlflow.models import infer_signature
    report = json.loads((root/"results.json").read_text())
    manifest = json.loads((root/"manifest.json").read_text())
    model_file = report["winner"]["name"]+".joblib"
    for name in (model_file, "results.json", "data.csv", "split.csv"):
        if sha(root/name) != manifest[name]:
            raise ValueError("Snapshot changed")
    model = joblib.load(root/model_file)
    sample = pd.read_csv(root/"data.csv")[report["features"]].head()
    mlflow.sklearn.save_model(model, str(folder), signature=infer_signature(sample, model.predict(sample)),
        serialization_format="cloudpickle", pip_requirements=["scikit-learn=="+sklearn.__version__, "mlflow=="+mlflow.__version__])
    return dict(report=report, runtime=platform.python_version(), manifest=manifest,
                code=revision())


class Wandb(Registry):
    label = "W&B"
    project = PROJECT
    # A registry is shared with the organization. Without one the model stays in the project.
    visibility = "organization" if COLLECTION else "project"

    def readiness(self):
        return readiness()

    def publish(self, folder, metadata, visibility):
        if visibility != self.visibility:
            raise PermissionError("Only the configured destination is approved")
        import wandb
        api = wandb.Api(timeout=15)
        name = COLLECTION and COLLECTION.split("/")[0].removeprefix("wandb-registry-")
        if COLLECTION and not any(r.name==name and r.visibility==visibility for r in api.registries()):
            raise PermissionError("Registry visibility mismatch")
        with wandb.init(entity=PROJECT.split("/")[0], project=PROJECT.split("/")[1], job_type="synthetic-comparison",
                        settings=wandb.Settings(disable_git=True, save_code=False, disable_code=True, console="off")) as run:
            run.log(metadata["report"]["test"])
            metadata = dict(metadata, run=run.path, visibility=visibility, hashes=hashes(folder))
            artifact = wandb.Artifact("workspace-churn", type="model", metadata=metadata)
            artifact.add_dir(str(folder))
            version = run.log_artifact(artifact, aliases=[]).wait()
            receipt = dict(artifact=version.qualified_name, run=run.url, hashes=metadata["hashes"],
                           visibility=visibility, collection=COLLECTION, version=version.id)
            (folder.parent/"published.json").write_text(json.dumps(receipt))
            if COLLECTION:
                run.link_artifact(version, target_path=COLLECTION, aliases=["workspace-"+run.id])
                receipt["link"] = COLLECTION+":workspace-"+run.id
        if not COLLECTION:
            return receipt
        linked = wandb.Api().artifact(receipt["link"])
        if linked.digest != version.digest:
            raise ValueError("Wrong linked artifact")
        return receipt

    def fetch(self, receipt, destination):
        import wandb
        if not re.fullmatch(re.escape(PROJECT)+r"/workspace-churn:v[0-9]+", receipt["artifact"]):
            raise PermissionError("Unexpected source")
        version = wandb.Api().artifact(receipt["artifact"])
        if version.id != receipt["version"]:
            raise ValueError("Wrong version")
        version.download(root=str(destination))
        verify(destination, receipt)


class Local(Registry):
    """Keep registered models in the workspace when no W&B account is configured."""

    label = "Local registry"
    project = "local/churn"
    visibility = "private"

    def __init__(self, root=Path(".local/registry")):
        self.root = Path(root)

    def readiness(self):
        return dict(login=True, tracking="not configured", upload="local", registry=self.label, download="local")

    def publish(self, folder, metadata, visibility):
        if visibility != self.visibility:
            raise PermissionError("Only the private local registry is available")
        self.root.mkdir(parents=True, exist_ok=True)
        version = f"v{len(list(self.root.glob('v*.json')))}"
        # A folder without its .json file is a copy that was interrupted.
        shutil.rmtree(self.root/version, ignore_errors=True)
        shutil.copytree(folder, self.root/version)
        (self.root/(version+".json")).write_text(json.dumps(metadata))
        return dict(artifact=f"{self.project}/workspace-churn:{version}", run="local", version=version,
                    hashes=hashes(folder), visibility=visibility, collection=None)

    def fetch(self, receipt, destination):
        shutil.rmtree(destination, ignore_errors=True)
        shutil.copytree(self.root/receipt["version"], destination)
        verify(destination, receipt, self.project)
