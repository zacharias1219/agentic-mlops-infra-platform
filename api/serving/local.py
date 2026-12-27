import json
import time
import uuid
from typing import Protocol

import httpx
from fastapi import APIRouter, Depends, HTTPException
from api.registry.models import verify
from api.settings import ROOT, kit
from api.workspaces import Access, editor

router = APIRouter()
ACTIVE = ROOT/"active.json"


class Serving(Protocol):
    def predict(self, slot, rows): ...


class MLflow:
    def __init__(self, patience=0):
        self.patience = patience  # Seconds to wait for a service that is still starting.

    def predict(self, slot, rows):
        if slot not in (18501, 18502):
            raise PermissionError("Only loopback test slots are available")
        deadline = time.monotonic() + self.patience
        while True:
            try:
                response = httpx.post(f"http://127.0.0.1:{slot}/invocations",
                                      json={"dataframe_records": rows}, timeout=10)
                break
            except httpx.ConnectError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1)
        response.raise_for_status()
        return response.json()["predictions"]


def switch(target, allowed, health):
    if target != allowed or target["destination"] != "loopback" or target["visibility"] != "private":
        raise PermissionError("Exact local test approval required")
    receipt = json.loads((ROOT/"registration.json").read_text())
    verify(ROOT/"download", receipt)
    if target["version"] != receipt["artifact"] or target["slot"] != 18501:
        raise PermissionError("Unverified version")
    previous = ACTIVE.read_bytes()
    health(target)
    write(target)
    try:
        health(json.loads(ACTIVE.read_text()))
    except Exception:
        write(json.loads(previous))
        raise


def write(target, root=ROOT):
    tmp = root/uuid.uuid4().hex
    tmp.write_text(json.dumps(target))
    tmp.replace(root/"active.json")


@router.post("/api/predict")
def predict(rows: list[dict], access: Access = Depends(editor)):
    active = kit(access.workspace).root/"active.json"
    if not active.exists():
        raise HTTPException(503, "No verified local service")
    if not 1 <= len(rows) <= 1000:
        raise HTTPException(422)
    live = json.loads(active.read_text())
    try:
        result = MLflow().predict(live["slot"], rows)
    except httpx.HTTPStatusError:
        raise HTTPException(422, "Check input fields")
    except httpx.HTTPError:
        raise HTTPException(503, "Service unavailable")
    return dict(predictions=result, version=live["version"], time=time.time())
