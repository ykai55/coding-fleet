import asyncio
import contextlib
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse, Response, StreamingResponse

from .config import Settings
from .service import CodexBroker


class LoginStart(BaseModel):
    model_config = ConfigDict(extra='forbid')
    label: str = Field(min_length=1, max_length=80)
    account_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')


class AccountChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    active: bool = False
    disabled: bool | None = None


class Boundary:
    def __init__(self, app, settings):
        self.app, self.settings = app, settings
        self.slots = asyncio.Semaphore(settings.concurrent_requests)

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        if scope['path'] == '/health':
            return await self.app(scope, receive, send)
        auth = [v for k, v in scope['headers'] if k == b'authorization']
        if len(auth) != 1 or not secrets.compare_digest(auth[0], ('Bearer ' + self.settings.token).encode()):
            return await JSONResponse({'detail': 'internal_auth_required'}, 401)(scope, receive, send)
        model_request = scope['path'] == '/v1/responses'
        if model_request:
            try:
                await asyncio.wait_for(self.slots.acquire(), 1)
            except TimeoutError:
                return await JSONResponse({'detail': 'model_capacity_reached'}, 503)(scope, receive, send)
        try:
            limit = self.settings.request_bytes if model_request else 16384
            body = bytearray()
            while True:
                message = await receive()
                if message['type'] == 'http.disconnect':
                    return
                body.extend(message.get('body', b''))
                if len(body) > limit:
                    return await JSONResponse({'detail': 'request_too_large'}, 413)(scope, receive, send)
                if not message.get('more_body'):
                    break
            consumed = False
            started = False

            async def replay():
                nonlocal consumed
                if not consumed:
                    consumed = True
                    return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
                return await receive()

            async def safe_send(message):
                nonlocal started
                if message['type'] == 'http.response.start':
                    started = True
                    message = {**message, 'headers': [*message.get('headers', []), (b'cache-control', b'no-store')]}
                await send(message)

            try:
                await self.app(scope, replay, safe_send)
            except Exception as error:
                logging.getLogger('codex-broker').error('Operation failed (%s)', type(error).__name__)
                if not started:
                    await JSONResponse({'detail': 'codex_operation_failed'}, 500)(scope, replay, safe_send)
        finally:
            if model_request:
                self.slots.release()


def create_app(settings=None, service=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        app.state.broker = service or CodexBroker(settings)
        try:
            yield
        finally:
            await app.state.broker.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, openapi_url=None, redoc_url=None)
    app.add_middleware(Boundary, settings=settings)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return JSONResponse({'detail': 'invalid_request'}, 422)

    @app.exception_handler(httpx.HTTPError)
    async def unavailable(request, error):
        return JSONResponse({'detail': 'codex_upstream_unavailable'}, 503)

    @app.get('/health')
    async def health():
        return {'status': 'ok'}

    @app.get('/v1/accounts')
    async def accounts():
        return app.state.broker.accounts()

    @app.post('/v1/logins')
    async def start(spec: LoginStart):
        return await app.state.broker.start_login(spec.label, spec.account_id)

    @app.get('/v1/logins/{login_id}')
    async def poll(login_id: str):
        return await app.state.broker.poll_login(login_id)

    @app.delete('/v1/logins/{login_id}')
    async def cancel(login_id: str):
        return app.state.broker.cancel_login(login_id)

    @app.patch('/v1/accounts/{account_id}')
    async def change(account_id: str, spec: AccountChange):
        if spec.active and spec.disabled:
            raise HTTPException(422, 'cannot_activate_disabled_account')
        return await app.state.broker.change_account(account_id, active=spec.active, disabled=spec.disabled)

    @app.delete('/v1/accounts/{account_id}')
    async def remove(account_id: str):
        return await app.state.broker.change_account(account_id, remove=True)

    @app.post('/v1/accounts/{account_id}/models')
    async def refresh_models(account_id: str):
        return await app.state.broker.refresh_catalog(account_id)

    @app.get('/v1/catalog')
    async def catalog():
        return app.state.broker.catalog()

    @app.post('/v1/responses')
    async def responses(request: Request):
        user = request.headers.get('x-fleet-user-id', '')
        session = request.headers.get('x-fleet-session', '')
        if not re.fullmatch(r'[0-9a-f]{32}', user) or len(session) > 200 or any(ord(c) < 32 or ord(c) > 126 for c in session):
            raise HTTPException(422, 'invalid_model_context')
        if request.headers.get('content-encoding', 'identity') != 'identity':
            raise HTTPException(415, 'request_encoding_not_supported')
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise HTTPException(422, 'invalid_json') from None
        async def disconnected():
            while (await request.receive())['type'] != 'http.disconnect':
                pass
        operation = asyncio.create_task(app.state.broker.open_response(user, session, body))
        disconnect = asyncio.create_task(disconnected())
        try:
            done, _ = await asyncio.wait((operation, disconnect), return_when=asyncio.FIRST_COMPLETED)
            if disconnect in done:
                if operation.done() and not operation.cancelled() and operation.exception() is None:
                    account_id, response = operation.result()
                    app.state.broker.streams.get(account_id, set()).discard(response)
                    await response.aclose()
                else:
                    operation.cancel()
                    with contextlib.suppress(asyncio.CancelledError, HTTPException, httpx.HTTPError):
                        await operation
                return Response(status_code=499)
            account_id, response = await operation
        finally:
            disconnect.cancel()
            await asyncio.gather(disconnect, return_exceptions=True)
            if not operation.done():
                operation.cancel()
                await asyncio.gather(operation, return_exceptions=True)
        return StreamingResponse(app.state.broker.stream(account_id, response), media_type='text/event-stream',
                                 headers={'X-Accel-Buffering': 'no'})

    return app
