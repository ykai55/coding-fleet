import asyncio
import contextlib
import gzip
import io
import json
import logging
import re
import socket
import sqlite3
import tempfile
import time
import unittest
from http.cookies import SimpleCookie
from unittest.mock import patch

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from gateway.app import create_app
from gateway.config import Settings
from gateway.controller import Controller
from gateway.proxy import Proxy
from gateway.store import Store, digest


class FakeController:
    def __init__(self, port):
        self.port, self.records, self.calls, self.releases = port, {}, [], {}
        self.current = None
        self.stop_failure = False

    async def call(self, method, path, data=None):
        self.calls.append((method, path, data))
        if path == '/v1/system':
            return {'ready': True, 'quota_mode': 'development', 'quota_enforced': False}
        if path == '/v1/releases':
            if method == 'POST':
                if data['id'] in self.releases:
                    raise HTTPException(409)
                self.releases[data['id']] = data
                return {'id': data['id']}
            return {'current': self.current, 'releases': [{'id': key} for key in self.releases]}
        if path.endswith('/activate'):
            self.current = path.split('/')[-2]
            return {'current': self.current}
        parts = path.strip('/').split('/')
        uid = parts[2]
        if method == 'PUT':
            self.records[uid] = {'env': {}, **self.records.get(uid, {}), **data, 'id': uid, 'status': self.records.get(uid, {}).get('status', 'stopped'),
                'backend_url': f'http://coding-user-{uid}:{self.port}',
                'backend_password': 'backend-secret-' + uid, 'image': 'test-runtime'}
        if uid not in self.records:
            raise HTTPException(404)
        if len(parts) == 4 and parts[3] == 'stats':
            return {'cpu_percent': 12.5, 'memory_bytes': 1048576, 'memory_limit_bytes': 2147483648,
                'disk_used_bytes': None, 'disk_limit_bytes': 21474836480, 'disk_enforced': False,
                'status': self.records[uid]['status'], 'backend_password': 'hidden-stats-secret', 'env': {'KEY': 'secret'}}
        if len(parts) == 4:
            action = parts[3]
            if action == 'stop' and self.stop_failure:
                raise HTTPException(503)
            self.records[uid]['status'] = 'stopped' if action == 'stop' else 'running'
        return dict(self.records[uid])


def listen_socket():
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('127.0.0.1', 0))
    return sock


class GatewayIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.clients, self.servers, self.tasks = [], [], []
        self.backend_socket, self.gateway_socket = listen_socket(), listen_socket()
        self.backend_port = self.backend_socket.getsockname()[1]
        self.gateway_port = self.gateway_socket.getsockname()[1]
        self.controller = FakeController(self.backend_port)
        self.backend_sessions, self.handshakes, self.requests = {}, [], []
        self.backend_connections = []
        self.html_body = b'<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; connect-src \'none\'"><script nonce="original">window.appLoaded=true;</script></head><body>app</body></html>'
        self.html_encoding = 'identity'
        backend = FastAPI()

        @backend.post('/auth/session')
        async def backend_login(request: Request):
            uid = request.headers['host'].split(':')[0].removeprefix('coding-user-')
            data = await request.json()
            self.handshakes.append(uid)
            if data != {'password': self.controller.records[uid]['backend_password']}:
                return JSONResponse({}, 401)
            cookie = 'backend-cookie-' + str(len(self.handshakes)) + '-' + uid
            self.backend_sessions[uid] = cookie
            response = JSONResponse({'authenticated': True})
            response.set_cookie('oc_ui_session', cookie, httponly=True)
            return response

        @backend.api_route('/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'HEAD'])
        async def backend_http(request: Request, path: str):
            uid = request.headers['host'].split(':')[0].removeprefix('coding-user-')
            cookies = SimpleCookie(request.headers.get('cookie', ''))
            self.requests.append((path, dict(request.headers)))
            self.backend_connections.append(request.client.port)
            if cookies.get('oc_ui_session') is None or cookies['oc_ui_session'].value != self.backend_sessions.get(uid):
                return JSONResponse({}, 401)
            if path == 'auth/session':
                return {'authenticated': True}
            if path in {'', 'index.html', 'preview.html'}:
                body = gzip.compress(self.html_body) if self.html_encoding == 'gzip' else self.html_body
                return Response(body, media_type='text/html', headers={
                    'Content-Encoding': self.html_encoding, 'ETag': '"old-html"', 'Digest': 'stale-digest',
                    'Content-Security-Policy': "default-src 'none'; script-src 'nonce-original' 'strict-dynamic'; connect-src 'none'; object-src 'none'"})
            if path == 'events':
                async def events():
                    yield b'data: connected\n\n'
                    await asyncio.sleep(3600)
                return StreamingResponse(events(), media_type='text/event-stream')
            if path == 'events-once':
                async def one_event():
                    yield b'data: connected\n\n'
                return StreamingResponse(one_event(), media_type='text/event-stream')
            if path == 'redirect':
                return RedirectResponse('http://evil.example/steal')
            if path == 'local-redirect':
                return RedirectResponse(f'http://coding-user-{uid}:{self.backend_port}/target')
            data = await request.body()
            response = JSONResponse({'uid': uid, 'body': data.decode(), 'path': path,
                                     'query': request.scope['query_string'].decode()})
            response.headers.append('set-cookie', 'app_pref=dark; Domain=localhost; Path=/')
            response.headers.append('set-cookie', 'platform_session=attacker; Path=/')
            return response

        @backend.websocket('/ws')
        async def backend_ws(ws: WebSocket):
            uid = ws.headers['host'].split(':')[0].removeprefix('coding-user-')
            cookies = SimpleCookie(ws.headers.get('cookie', ''))
            if cookies.get('oc_ui_session') is None or cookies['oc_ui_session'].value != self.backend_sessions.get(uid):
                await ws.close()
                return
            self.requests.append(('ws', dict(ws.headers)))
            await ws.accept(subprotocol='echo' if 'echo' in ws.scope.get('subprotocols', []) else None)
            try:
                while True:
                    message = await ws.receive()
                    if message['type'] == 'websocket.disconnect':
                        return
                    if message.get('bytes') is not None:
                        await ws.send_bytes(message['bytes'])
                    else:
                        await ws.send_text(uid + ':' + message['text'])
            except (RuntimeError, OSError):
                pass

        original = socket.getaddrinfo

        def resolve(host, port, *args, **kwargs):
            name = host.decode() if isinstance(host, bytes) else host
            if name == 'localhost' or name.endswith('.localhost') or name.startswith('coding-user-'):
                host = '127.0.0.1'
            return original(host, port, *args, **kwargs)

        self.dns = patch('socket.getaddrinfo', side_effect=resolve)
        self.dns.start()
        self.settings = Settings(database=self.temp.name + '/platform.sqlite',
            platform_origin=f'http://localhost:{self.gateway_port}', backend_port=self.backend_port,
            admin_password='admin-test-password', controller_token='controller-test-token', upload_bytes=1024)
        self.app = create_app(self.settings, self.controller)
        await self.start_server(backend, self.backend_socket)
        await self.start_server(self.app, self.gateway_socket)
        self.admin = self.client(self.settings.platform_origin)
        await self.login(self.admin, 'admin', 'admin-test-password')
        self.admin_csrf = (await self.admin.get('/_platform/api/me')).json()['csrf']
        response = await self.write(self.admin, '/_platform/api/users',
                                    {'username': 'alice', 'password': 'alice-test-password'})
        self.assertEqual(response.status_code, 201, response.text)
        self.uid = response.json()['id']
        response = await self.write(self.admin, '/_platform/api/instances/' + self.uid,
            {'cpu': 2, 'memory_mb': 2048, 'disk_gb': 20, 'env': {'API_KEY': 'hidden-env-value'}}, method='PUT')
        self.assertEqual(response.status_code, 200, response.text)
        await self.write(self.admin, f'/_platform/api/instances/{self.uid}/start', {})
        self.alice = self.client(self.settings.platform_origin)
        await self.login(self.alice, 'alice', 'alice-test-password')

    async def start_server(self, app, sock):
        server = uvicorn.Server(uvicorn.Config(app, log_level='critical', access_log=False,
            proxy_headers=False, ws='websockets', timeout_graceful_shutdown=2))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        self.servers.append(server)
        self.tasks.append(task)
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(.01)

    def client(self, origin):
        client = httpx.AsyncClient(base_url=origin, trust_env=False, timeout=10)
        self.clients.append(client)
        return client

    async def login(self, client, username, password):
        response = await client.get('/_platform/login')
        self.assertEqual(response.status_code, 200)
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', response.text)[1]
        response = await client.post('/_platform/login', json={'username': username, 'password': password, 'csrf': csrf},
                                     headers={'Origin': str(client.base_url).rstrip('/')})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['clear-site-data'], '"cache", "storage"')
        self.assertTrue(response.json()['account_id'])
        self.assertIn(response.json()['redirect'], {'/', '/_platform/?notice=stopped', '/_platform/?notice=missing'})
        self.assertIn(self.settings.cookie + '=', response.headers['set-cookie'])
        return response

    async def write(self, client, path, data, method='POST'):
        csrf = (await client.get('/_platform/api/me')).json()['csrf']
        return await client.request(method, path, json=data, headers={
            'Origin': str(client.base_url).rstrip('/'), 'X-CSRF-Token': csrf})

    async def asyncTearDown(self):
        for client in self.clients:
            await client.aclose()
        for server in self.servers:
            server.should_exit = True
        await asyncio.gather(*self.tasks)
        self.backend_socket.close()
        self.gateway_socket.close()
        self.dns.stop()
        self.temp.cleanup()

    async def test_single_login_private_cookie_sanitization_and_restart(self):
        response = await self.alice.get('/auth/session')
        self.assertEqual(response.json(), {'authenticated': True})
        self.assertNotIn('oc_ui_session', response.headers.get('set-cookie', ''))
        platform_token = self.alice.cookies.get('platform_session')
        response = await self.alice.get('/echo?q=a%2Fb', headers={'Authorization': 'Bearer platform-secret',
            'Forwarded': 'host=evil', 'X-Forwarded-Host': 'evil', 'X-Forwarded-User': 'root', 'X-Forwarded-Proto': 'https',
            'Cookie': f'platform_session={platform_token}; platform_handoff=private-nonce; app_cookie=allowed'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['query'], 'q=a%2Fb')
        received = self.requests[-1][1]
        self.assertNotIn('authorization', received)
        self.assertNotIn('forwarded', received)
        self.assertNotIn('x-forwarded-user', received)
        self.assertEqual(received['host'], f'coding-user-{self.uid}:{self.backend_port}')
        self.assertEqual(received['x-forwarded-host'], f'localhost:{self.gateway_port}')
        self.assertEqual(received['x-forwarded-proto'], 'http')
        self.assertNotIn('platform_session', received['cookie'])
        self.assertNotIn('platform_handoff', received['cookie'])
        self.assertNotIn('app_cookie=allowed', received['cookie'])
        self.assertIn('oc_ui_session=', received['cookie'])
        self.assertNotIn('Domain=', response.headers['set-cookie'])
        self.assertNotIn('platform_session', response.headers['set-cookie'])
        self.assertIn(f'cf_{self.uid}_app_pref=dark', response.headers['set-cookie'])
        await self.alice.get('/echo')
        self.assertIn('app_pref=dark', self.requests[-1][1]['cookie'])
        self.assertNotIn(f'cf_{self.uid}_app_pref', self.requests[-1][1]['cookie'])
        self.assertEqual(len(self.handshakes), 1)
        self.backend_sessions.clear()  # Runtime JWT rotation / restart.
        self.assertEqual((await self.alice.get('/auth/session')).status_code, 200)
        self.assertEqual(len(self.handshakes), 2)
        self.controller.records[self.uid]['backend_password'] = 'new-generation-password'
        self.assertEqual((await self.alice.get('/auth/session')).status_code, 200)
        self.assertEqual(len(self.handshakes), 3)
        self.app.state.proxy.cookies.clear()  # Gateway restart re-handshakes.
        self.assertEqual((await self.alice.get('/auth/session')).status_code, 200)
        self.assertEqual(len(self.handshakes), 4)
        self.assertEqual((await self.alice.get('/redirect')).status_code, 502)
        response = await self.alice.get('/local-redirect')
        self.assertEqual(response.headers['location'], self.settings.platform_origin + '/target')

    async def test_host_origin_csrf_and_admin_boundaries(self):
        self.assertEqual((await self.admin.get('/health', headers={'Host': 'evil.example'})).status_code, 421)
        self.assertEqual((await self.admin.get('/health', headers={'Host': f'{self.uid}.evil.localhost:{self.gateway_port}'})).status_code, 421)
        self.assertEqual((await self.alice.get('/_platform/api/users')).status_code, 403)
        self.assertEqual((await self.alice.post('/_platform/api/instances/' + self.uid + '/start', json={},
            headers={'Origin': str(self.alice.base_url).rstrip('/')})).status_code, 403)
        self.assertEqual((await self.alice.post('/echo', json={}, headers={'Origin': self.settings.platform_origin})).status_code, 200)
        self.assertEqual((await self.alice.post('/echo', json={})).status_code, 403)
        self.assertEqual((await self.write(self.alice, '/auth/session', {'password': 'platform-password'})).status_code, 403)
        self.assertEqual((await self.write(self.alice, '/auth/reset', {})).status_code, 403)
        other = 'a' * 32 if self.uid != 'a' * 32 else 'b' * 32
        self.assertEqual((await self.alice.get('/echo', headers={'Host': f'{other}.localhost:{self.gateway_port}'})).status_code, 421)
        token = self.alice.cookies.get('platform_session')
        self.assertEqual((await self.alice.get('/echo', headers={'Cookie': f'platform_session={token}; platform_session={token}'})).status_code, 401)
        anonymous = self.client(self.settings.platform_origin)
        self.assertEqual((await anonymous.get('/', headers={'Accept': 'text/html'})).headers['location'], '/_platform/login')
        self.assertEqual((await anonymous.get('/events')).status_code, 401)
        admin_id = (await self.admin.get('/_platform/api/me')).json()['id']
        self.assertEqual((await self.write(self.alice, f'/_platform/api/instances/{admin_id}/stop', {})).status_code, 403)

    async def test_upload_limits_backpressure_and_no_write_replay(self):
        origin = str(self.alice.base_url).rstrip('/')
        response = await self.alice.post('/echo', content=b'x' * 1025, headers={'Origin': origin})
        self.assertEqual(response.status_code, 413)
        async def chunks():
            for _ in range(5):
                yield b'x' * 250
                await asyncio.sleep(.01)
        response = await self.alice.post('/echo', content=chunks(), headers={'Origin': origin})
        self.assertEqual(response.status_code, 413, response.text)
        response = await self.alice.post('/echo', content=b'hello', headers={'Origin': origin})
        self.assertEqual(response.json()['body'], 'hello')
        self.backend_sessions.clear()
        count = len(self.requests)
        response = await self.alice.post('/echo', content=b'mutation', headers={'Origin': origin})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(self.requests), count + 1)
        self.assertEqual((await self.alice.post('/echo', content=b'mutation', headers={'Origin': origin})).status_code, 200)

    async def test_mixed_keepalive_request_framing(self):
        origin = str(self.alice.base_url).rstrip('/')
        connection_start = len(self.backend_connections)
        async def unknown_body():
            yield b'unknown-'
            await asyncio.sleep(.01)
            yield b'length'
        for _ in range(3):
            for method, body in [('GET', None), ('POST', b'{"title":"framing"}'),
                                 ('PATCH', b'{"model":"test"}'), ('HEAD', None), ('POST', b''),
                                 ('PUT', unknown_body())]:
                response = await self.alice.request(method, '/echo', content=body, headers={
                    'Origin': origin, 'Content-Type': 'application/json'})
                self.assertEqual(response.status_code, 200, response.text)
                headers = self.requests[-1][1]
                if method == 'PUT':
                    self.assertEqual(headers.get('transfer-encoding'), 'chunked')
                    self.assertNotIn('content-length', headers)
                    self.assertEqual(response.json()['body'], 'unknown-length')
                else:
                    self.assertNotIn('transfer-encoding', headers, f'{method}: {headers}')
                    if body is not None:
                        self.assertEqual(headers.get('content-length'), str(len(body)))
                        self.assertEqual(response.json()['body'], body.decode())
            async with self.alice.stream('GET', '/events-once') as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual([line async for line in response.aiter_lines()], ['data: connected', ''])
            self.assertNotIn('transfer-encoding', self.requests[-1][1])
        self.assertEqual(len(set(self.backend_connections[connection_start:])), 1,
                         'Regression must exercise reuse of the same upstream TCP connection')

    async def test_websocket_handshake_logs_do_not_leak_query(self):
        origin = str(self.alice.base_url).rstrip('/')
        token = self.alice.cookies.get('platform_session')
        logger = logging.getLogger('uvicorn.error')
        old_handlers, old_level, old_propagate = logger.handlers[:], logger.level, logger.propagate
        stdout, stderr = io.StringIO(), io.StringIO()
        logger.handlers = [logging.StreamHandler(stdout), logging.StreamHandler(stderr)]
        logger.setLevel(logging.INFO)
        logger.propagate = False
        canary = 'GATEWAY_QUERY_TOKEN_CANARY_409872'
        try:
            async with connect(origin.replace('http:', 'ws:') + '/ws?oc_url_token=' + canary, origin=origin,
                additional_headers={'Cookie': 'platform_session=' + token}, proxy=None) as ws:
                await ws.send('logger-probe')
                self.assertEqual(await ws.recv(), self.uid + ':logger-probe')
            with self.assertRaises(InvalidStatus):
                async with connect(origin.replace('http:', 'ws:') + '/ws?oc_url_token=' + canary,
                    origin='http://invalid.example', proxy=None):
                    self.fail('Cross-origin WebSocket accepted')
            logger.error('gateway-error-diagnostic-retained')
        finally:
            logger.handlers, logger.level, logger.propagate = old_handlers, old_level, old_propagate
        for output in (stdout.getvalue(), stderr.getvalue()):
            self.assertIn('gateway-error-diagnostic-retained', output)
            self.assertNotIn(canary, output)

    async def test_admin_lifecycle_release_and_secrets(self):
        response = await self.alice.get('/_platform/api/instances/' + self.uid)
        for secret in ['backend_url', 'backend_password', 'hidden-env-value', 'env']:
            self.assertNotIn(secret, response.text)
        self.assertFalse((await self.alice.get('/_platform/api/system')).json()['quota_enforced'])
        response = await self.write(self.admin, '/_platform/api/instances/' + self.uid,
            {'cpu': 2, 'memory_mb': 2048, 'disk_gb': 20, 'env': {'OPENCHAMBER_UI_PASSWORD': 'bad'}}, method='PUT')
        self.assertEqual(response.status_code, 422)
        self.assertEqual((await self.write(self.alice, f'/_platform/api/instances/{self.uid}/rebuild', {})).status_code, 403)
        release = {'id': 'v1', 'config': {'model': 'test/model'}, 'rules': {}, 'skills': {}}
        self.assertEqual((await self.write(self.admin, '/_platform/api/releases', release)).status_code, 201)
        self.assertEqual((await self.write(self.admin, '/_platform/api/releases', release)).status_code, 409)
        self.assertEqual((await self.write(self.admin, '/_platform/api/releases/v1/activate', {})).json(), {'current': 'v1'})
        self.assertEqual((await self.admin.get('/_platform/api/releases')).json()['current'], 'v1')
        self.assertFalse(any('/stats' in call[1] for call in self.controller.calls))
        self.controller.stop_failure = True
        response = await self.write(self.admin, f'/_platform/api/users/{self.uid}/disable', {})
        self.assertEqual(response.status_code, 503)
        self.assertTrue(self.app.state.store.user(self.uid)['disabled'])
        self.assertEqual((await self.alice.get('/echo')).status_code, 401)
        self.controller.stop_failure = False
        self.assertEqual((await self.write(self.admin, f'/_platform/api/users/{self.uid}/disable', {})).status_code, 200)
        self.assertEqual(self.controller.records[self.uid]['status'], 'stopped')
        self.assertEqual((await self.write(self.admin, f'/_platform/api/instances/{self.uid}/start', {})).status_code, 409)

    async def test_idle_sse_and_websocket_cancel_on_logout_reset_disable(self):
        for action in ['logout', 'reset', 'disable']:
            with self.subTest(action=action):
                if action != 'logout':
                    await self.login(self.alice, 'alice', 'alice-test-password')
                token = self.alice.cookies.get('platform_session')
                origin = str(self.alice.base_url).rstrip('/')
                async with self.alice.stream('GET', '/events') as response:
                    self.assertEqual(response.status_code, 200)
                    lines = response.aiter_lines()
                    self.assertEqual(await anext(lines), 'data: connected')
                    self.assertEqual(await anext(lines), '')
                    async with connect(origin.replace('http:', 'ws:') + '/ws', origin=origin,
                        additional_headers={'Cookie': f'platform_session={token}'}, subprotocols=['echo'], proxy=None) as ws:
                        self.assertEqual(ws.subprotocol, 'echo')
                        await ws.send('hello')
                        self.assertEqual(await ws.recv(), self.uid + ':hello')
                        await ws.send(b'\x00\x01')
                        self.assertEqual(await ws.recv(), b'\x00\x01')
                        start = time.monotonic()
                        if action == 'logout':
                            result = await self.write(self.alice, '/_platform/logout', {})
                        elif action == 'reset':
                            result = await self.write(self.admin, f'/_platform/api/users/{self.uid}/password', {'password': 'alice-test-password'})
                        else:
                            result = await self.write(self.admin, f'/_platform/api/users/{self.uid}/disable', {})
                        self.assertEqual(result.status_code, 200)
                        with self.assertRaises(ConnectionClosed):
                            await asyncio.wait_for(ws.recv(), 3)
                        with self.assertRaises(StopAsyncIteration):
                            await asyncio.wait_for(anext(lines), 3)
                        self.assertLess(time.monotonic() - start, 3)
                self.assertEqual((await self.alice.get('/echo', headers={'Cookie': 'platform_session=' + token})).status_code, 401)

    async def test_websocket_origin_and_ssrf_rejection(self):
        origin = str(self.alice.base_url).rstrip('/')
        token = self.alice.cookies.get('platform_session')
        for supplied_origin in [None, 'null', 'http://invalid.example']:
            with self.assertRaises(InvalidStatus):
                async with connect(origin.replace('http:', 'ws:') + '/ws', origin=supplied_origin,
                    additional_headers={'Cookie': 'platform_session=' + token}, proxy=None):
                    self.fail('Cross-origin connection accepted')
        self.controller.records[self.uid]['backend_url'] = 'http://169.254.169.254:80/'
        count = len(self.handshakes)
        self.assertEqual((await self.alice.get('/echo')).status_code, 502)
        self.assertEqual(len(self.handshakes), count)

    async def test_session_hash_persistence_and_expiry(self):
        token = self.alice.cookies.get('platform_session')
        row = self.app.state.store.db.execute('SELECT * FROM sessions WHERE hash=?', (digest(token),)).fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn(token, tuple(row))
        self.assertTrue(self.app.state.store.user(self.uid)['password_hash'].startswith('$argon2id$'))
        self.settings.admin_password = 'changed-bootstrap-password'
        reopened = Store(self.settings)
        try:
            session = reopened.session(token, f'localhost:{self.gateway_port}')
            self.assertEqual(session['id'], self.uid)
            self.assertEqual(reopened.by_username('admin')['password_hash'], self.app.state.store.by_username('admin')['password_hash'])
        finally:
            reopened.db.close()
        self.app.state.store.db.execute('UPDATE sessions SET expires=? WHERE hash=?', (time.time() - 1, digest(token)))
        self.assertEqual((await self.alice.get('/echo')).status_code, 401)

    async def test_failed_login_challenge_replay_and_json_bounds(self):
        client = self.client(self.settings.platform_origin)
        page = await client.get('/_platform/login')
        csrf = re.search(r'name="csrf-token" content="([^"]+)"', page.text)[1]
        headers = {'Origin': str(client.base_url).rstrip('/')}
        data = {'username': 'alice', 'password': 'wrong-password', 'csrf': csrf}
        self.assertEqual((await client.post('/_platform/login', json=data, headers=headers)).status_code, 401)
        data['password'] = 'alice-test-password'
        self.assertEqual((await client.post('/_platform/login', json=data, headers=headers)).status_code, 403)
        self.assertEqual((await client.get('/echo')).status_code, 401)
        await self.login(client, 'alice', 'alice-test-password')
        self.assertEqual((await client.get('/_platform/api/me')).status_code, 200)
        response = await self.admin.post('/_platform/api/releases', content=b'{"id":"v2","config":{"x":NaN}}',
            headers={'Origin': self.settings.platform_origin, 'X-CSRF-Token': self.admin_csrf})
        self.assertEqual(response.status_code, 400)
        response = await self.admin.post('/_platform/api/users', content=b'x' * 8193,
            headers={'Origin': self.settings.platform_origin, 'X-CSRF-Token': self.admin_csrf})
        self.assertEqual(response.status_code, 413)

    async def test_unified_login_autoroute_and_dashboard(self):
        self.assertEqual((await self.alice.get('/_platform/health')).json(), {'status': 'ok'})
        self.assertEqual((await self.alice.get('/health')).status_code, 200)
        root = await self.alice.get('/')
        self.assertEqual(root.status_code, 200)
        self.assertIn('/_platform/bridge.js', root.text)
        dashboard = await self.alice.get('/_platform/')
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('开发平台', dashboard.text)
        self.assertEqual((await self.alice.get('/_platform/api/me')).json()['instance_url'], self.settings.platform_origin + '/')
        self.assertEqual((await self.alice.get('/_platform/connect')).status_code, 404)
        self.assertEqual((await self.alice.get('/_platform/authorize')).status_code, 404)
        self.assertEqual((await self.alice.get('/_platform/consume')).status_code, 404)
        self.controller.records[self.uid]['status'] = 'stopped'
        self.assertEqual((await self.alice.get('/')).headers['location'], '/_platform/?notice=stopped')
        stopped = await self.alice.get('/_platform/?notice=stopped')
        self.assertIn('实例当前已停止', stopped.text)
        del self.controller.records[self.uid]
        self.assertEqual((await self.alice.get('/')).headers['location'], '/_platform/?notice=missing')
        missing = await self.alice.get('/_platform/?notice=missing')
        self.assertIn('实例尚未配置', missing.text)

    async def test_same_origin_selects_backend_and_filters_other_account_cookies(self):
        admin_id = (await self.admin.get('/_platform/api/me')).json()['id']
        configured = await self.write(self.admin, f'/_platform/api/instances/{admin_id}',
            {'cpu': 2, 'memory_mb': 2048, 'disk_gb': 20}, method='PUT')
        self.assertEqual(configured.status_code, 200, configured.text)
        self.assertEqual((await self.write(self.admin,
            f'/_platform/api/instances/{admin_id}/start', {})).status_code, 200)
        token = self.admin.cookies.get(self.settings.cookie)
        response = await self.admin.get('/echo', headers={'Cookie':
            f'{self.settings.cookie}={token}; cf_{self.uid}_app_pref=alice-secret'})
        self.assertEqual(response.status_code, 200, response.text)
        received = self.requests[-1][1]
        self.assertEqual(received['host'], f'coding-user-{admin_id}:{self.backend_port}')
        self.assertNotIn('alice-secret', received['cookie'])
        self.assertIn(f'cf_{admin_id}_app_pref=dark', response.headers['set-cookie'])

    async def test_logout_revokes_only_one_session_family(self):
        central2 = self.client(self.settings.platform_origin)
        await self.login(central2, 'alice', 'alice-test-password')
        self.assertEqual((await central2.get('/echo')).status_code, 200)
        logout = await self.write(self.alice, '/_platform/logout', {})
        self.assertEqual(logout.headers['clear-site-data'], '"cache", "storage"')
        cleared = SimpleCookie(logout.headers['set-cookie'])[self.settings.cookie]
        self.assertEqual(cleared.value, '')
        self.assertEqual(cleared['max-age'], '0')
        self.assertEqual((await self.alice.get('/echo')).status_code, 401)
        self.assertEqual((await central2.get('/_platform/api/me')).status_code, 200)
        self.assertEqual((await central2.get('/echo')).status_code, 200)

    async def test_quota_only_preserves_env_and_explicit_clear(self):
        path = f'/_platform/api/instances/{self.uid}'
        limits = {'cpu': 3, 'memory_mb': 4096, 'disk_gb': 30}
        response = await self.write(self.admin, path, limits, method='PUT')
        self.assertEqual(response.status_code, 200, response.text)
        sent = [call for call in self.controller.calls if call[0] == 'PUT'][-1][2]
        self.assertNotIn('env', sent)
        self.assertEqual(self.controller.records[self.uid]['env'], {'API_KEY': 'hidden-env-value'})
        self.assertNotIn('hidden-env-value', response.text)
        response = await self.write(self.admin, path, {**limits, 'env': None}, method='PUT')
        self.assertEqual(response.status_code, 422)
        response = await self.write(self.admin, path, {**limits, 'env': {}}, method='PUT')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.controller.records[self.uid]['env'], {})
        self.assertEqual([call for call in self.controller.calls if call[0] == 'PUT'][-1][2]['env'], {})

    async def test_stats_authorization_redaction_cache_and_unknown_release(self):
        path = f'/_platform/api/instances/{self.uid}/stats'
        response = await self.alice.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'cpu_percent': 12.5, 'memory_bytes': 1048576,
            'memory_limit_bytes': 2147483648, 'disk_used_bytes': None, 'disk_limit_bytes': 21474836480,
            'disk_enforced': False, 'status': 'running'})
        self.assertNotIn('secret', response.text)
        count = len([call for call in self.controller.calls if call[1].endswith('/stats')])
        await self.admin.get(path)
        self.assertEqual(len([call for call in self.controller.calls if call[1].endswith('/stats')]), count)
        stored = self.app.state.stats_cache[self.uid]
        self.app.state.stats_cache[self.uid] = (time.monotonic() - 11, stored[1])
        await self.alice.get(path)
        self.assertEqual(len([call for call in self.controller.calls if call[1].endswith('/stats')]), count + 1)
        admin_id = (await self.admin.get('/_platform/api/me')).json()['id']
        self.assertEqual((await self.alice.get(f'/_platform/api/instances/{admin_id}/stats')).status_code, 403)
        anonymous = self.client(self.settings.platform_origin)
        self.assertEqual((await anonymous.get(path)).status_code, 401)
        self.assertIsNone((await self.alice.get(f'/_platform/api/instances/{self.uid}')).json()['applied_release'])
        self.controller.records[self.uid]['applied_release'] = ''
        self.assertEqual((await self.alice.get(f'/_platform/api/instances/{self.uid}')).json()['applied_release'], '')

    async def test_bridge_html_identity_gzip_csp_and_bounded_decoding(self):
        for encoding in ('identity', 'gzip'):
            self.html_encoding = encoding
            response = await self.alice.get('/', headers={'If-None-Match': '"old-html"', 'Range': 'bytes=0-100'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn('/_platform/bridge.js', response.text)
            self.assertIn('/_platform/bridge.css', response.text)
            self.assertIn('/_platform/bridge.css', response.headers['content-security-policy'])
            self.assertIn('/_platform/logout', response.headers['content-security-policy'])
            self.assertRegex(response.text, r'<script nonce="[^"]+" src="[^\"]+/_platform/bridge\.js" defer></script>')
            self.assertIn('<script nonce="original">window.appLoaded=true;</script>', response.text)
            self.assertTrue(response.text.startswith('<!doctype html>'))
            self.assertEqual(int(response.headers['content-length']), len(response.content))
            self.assertNotIn('content-encoding', response.headers)
            self.assertNotIn('etag', response.headers)
            self.assertNotIn('digest', response.headers)
            nonce = re.search(r'<script nonce="([^"]+)" src=', response.text)[1]
            self.assertIn("'nonce-" + nonce + "'", response.headers['content-security-policy'])
            self.assertIn("'nonce-original'", response.headers['content-security-policy'])
            self.assertIn("object-src 'none'", response.headers['content-security-policy'])
            self.assertIn('/_platform/api/session', response.headers['content-security-policy'])
            self.assertIn('script-src &#x27;unsafe-inline&#x27; http', response.text)
            self.assertNotIn('csrf', response.text)
            received = self.requests[-1][1]
            self.assertEqual(received['accept-encoding'], 'identity')
            self.assertNotIn('if-none-match', received)
            self.assertNotIn('range', received)
        preview = await self.alice.get('/preview.html')
        self.assertNotIn('/_platform/bridge.js', preview.text)
        self.assertEqual(preview.headers['content-encoding'], 'gzip')
        self.html_body = b'<!doctype html><html><head></head><body>' + b'x' * (2 * 1024 * 1024) + b'</body></html>'
        self.assertEqual((await self.alice.get('/')).status_code, 502)
        self.assertEqual((await self.alice.get('/_platform/api/session')).json(),
                         {'authenticated': True, 'account_id': self.uid})
        script = await self.alice.get('/_platform/bridge.js')
        self.assertEqual(script.status_code, 200)
        self.assertIn('X-CSRF-Token', script.text)
        style = await self.alice.get('/_platform/bridge.css')
        self.assertEqual(style.status_code, 200)
        self.assertIn('text/css', style.headers['content-type'])
        self.assertIn('#coding-fleet-handle', style.text)
        await self.write(self.alice, '/_platform/logout', {})
        self.assertEqual((await self.alice.get('/_platform/api/session')).status_code, 401)
        self.assertEqual((await self.alice.get('/_platform/bridge.js')).status_code, 200)


class RequestFramingTests(unittest.IsolatedAsyncioTestCase):
    async def test_declared_body_length_is_enforced(self):
        settings = Settings(controller_token='internal-secret', upload_bytes=64)
        controller = FakeController(3000)
        uid = 'a' * 32
        await controller.call('PUT', f'/v1/instances/{uid}', {'cpu': 2, 'memory_mb': 2048, 'disk_gb': 20})
        await controller.call('POST', f'/v1/instances/{uid}/start')
        proxy = Proxy(settings, controller)
        await proxy.client.aclose()
        received = []
        def upstream(request):
            if request.url.path == '/auth/session':
                return httpx.Response(200, json={'authenticated': True}, headers={'set-cookie': 'oc_ui_session=test-session; Path=/'})
            received.append((dict(request.headers), request.content))
            return httpx.Response(200, json={'ok': True})
        proxy.client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        try:
            cases = [
                ([(b'content-length', b'4')], [b'ab', b'cd'], 200),
                ([(b'content-length', b'0')], [b''], 200),
                ([], [b''], 200),
                ([(b'transfer-encoding', b'chunked')], [b'ab', b'cd'], 200),
                ([(b'content-length', b'3')], [b'ab', b'cd'], 400),
                ([(b'content-length', b'5')], [b'ab', b'cd'], 400),
                ([(b'content-length', b'0')], [b'x'], 400),
                ([(b'content-length', b'65')], [b''], 413),
                ([(b'content-length', b'4'), (b'transfer-encoding', b'chunked')], [b'abcd'], 400),
                ([(b'content-length', b'4'), (b'content-length', b'5')], [b'abcd'], 400),
                ([(b'content-length', b'-1')], [b''], 400),
            ]
            for headers, chunks, expected in cases:
                with self.subTest(headers=headers, chunks=chunks):
                    messages = [{'type': 'http.request', 'body': chunk, 'more_body': index < len(chunks) - 1}
                                for index, chunk in enumerate(chunks)]
                    async def receive():
                        return messages.pop(0)
                    request = Request({'type': 'http', 'http_version': '1.1', 'method': 'POST', 'scheme': 'http',
                        'path': '/echo', 'raw_path': b'/echo', 'query_string': b'',
                        'headers': [(b'host', b'localhost:8080'), *headers], 'client': ('127.0.0.1', 1000),
                        'state': {'account': {'id': uid}, 'public_host': 'localhost:8080',
                                  'public_origin': 'http://localhost:8080'}}, receive)
                    previous = len(received)
                    if expected == 200:
                        response = await proxy.http(request)
                        self.assertEqual(response.status_code, 200)
                        await response.upstream.aclose()
                        outgoing, data = received[-1]
                        self.assertEqual(data, b''.join(chunks))
                        if headers and headers[0][0] == b'content-length':
                            self.assertEqual(outgoing['content-length'], headers[0][1].decode())
                            self.assertNotIn('transfer-encoding', outgoing)
                    else:
                        with self.assertRaises(HTTPException) as raised:
                            await proxy.http(request)
                        self.assertEqual(raised.exception.status_code, expected)
                        self.assertEqual(len(received), previous)
        finally:
            await proxy.client.aclose()


class StoreMigrationTests(unittest.TestCase):
    def test_existing_sessions_migrate_without_data_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            path = directory + '/legacy.sqlite'
            database = sqlite3.connect(path)
            database.executescript("""
                CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                  password_hash TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0,
                  disabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
                CREATE TABLE sessions (hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                  csrf TEXT NOT NULL, host TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE handoffs (hash TEXT);
                CREATE TABLE tickets (hash TEXT);
            """)
            uid, token = 'c' * 32, 'legacy-session-token'
            database.execute('INSERT INTO users VALUES (?,?,?,?,?,?)',
                (uid, 'legacy', '$argon2id$legacy', 0, 0, time.time()))
            database.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',
                (digest(token), uid, 'legacy-csrf', 'localhost:8080', time.time() + 60))
            database.commit()
            database.close()
            store = Store(Settings(database=path, controller_token='test'))
            try:
                account = store.session(token, 'localhost:8080')
                self.assertEqual(account['id'], uid)
                self.assertEqual(account['family'], digest(token))
                self.assertIsNone(account['parent_hash'])
                columns = {row[1] for row in store.db.execute('PRAGMA table_info(sessions)')}
                self.assertTrue({'family', 'parent_hash'}.issubset(columns))
                self.assertEqual(store.db.execute('SELECT count(*) FROM users').fetchone()[0], 1)
                tables = {row[0] for row in store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('handoffs', tables)
                self.assertNotIn('tickets', tables)
            finally:
                store.db.close()


class ControllerClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_internal_bearer_and_error_redaction(self):
        settings = Settings(controller_token='internal-secret')
        controller = Controller(settings)
        await controller.client.aclose()
        calls = []
        def respond(request):
            calls.append(request)
            if request.url.path.endswith('/start'):
                return httpx.Response(503, json={'detail': 'password=private-secret'})
            return httpx.Response(200, json={'ready': True})
        controller.client = httpx.AsyncClient(base_url=settings.controller_url,
            headers={'Authorization': 'Bearer internal-secret'}, transport=httpx.MockTransport(respond))
        try:
            self.assertEqual(await controller.call('GET', '/v1/system'), {'ready': True})
            with self.assertRaises(HTTPException) as raised:
                await controller.call('POST', '/v1/instances/' + 'a' * 32 + '/start')
            self.assertEqual(raised.exception.status_code, 503)
            self.assertNotIn('private-secret', raised.exception.detail)
            self.assertEqual(calls[0].headers['authorization'], 'Bearer internal-secret')
        finally:
            await controller.client.aclose()
