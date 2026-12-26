import asyncio
import contextlib
import json
import re
import secrets

import httpx
from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, StreamingResponse


MODEL_PATH = '/fleet/models/codex/v1/responses'


class Codex:
    def __init__(self, settings, state):
        self.settings, self.state = settings, state
        self.client = httpx.AsyncClient(trust_env=False, follow_redirects=False,
            timeout=httpx.Timeout(connect=5, read=310, write=60, pool=5),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8))
        self.slots = asyncio.Semaphore(4)

    def url(self, path):
        if not self.settings.codex_broker_url:
            raise HTTPException(503, 'Codex 接入尚未配置')
        return self.settings.codex_broker_url.rstrip('/') + path

    async def call(self, method, path, data=None):
        try:
            async with self.client.stream(method, self.url(path), json=data,
                    headers={'Authorization': 'Bearer ' + self.settings.controller_token}, timeout=40) as response:
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 2 * 1024 * 1024:
                        raise HTTPException(502, 'Codex 服务返回过大的数据')
                if response.status_code >= 300:
                    raise HTTPException(response.status_code if response.status_code in (400, 403, 404, 409, 413, 422, 429, 503) else 502,
                                        'Codex 操作失败，请检查账号状态后重试')
                value = json.loads(raw)
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, 'Codex 服务暂不可用，请稍后重试') from None
        return value

    def public(self, value):
        # Deliberate metadata projection, also guarding against accidental broker fields.
        fields = {'active_id', 'id', 'label', 'email', 'status', 'active', 'expires_at', 'updated_at',
                  'model_count', 'catalog_error', 'verification_url', 'user_code', 'interval',
                  'account_id', 'error', 'enabled', 'stale'}
        if not isinstance(value, dict):
            raise HTTPException(502, 'Codex 服务返回无效数据')
        result = {key: item for key, item in value.items() if key in fields and isinstance(item, (str, int, float, bool, type(None)))}
        for field in ('accounts', 'logins'):
            if field in value:
                if not isinstance(value[field], list):
                    raise HTTPException(502, 'Codex 账号列表无效')
                result[field] = [self.public(item) for item in value[field]]
        return result

    async def authenticate(self, headers):
        values = headers.getlist('authorization')
        match = re.fullmatch(r'Bearer cfm_([0-9a-f]{32})_([A-Za-z0-9_-]{43})', values[0]) if len(values) == 1 else None
        if not match:
            raise HTTPException(401, '有效的实例模型凭证是必需的')
        uid, token = match.groups()
        user = self.state.store.user(uid)
        if not user or user['disabled']:
            raise HTTPException(401, '账号模型访问已失效')
        try:
            access = await self.state.controller.call('GET', f'/v1/instances/{uid}/model-access')
        except HTTPException as error:
            if error.status_code == 503:
                raise
            raise HTTPException(401, '实例模型访问已失效') from None
        expected = access.get('token') if isinstance(access, dict) else None
        if not isinstance(expected, str) or not secrets.compare_digest(expected, token):
            raise HTTPException(401, '实例模型访问已失效')
        user = self.state.store.user(uid)
        if not user or user['disabled']:
            raise HTTPException(401, '账号模型访问已失效')
        return uid

    async def serve(self, scope, receive, send):
        headers = Headers(scope=scope)
        async def error(status, message):
            await JSONResponse({'error': {'message': message, 'type': 'platform_model_error'}}, status,
                               headers={'Cache-Control': 'no-store'})(scope, receive, send)
        if scope['type'] != 'http' or scope.get('method') != 'POST':
            if scope['type'] == 'websocket':
                await send({'type': 'websocket.close', 'code': 4403})
            else:
                await error(405, '此模型入口仅接受 HTTP POST')
            return
        if headers.getlist('host') not in ([self.settings.authority], [self.settings.model_proxy_host]):
            return await error(421, '不接受此主机名')
        if headers.getlist('origin'):
            return await error(403, '模型入口使用实例凭证，不接受浏览器来源')
        if headers.get('content-encoding', 'identity') != 'identity':
            return await error(415, '请使用未压缩的模型请求')
        try:
            uid = await self.authenticate(headers)
            url = self.url('/v1/responses')
            await asyncio.wait_for(self.slots.acquire(), 1)
        except HTTPException as failure:
            return await error(failure.status_code, failure.detail)
        except TimeoutError:
            return await error(503, '模型连接数量已达上限')
        upstream = None
        revocation = None
        try:
            body = bytearray()
            while True:
                message = await receive()
                if message['type'] == 'http.disconnect':
                    return
                body.extend(message.get('body', b''))
                if len(body) > 32 * 1024 * 1024:
                    return await error(413, '模型请求不能超过 32 MiB')
                if not message.get('more_body'):
                    break
            session = headers.get('x-opencode-session') or headers.get('session-id') or ''
            if len(session) > 200 or any(ord(c) < 32 or ord(c) > 126 for c in session):
                return await error(422, '无效的模型会话标识')
            request = self.client.build_request('POST', url, content=bytes(body), headers={
                'Authorization': 'Bearer ' + self.settings.controller_token, 'Content-Type': 'application/json',
                'Accept-Encoding': 'identity', 'X-Fleet-User-Id': uid, 'X-Fleet-Session': session})
            async def disconnected():
                while (await receive())['type'] != 'http.disconnect':
                    pass
            async def watch_account():
                while True:
                    user = self.state.store.user(uid)
                    if not user or user['disabled']:
                        return
                    await asyncio.sleep(0.5)
            revocation = asyncio.create_task(watch_account())
            handshake = asyncio.create_task(self.client.send(request, stream=True))
            disconnect = asyncio.create_task(disconnected())
            try:
                done, _ = await asyncio.wait((handshake, disconnect, revocation), return_when=asyncio.FIRST_COMPLETED)
                if disconnect in done or revocation in done:
                    if handshake.done() and not handshake.cancelled() and handshake.exception() is None:
                        upstream = handshake.result()
                    else:
                        handshake.cancel()
                        await asyncio.gather(handshake, return_exceptions=True)
                    if disconnect not in done:
                        await error(401, '账号模型访问已失效')
                    return
                upstream = await handshake
            finally:
                disconnect.cancel()
                await asyncio.gather(disconnect, return_exceptions=True)
                if not handshake.done():
                    handshake.cancel()
                    await asyncio.gather(handshake, return_exceptions=True)
            if upstream.status_code != 200:
                status = upstream.status_code
                detail = None
                try:
                    raw = bytearray()
                    async for chunk in upstream.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 16384:
                            break
                    detail = json.loads(raw).get('detail')
                except (ValueError, AttributeError):
                    pass
                if not isinstance(detail, str):
                    detail = None
                messages = {
                    'codex_quota_exhausted': '共享 Codex 账号额度不足，请联系管理员',
                    'reauthorization_required': '共享 Codex 账号需要管理员重新授权',
                    'session_account_removed': '此会话绑定的 Codex 账号已移除，请新建会话',
                    'session_account_disabled': '此会话绑定的 Codex 账号已停用',
                    'model_not_available_for_account': '当前共享账号不支持此模型',
                    'codex_not_connected': '平台尚未连接共享 Codex 账号',
                }
                return await error(status if status in (400, 401, 403, 409, 413, 422, 429, 503) else 502,
                                   messages.get(detail, 'Codex 请求失败，请联系管理员检查账号状态'))

            async def chunks():
                try:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                except httpx.HTTPError:
                    yield b'event: error\ndata: {"type":"error","code":"upstream_disconnected","message":"Codex stream disconnected"}\n\n'

            response = StreamingResponse(chunks(), media_type='text/event-stream',
                headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
            started = False
            async def track(message):
                nonlocal started
                if message['type'] == 'http.response.start':
                    started = True
                await send(message)
            operation = asyncio.create_task(response(scope, receive, track))
            try:
                done, _ = await asyncio.wait((operation, revocation), return_when=asyncio.FIRST_COMPLETED)
                if operation in done:
                    await operation
                else:
                    operation.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await operation
                    if started:
                        with contextlib.suppress(OSError, RuntimeError):
                            await send({'type': 'http.response.body', 'body': b'', 'more_body': False})
                    else:
                        await error(401, '账号模型访问已失效')
            finally:
                operation.cancel()
                revocation.cancel()
                await asyncio.gather(operation, revocation, return_exceptions=True)
        except httpx.HTTPError:
            if upstream is None or upstream.status_code != 200:
                await error(503, 'Codex 服务暂不可用')
        finally:
            if revocation is not None:
                revocation.cancel()
                await asyncio.gather(revocation, return_exceptions=True)
            if upstream is not None:
                await upstream.aclose()
            self.slots.release()
