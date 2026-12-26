import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Annotated

from docker.errors import DockerException
from fastapi import FastAPI, Path
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .models import INSTANCE_ID, InstanceSpec
from .service import Controller


class RequestBoundary:
    def __init__(self, app, token):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] != "/health":
            auth = [value for key, value in scope["headers"] if key == b"authorization"]
            if len(auth) != 1 or not secrets.compare_digest(auth[0], b"Bearer " + self.token.encode()):
                return await JSONResponse({"detail": "Valid bearer token required"}, 401)(scope, receive, send)
        limit = 3 * 1024 * 1024
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > limit:
                return await JSONResponse({"detail": f"Request body exceeds {limit // 1024 // 1024} MiB"}, 413)(scope, receive, send)
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        consumed = False

        async def replay():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        try:
            await self.app(scope, replay, send)
        except Exception as exc:
            logging.getLogger("controller").error("Controller operation failed (%s)", type(exc).__name__)
            await JSONResponse({"detail": "Internal operation failed; reconcile managed resources and retry"}, 500)(scope, replay, send)


def create_app(settings=None, controller=None):
    settings = settings or Settings.from_env()
    service = controller or Controller(settings)

    @asynccontextmanager
    async def lifespan(app):
        reconciliation = asyncio.create_task(run_in_threadpool(service.reconcile_all))
        try:
            yield
        finally:
            service.closing.set()
            await reconciliation
            await run_in_threadpool(service.close)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.controller = service
    app.add_middleware(RequestBoundary, token=settings.token)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({"detail": "Invalid request: check IDs, limits, reserved env keys and pairing address"}, 422)

    @app.exception_handler(DockerException)
    async def docker_error(request, exc):
        return JSONResponse({"detail": "Docker operation unavailable; inspect deployment and retry"}, 503)

    @app.exception_handler(OSError)
    async def os_error(request, exc):
        return JSONResponse({"detail": "Storage operation unavailable; inspect deployment and retry"}, 503)

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        return JSONResponse({"detail": "Internal operation failed; reconcile managed resources and retry"}, 500)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/v1/system")
    def system():
        return service.system()

    @app.get("/v1/instances")
    def instances():
        out = []
        for instance_id, record in list(service.state.data.get("instances", {}).items()):
            if record.get("deleted"):
                continue
            try:
                out.append(service.record(instance_id))
            except Exception:
                continue
        return out

    Id = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]

    @app.get("/v1/instances/{instance_id}")
    def get_instance(instance_id: Id):
        return service.record(instance_id)

    @app.put("/v1/instances/{instance_id}")
    def put_instance(instance_id: Id, spec: InstanceSpec):
        return service.put(instance_id, spec)

    @app.get("/v1/instances/{instance_id}/stats")
    def stats(instance_id: Id):
        return service.stats(instance_id)

    @app.post("/v1/instances/{instance_id}/{action}")
    def action(instance_id: Id, action: Annotated[str, Path(pattern=r"^(start|stop|restart|rebuild)$")]):
        return service.action(instance_id, action)

    @app.delete("/v1/instances/{instance_id}")
    def delete(instance_id: Id):
        return service.delete(instance_id)

    return app
