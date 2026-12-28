"""Operations for one synthetic request. Only summarized evidence leaves a step."""

import json
import joblib
import numpy as np
import pandas as pd
from api.ml.validation import FEATURES, validate
from api.ml.compare import compare
from api.ml.retrain import retrain
from api.storage.snapshot import Dvc, sha
from api.registry.models import verify
from api.monitoring.signals import signals, quality, drift
from api.settings import home, kit, registry, source

# The tools "source" and "registry" are replaced by the configured provider's name.
CATALOG = [
    ("Ingest", "source", "Read 9,000 approved synthetic rows"),
    ("Validate", "Great Expectations", "Check dates, fields and mature outcomes"),
    ("Prepare", "scikit-learn", "Exclude future information and identifiers"),
    ("Version", "DVC", "Freeze source and dated partitions"),
    ("Experiment", "scikit-learn", "Compare two classifiers and eight cutoffs"),
    ("Evaluate", "scikit-learn", "Reveal the untouched test period"),
    (
        "Register",
        "registry",
        "Reconcile the existing synthetic candidate and verify its bytes",
    ),
    ("Deploy", "MLflow", "Verify the existing private test slot without replacing it"),
    ("Serve", "MLflow", "Compare 1,000 predictions with the selected model"),
    ("Monitor", "Prometheus", "Read service counters and latency"),
    (
        "Detect change",
        "Evidently",
        "Compare usage distributions and join delayed labels",
    ),
    ("Retrain", "scikit-learn", "Compare a later fit without promotion"),
]


class Steps:
    """Every file, provider and measurement comes from the request's own workspace."""

    def __init__(self, key, workspace, serving):
        self.workspace, self.kit = workspace, kit(workspace)
        self.root = home(workspace) / "requests" / key
        self.root.mkdir(exist_ok=True, parents=True)
        self.source, self.registry = source(workspace), registry(workspace)
        self.serving = serving

    def served(self):
        """The registration of the model that the prediction service runs."""
        return json.loads((self.kit.root / "registration.json").read_text())

    def invoke(self, name):
        root = self.root
        csv = root / "source.csv"
        frozen = root / "snapshot"
        if name == "Ingest":
            frame, lineage = self.source.snapshot(
                "rehearsal.subscriptions", approved=True
            )
            frame.to_csv(csv, index=False)
            # The registered model was fitted on this exact file.
            manifest = json.loads((self.kit.root / "snapshot/manifest.json").read_text())
            if sha(csv) != manifest["data.csv"]:
                raise ValueError("Source changed")
            return dict(
                rows=len(frame),
                cutoff=str(frame.as_of.max()),
                duplicates=0,
                excluded=0,
                sha256=sha(csv),
                lineage=lineage,
            )
        data = pd.read_csv(csv)
        if name == "Validate":
            result = validate(data[data.period <= 4], "2025-05-05")
            if not result["ready"]:
                raise ValueError("Invalid training data")
            return result
        if name == "Prepare":
            return dict(inputs=FEATURES, excluded=sorted(set(data) - set(FEATURES)))
        if name == "Version":
            return Dvc(frozen, root / "archive").freeze(csv)
        if name == "Experiment":
            result = compare(Dvc(frozen, root / "archive"))
            return {k: v for k, v in result.items() if k != "test"}
        report = json.loads((frozen / "results.json").read_text())
        if name == "Evaluate":
            return report["test"]
        served = self.served()
        receipt = self.registry.receipt(served)
        if name == "Register":
            prior = json.loads((self.kit.root / "snapshot/results.json").read_text())
            if report != prior:
                raise PermissionError("Changed candidate needs a new registration")
            self.registry.fetch(receipt, root / "download")
            return dict(
                version=receipt["artifact"],
                run=receipt["run"],
                files=len(receipt["hashes"]),
                visibility=receipt["visibility"],
                reused=True,
            )
        live = json.loads((self.kit.root / "active.json").read_text())
        if live["version"] != served["artifact"]:
            raise PermissionError("Live version changed")
        # A connected account holds a byte-for-byte copy, so name the model as it is called there.
        live["version"] = receipt["artifact"]
        if name == "Deploy":
            verify(root / "download", receipt, self.registry.project)
            return dict(
                live=live["version"], destination=live["destination"], replaced=False
            )
        if name == "Serve":
            inputs = data.loc[data.period == 6, FEATURES]
            model = joblib.load(frozen / (report["winner"]["name"] + ".joblib"))
            values = self.serving.predict(live["slot"], inputs.to_dict("records"))
            np.testing.assert_array_equal(values, model.predict(inputs))
            return dict(matched=len(values), version=live["version"])
        if name == "Monitor":
            return signals(self.workspace)
        if name == "Detect change":
            reference, later = [data[data.period == i] for i in (6, 7)]
            if not validate(later, "2025-11-01")["ready"]:
                raise ValueError("Broken feed")
            predictions = self.serving.predict(
                live["slot"], later[FEATURES].to_dict("records")
            )
            result = dict(
                drift=drift(reference, later),
                outcomes=quality(
                    later[["subscriber_id"]].assign(prediction=predictions), later
                ),
            )
            (root / "monitor.json").write_text(json.dumps(result))
            return result
        if name == "Retrain":
            return retrain(
                root, json.loads((root / "monitor.json").read_text()), allowance=1
            )
        raise ValueError("Unknown step")


class Operation:
    def __init__(self, steps, name):
        self.steps, self.name = steps, name

    def submit(self, op):
        result = self.steps.invoke(self.name)
        receipt = dict(id=op, status="done", result=result)
        path = self.steps.root / op
        path.with_suffix(".tmp").write_text(json.dumps(receipt))
        path.with_suffix(".tmp").replace(path)
        return receipt

    def lookup(self, op):
        path = self.steps.root / op
        return (
            json.loads(path.read_text())
            if path.exists()
            else dict(id=op, status="unknown")
        )


DEPENDENCIES = {
    "Ingest": [],
    "Validate": ["Ingest"],
    "Prepare": ["Validate"],
    "Version": ["Validate"],
    "Experiment": ["Version", "Prepare"],
    "Evaluate": ["Experiment"],
    "Register": ["Evaluate"],
    "Deploy": ["Register"],
    "Serve": ["Deploy"],
    "Monitor": ["Serve"],
    "Detect change": ["Serve"],
    "Retrain": ["Monitor", "Detect change"],
}
