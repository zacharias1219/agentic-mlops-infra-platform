import os

# entity/project, and optionally an organization registry as wandb-registry-<name>/<collection>
PROJECT = os.getenv("WANDB_PROJECT") or "local/churn"
COLLECTION = os.getenv("WANDB_COLLECTION") or None


def readiness():
    import wandb

    result = dict(
        login="unknown",
        tracking="unknown",
        upload="unknown",
        registry="unknown" if COLLECTION else "not configured",
        download="unknown",
    )
    try:
        api = wandb.Api(timeout=12)
        result["login"] = bool(api.viewer)
        result["tracking"] = len(api.runs(PROJECT, per_page=1)) > 0
        if COLLECTION:
            result["registry"] = api.artifact_collection("model", COLLECTION).name
    except Exception as exc:
        result["error"] = type(exc).__name__
    return result
