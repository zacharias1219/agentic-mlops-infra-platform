"""Look at the tables in the workspace's data source and judge whether they can teach a prediction.

Listing tables reads descriptions only. Checking one reads a bounded sample after consent.
The answer holds no value from a cell except date ranges, and the sample is not kept.
"""

import logging
import math
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from api.connectors.source import FILE_BYTES
from api.ml.readiness import assess, day
from api.settings import chosen_source, file_source, sources
from api.workspaces import Access, editor, member

router = APIRouter()
log = logging.getLogger("uvicorn.error")
UNREADABLE = "The data source could not be read. Check that it is available, then try again."


def failed(exc):
    """Database errors can quote addresses, logins and values, so only their type is shown."""
    log.warning("Reading the data source failed: %s", type(exc).__name__)
    return HTTPException(502, f"{UNREADABLE} ({type(exc).__name__})")


def visible(entry):
    return dict(
        table=entry["table"],
        added=entry.get("added", False),
        left_out=entry.get("left_out", 0),
        columns=entry["columns"],
    )


@router.get("/api/data")
def tables(access: Access = Depends(member)):
    key = chosen_source(access.workspace)
    source = sources(access.workspace)[key]
    try:
        found = source.catalog()
    except Exception as exc:
        raise failed(exc) from None
    return dict(source=key, label=source.label, tables=[visible(e) for e in found])


@router.post("/api/data/check")
def check(body: dict, access: Access = Depends(editor)):
    key, table = body.get("source"), body.get("table")
    outcome, known = body.get("outcome"), body.get("known")
    if body.get("consent") is not True or not isinstance(table, str):
        raise HTTPException(403, "Allow reading a sample of this table first.")
    # The person allowed one source. Someone may have switched it since.
    if key != chosen_source(access.workspace):
        raise HTTPException(409, "This workspace now uses another data source. Reload the page.")
    source = sources(access.workspace)[key]
    try:
        seen = source.explore(table, approved=True)
    except PermissionError:
        raise HTTPException(404, "This table isn't there, or this connection may not read it.") from None
    except Exception as exc:
        raise failed(exc) from None
    frame, columns, total, spans = (seen[k] for k in ("frame", "columns", "total", "spans"))
    names = {c["name"]: c["kind"] for c in columns}
    if any(choice is not None and not isinstance(choice, str) for choice in (outcome, known)):
        raise HTTPException(422, "Choose a column from the list.")
    if (outcome and names.get(outcome, "other") == "other") or (known and names.get(known) != "date"):
        raise HTTPException(422, "Choose a column from the list.")
    whole = total == len(frame)
    now = time.time()
    try:
        report = assess(frame, columns, now=now, whole=whole, outcome=outcome or None, known=known or None)
    except Exception as exc:
        # Errors in the checks can quote cells too.
        log.warning("Checking a table failed: %s", type(exc).__name__)
        raise HTTPException(500, "This table could not be checked.") from None

    def span(name):
        ends = spans[name] if spans else [frame[name].min(), frame[name].max()]
        return [None if v is None or not math.isfinite(v) else day(v) for v in ends]

    return dict(
        report,
        source=key,
        label=source.label,
        table=table,
        rows=dict(checked=len(frame), total=total, spread=seen["spread"]),
        # From every row when the source could tell in time, otherwise from the sample.
        coverage=[
            dict(column=n, first=ends[0], last=ends[1], whole=spans is not None)
            for n in report["dates"]
            if all(ends := span(n))
        ],
        checked_at=now,
    )


@router.post("/api/data/files")
async def add(request: Request, name: str, access: Access = Depends(editor)):
    raw = bytearray()
    async for part in request.stream():
        raw += part
        if len(raw) > FILE_BYTES:
            raise HTTPException(413, f"Files can be up to {FILE_BYTES // 1_000_000} MB.")
    try:
        table = await run_in_threadpool(file_source(access.workspace).add, name, bytes(raw))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return dict(table=table)


@router.post("/api/data/files/remove")
def remove(body: dict, access: Access = Depends(editor)):
    if not file_source(access.workspace).remove(body.get("table")):
        raise HTTPException(404, "This file isn't there.")
    return dict(removed=body["table"])
