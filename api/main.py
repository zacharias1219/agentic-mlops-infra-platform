from contextlib import asynccontextmanager
import os
from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from api.auth import initialize, origin, router as auth
from api.db.store import init
from api.workspaces import member, router as workspaces


@asynccontextmanager
async def lifespan(app):
    init()
    initialize()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
container = bool(os.getenv("CONTAINER"))
app.include_router(auth)
app.include_router(workspaces)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method != "GET" and request.headers.get("origin", origin) != origin:
        from fastapi.responses import Response

        return Response(status_code=403)
    response = await call_next(request)
    response.headers.update(
        {
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
        }
    )
    return response


from api.connectors.routes import router

app.include_router(router, dependencies=[Depends(member)])

from api.connectors.data import router as data

app.include_router(data, dependencies=[Depends(member)])

from api.registry.account import router as wandb

app.include_router(wandb, dependencies=[Depends(member)])

from api.serving.local import router as serving

app.include_router(serving, dependencies=[Depends(member)])

from api.monitoring.signals import measure

app.middleware("http")(measure)
if os.getenv("METRICS_PORT"):
    from prometheus_client import start_http_server

    start_http_server(int(os.environ["METRICS_PORT"]), addr="127.0.0.1")

from api.jobs.routes import router as jobs

app.include_router(jobs, dependencies=[Depends(member)])

app.mount("/", StaticFiles(directory="/web" if container else "web/dist", html=True))
