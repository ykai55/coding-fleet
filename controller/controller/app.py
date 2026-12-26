import secrets
import logging
import asyncio
from contextlib import asynccontextmanager
from typing import Annotated

from docker.errors import DockerException
from fastapi import FastAPI, Path
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from requests.exceptions import RequestException
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .models import (INSTANCE_ID, PROVIDER_ID, RELEASE_ID, CredentialPut, DraftPublish, DraftPut,
                     InstanceSpec, ReleaseSpec, SkillImport)
from .quota import QuotaError
from .service import Controller


class RequestBoundary:
    """Bound streamed bodies before JSON parsing; never log or echo request secrets."""
    def __init__(self, app, token):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        if scope['path'] != '/health':
            auth = [value for key, value in scope['headers'] if key == b'authorization']
            if len(auth) != 1 or not secrets.compare_digest(auth[0], b'Bearer ' + self.token.encode()):
                return await JSONResponse({'detail': 'Valid bearer token required'}, 401)(scope, receive, send)
        bulk = (scope['method'] in {'POST', 'PUT'} and scope['path'] in
                {'/v1/draft', '/v1/releases', '/v1/skills/import'})
        limit = 32 * 1024 * 1024 if bulk else 3 * 1024 * 1024
        chunks, size = [], 0
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            size += len(message.get('body', b''))
            if size > limit:
                return await JSONResponse({'detail': f'Request body exceeds {limit // 1024 // 1024} MiB'}, 413)(scope, receive, send)
            chunks.append(message.get('body', b''))
            if not message.get('more_body'):
                break
        consumed = False

        async def replay():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {'type': 'http.request', 'body': b''.join(chunks), 'more_body': False}
            return await receive()

        try:
            await self.app(scope, replay, send)
        except Exception as exc:
            # Suppress raw SDK/validation tracebacks, which may contain env/passwords.
            logging.getLogger('controller').error('Controller operation failed (%s)', type(exc).__name__)
            await JSONResponse({'detail': 'Internal operation failed; reconcile managed resources and retry'}, 500)(scope, replay, send)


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
        return JSONResponse({'detail': 'Invalid request: check IDs, limits, reserved env keys, release paths and size constraints'}, 422)

    async def unavailable(request, exc):
        detail = str(exc) if isinstance(exc, QuotaError) else 'Docker or storage operation unavailable; inspect deployment and retry'
        return JSONResponse({'detail': detail}, 503)

    for kind in (DockerException, RequestException, OSError, QuotaError):
        app.add_exception_handler(kind, unavailable)

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        return JSONResponse({'detail': 'Internal operation failed; reconcile managed resources and retry'}, 500)

    # Sync route functions are executed in FastAPI's threadpool, never the event loop.
    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.get('/v1/system')
    def system():
        return service.system()

    @app.get('/v1/instances')
    def instances():
        return service.list_instances()

    Id = Annotated[str, Path(pattern=INSTANCE_ID)]
    ReleaseId = Annotated[str, Path(pattern=RELEASE_ID)]
    ProviderId = Annotated[str, Path(pattern=PROVIDER_ID)]

    @app.get('/v1/instances/{instance_id}')
    def get_instance(instance_id: Id):
        return service.record(instance_id)

    @app.get('/v1/instances/{instance_id}/model-access')
    def model_access(instance_id: Id):
        return service.model_access(instance_id)

    @app.put('/v1/instances/{instance_id}')
    def put_instance(instance_id: Id, spec: InstanceSpec):
        return service.put(instance_id, spec)

    @app.post('/v1/instances/{instance_id}/{action}')
    def action(instance_id: Id, action: Annotated[str, Path(pattern='^(start|stop|restart|rebuild)$')]):
        return service.action(instance_id, action)

    @app.delete('/v1/instances/{instance_id}')
    def delete(instance_id: Id):
        return service.delete(instance_id)

    @app.get('/v1/instances/{instance_id}/stats')
    def stats(instance_id: Id):
        return service.stats(instance_id)

    @app.get('/v1/releases')
    def releases():
        return service.list_releases()

    @app.get('/v1/releases/{release_id}')
    def get_release(release_id: ReleaseId):
        return service.get_release(release_id)

    @app.post('/v1/releases')
    def create_release(spec: ReleaseSpec):
        return service.create_release(spec)

    @app.post('/v1/releases/{release_id}/activate')
    def activate(release_id: ReleaseId):
        return service.activate_release(release_id)

    @app.get('/v1/draft')
    def get_draft():
        return service.get_draft()

    @app.put('/v1/draft')
    def put_draft(body: DraftPut):
        return service.put_draft(body.revision, body.release)

    @app.post('/v1/draft/publish')
    def publish_draft(body: DraftPublish):
        return service.publish_draft(body.revision, body.id, body.activate)

    @app.post('/v1/skills/import')
    def import_skill(body: SkillImport):
        return service.import_skill(body)

    @app.get('/v1/credentials')
    def credentials():
        return service.list_credentials()

    @app.put('/v1/credentials/{provider}')
    def put_credential(provider: ProviderId, body: CredentialPut):
        return service.put_credential(provider, body.key)

    @app.delete('/v1/credentials/{provider}')
    def delete_credential(provider: ProviderId):
        return service.delete_credential(provider)

    return app
