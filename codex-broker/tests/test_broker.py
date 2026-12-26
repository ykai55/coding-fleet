import asyncio
import base64
import json
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from broker.app import create_app
from broker.config import Settings
from broker.service import CodexBroker


def identity(account):
    payload = base64.urlsafe_b64encode(json.dumps({'email': account + '@example.invalid',
        'https://api.openai.com/auth': {'chatgpt_account_id': account}}).encode()).decode().rstrip('=')
    return 'header.' + payload + '.signature'


class EventStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"ok"}\n\n'
        await asyncio.sleep(0)
        yield b'event: response.completed\ndata: {"type":"response.completed","response":{"id":"resp_test"}}\n\n'


class Upstream:
    def __init__(self):
        self.now = 1000
        self.account = 'cloud-one'
        self.ready = True
        self.interval = '1'
        self.requests = []
        self.refreshes = 0
        self.catalog_status = 200
        self.response_status = 200
        self.refresh_status = 200
        self.exchange_entered = None
        self.exchange_release = None
        self.refresh_entered = None
        self.refresh_release = None

    def tokens(self):
        return {'access_token': 'secret-access-' + self.account + '-' + str(self.refreshes),
                'refresh_token': 'secret-refresh-' + self.account + '-' + str(self.refreshes),
                'id_token': identity(self.account), 'expires_in': 3600}

    async def handle(self, request):
        self.requests.append(request)
        path = request.url.path
        if path.endswith('/deviceauth/usercode'):
            assert json.loads(request.content)['client_id'] == 'app_EMoamEEZ73f0CkXaXp7hrann'
            return httpx.Response(200, json={'device_auth_id': 'private-device-id', 'user_code': 'ONE-TIME', 'interval': self.interval})
        if path.endswith('/deviceauth/token'):
            return httpx.Response(200, json={'authorization_code': 'secret-code', 'code_verifier': 'secret-verifier'}) if self.ready else httpx.Response(403)
        if path == '/oauth/token':
            form = parse_qs(request.content.decode())
            if form['grant_type'] == ['refresh_token']:
                self.refreshes += 1
                if self.refresh_entered:
                    self.refresh_entered.set()
                    await self.refresh_release.wait()
                if self.refresh_status != 200:
                    return httpx.Response(self.refresh_status, json={'error': 'invalid_grant', 'secret': 'must-not-leak'})
            elif self.exchange_entered:
                self.exchange_entered.set()
                await self.exchange_release.wait()
            return httpx.Response(200, json=self.tokens())
        if path.endswith('/models'):
            if self.catalog_status != 200:
                return httpx.Response(self.catalog_status, text='secret-upstream-body')
            assert request.url.params['client_version'] == '0.163.0'
            return httpx.Response(200, json={'models': [{'slug': 'codex-test', 'display_name': 'Codex Test',
                'visibility': 'list', 'supported_in_api': False, 'context_window': 200000,
                'input_modalities': ['text', 'image'], 'supported_reasoning_levels': [{'effort': 'high'}]}]})
        if path.endswith('/responses'):
            if self.response_status != 200:
                return httpx.Response(self.response_status, text='secret-upstream-body')
            body = json.loads(request.content)
            assert body['store'] is False and body['stream'] is True
            assert body['instructions'] == ''
            assert 'max_output_tokens' not in body
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=EventStream())
        raise AssertionError(path)


def make_broker(tmp_path, upstream):
    settings = Settings(token='internal-test-token', database=str(tmp_path / 'codex.sqlite'),
                        issuer='https://auth.example.invalid', upstream='https://models.example.invalid/codex')
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream.handle))
    return settings, CodexBroker(settings, client=client, clock=lambda: upstream.now)


async def connect(broker, label='Shared', account_id=None):
    login = await broker.start_login(label, account_id)
    result = await broker.poll_login(login['id'])
    assert result['status'] == 'connected', result
    return result['account_id']


async def generate(broker, user='a' * 32, session='ses-test'):
    account, response = await broker.open_response(user, session, {'model': 'codex-test',
        'input': [{'role': 'user', 'content': [{'type': 'input_text', 'text': 'hello'}]}],
        'stream': True, 'store': True, 'max_output_tokens': 128, 'reasoning': {'effort': 'high'},
        'include': ['reasoning.encrypted_content'], 'tools': [{'type': 'function', 'name': 'test', 'parameters': {}}]})
    result = b''.join([chunk async for chunk in broker.stream(account, response)])
    assert b'response.completed' in result
    assert response.is_closed
    return account


def test_authorization_polling_expiry_cancel_and_no_secrets(tmp_path):
    async def scenario():
        upstream = Upstream(); upstream.ready = False; upstream.interval = '120'
        _, broker = make_broker(tmp_path, upstream)
        try:
            login = await broker.start_login('Team')
            assert login['verification_url'].endswith('/codex/device')
            assert login['user_code'] == 'ONE-TIME'
            assert login['interval'] == 123
            assert 'private-device-id' not in json.dumps(login)
            assert (await broker.poll_login(login['id']))['status'] == 'pending'
            calls = len(upstream.requests)
            await broker.poll_login(login['id'])
            assert len(upstream.requests) == calls
            upstream.now += 901
            assert (await broker.poll_login(login['id']))['status'] == 'expired'
            other = await broker.start_login('Cancel')
            broker.cancel_login(other['id']); upstream.ready = True
            assert (await broker.poll_login(other['id']))['status'] == 'cancelled'
            account = await connect(broker)
            public = json.dumps(broker.accounts()) + json.dumps(broker.catalog())
            assert 'secret-' not in public
            assert broker.catalog()['models']['codex-test']['capabilities']['input'] == ['text', 'image']
            assert broker.accounts()['active_id'] == account
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_concurrent_requests_refresh_once_and_keep_protocol(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            await connect(broker)
            upstream.now += 3600
            await asyncio.gather(*(generate(broker, session='session-' + str(i)) for i in range(16)))
            assert upstream.refreshes == 1
            requests = [request for request in upstream.requests if request.url.path.endswith('/responses')]
            assert len(requests) == 16
            assert all(request.headers['authorization'] == 'Bearer secret-access-cloud-one-1' for request in requests)
            assert all(request.headers['chatgpt-account-id'] == 'cloud-one' for request in requests)
            assert json.loads(requests[0].content)['reasoning'] == {'effort': 'high'}
            assert json.loads(requests[0].content)['tools'][0]['name'] == 'test'
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_switch_is_sticky_per_user_and_removed_account_does_not_rebind(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            first = await connect(broker)
            assert await generate(broker) == first
            upstream.account = 'cloud-two'
            second = await connect(broker, 'Second')
            await broker.change_account(second, active=True)
            assert await generate(broker) == first
            assert await generate(broker, user='b' * 32) == second
            assert await generate(broker, session='new-session') == second
            await broker.change_account(first, remove=True)
            with pytest.raises(HTTPException) as failure:
                await generate(broker)
            assert failure.value.detail == 'session_account_removed'
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_refresh_and_delete_cannot_resurrect_account(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            account = await connect(broker)
            upstream.now += 3600
            upstream.refresh_entered, upstream.refresh_release = asyncio.Event(), asyncio.Event()
            refreshing = asyncio.create_task(broker.credentials(account))
            await upstream.refresh_entered.wait()
            removing = asyncio.create_task(broker.change_account(account, remove=True))
            await asyncio.sleep(0)
            assert not removing.done()
            upstream.refresh_release.set()
            await refreshing; await removing
            assert broker.accounts()['accounts'] == []
            assert broker.catalog()['enabled'] is False
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_cancel_during_exchange_does_not_publish_tokens(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            upstream.exchange_entered, upstream.exchange_release = asyncio.Event(), asyncio.Event()
            login = await broker.start_login('Cancelled')
            polling = asyncio.create_task(broker.poll_login(login['id']))
            await upstream.exchange_entered.wait()
            broker.cancel_login(login['id'])
            upstream.exchange_release.set()
            assert (await polling)['status'] == 'cancelled'
            assert broker.accounts()['accounts'] == []
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_invalid_grant_and_catalog_failure_are_visible_without_clearing_catalog(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            account = await connect(broker)
            upstream.catalog_status = 503
            with pytest.raises(HTTPException):
                await broker.refresh_catalog(account)
            assert broker.catalog()['stale'] and broker.catalog()['models']
            upstream.now += 3600; upstream.refresh_status = 400
            with pytest.raises(HTTPException) as error:
                await generate(broker)
            assert error.value.detail == 'reauthorization_required'
            assert broker.accounts()['accounts'][0]['status'] == 'reauth'
            assert 'secret-' not in json.dumps(broker.accounts())
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_pending_authorization_and_bound_account_survive_restart(tmp_path):
    async def scenario():
        upstream = Upstream()
        settings, broker = make_broker(tmp_path, upstream)
        account = await connect(broker)
        await generate(broker)
        upstream.ready = False
        pending = await broker.start_login('Resume')
        await broker.close()
        broker = CodexBroker(settings, client=httpx.AsyncClient(transport=httpx.MockTransport(upstream.handle)), clock=lambda: upstream.now)
        try:
            assert broker.accounts()['logins'][0]['id'] == pending['id']
            assert await generate(broker) == account
            upstream.ready = True; upstream.account = 'cloud-two'
            assert (await broker.poll_login(pending['id']))['status'] == 'connected'
            assert len(broker.accounts()['accounts']) == 2
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_http_boundary_auth_limits_and_device_flow(tmp_path):
    upstream = Upstream()
    settings, broker = make_broker(tmp_path, upstream)
    with TestClient(create_app(settings, broker)) as client:
        assert client.get('/health').status_code == 200
        assert client.get('/v1/accounts').status_code == 401
        client.headers['Authorization'] = 'Bearer internal-test-token'
        login = client.post('/v1/logins', json={'label': 'Shared'}).json()
        assert client.get('/v1/logins/' + login['id']).json()['status'] == 'connected'
        assert 'secret-' not in client.get('/v1/accounts').text
        assert client.post('/v1/logins', content=b'x' * 17000).status_code == 413
        assert client.post('/v1/responses', json={'stream': True}).status_code == 422
        response = client.post('/v1/responses', headers={'X-Fleet-User-Id': 'a' * 32, 'X-Fleet-Session': 'session'},
            json={'model': 'codex-test', 'input': 'Hello', 'stream': True})
        assert response.status_code == 200
        assert 'response.completed' in response.text
        upstream.response_status = 429
        response = client.post('/v1/responses', headers={'X-Fleet-User-Id': 'a' * 32},
            json={'model': 'codex-test', 'input': 'Hello', 'stream': True})
        assert response.status_code == 429 and 'secret-' not in response.text


def test_disconnected_waiter_does_not_lose_rotated_refresh_token(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            account = await connect(broker)
            upstream.now += 3600
            upstream.refresh_entered, upstream.refresh_release = asyncio.Event(), asyncio.Event()
            waiter = asyncio.create_task(broker.credentials(account))
            await upstream.refresh_entered.wait()
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            upstream.refresh_release.set()
            current = await broker.credentials(account)
            assert current['refresh'].endswith('-1')
            await generate(broker)
            assert upstream.refreshes == 1
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_disconnect_before_upstream_headers_cancels_model_call(tmp_path):
    async def scenario():
        upstream = Upstream()
        settings, broker = make_broker(tmp_path, upstream)
        await connect(broker)
        entered, cancelled = asyncio.Event(), asyncio.Event()
        async def slow(request):
            if request.url.path.endswith('/responses'):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            return await upstream.handle(request)
        await broker.client.aclose()
        broker.client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
        app = create_app(settings, broker)
        app.state.broker = broker
        body = json.dumps({'model': 'codex-test', 'input': 'hello', 'stream': True}).encode()
        sent = False
        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            await entered.wait()
            return {'type': 'http.disconnect'}
        output = []
        async def send(message):
            output.append(message)
        try:
            await asyncio.wait_for(app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                'method': 'POST', 'scheme': 'http', 'path': '/v1/responses', 'raw_path': b'/v1/responses', 'query_string': b'',
                'headers': [(b'authorization', b'Bearer internal-test-token'), (b'x-fleet-user-id', b'a' * 32),
                            (b'content-type', b'application/json')], 'server': ('broker', 8091), 'client': ('test', 1)}, receive, send), 3)
            assert cancelled.is_set()
            assert not broker.streams
        finally:
            await broker.close()
    asyncio.run(scenario())


def test_reauthorization_must_keep_account_identity_and_rejected_requests_are_not_replayed(tmp_path):
    async def scenario():
        upstream = Upstream()
        _, broker = make_broker(tmp_path, upstream)
        try:
            account = await connect(broker)
            upstream.account = 'different-workspace'
            login = await broker.start_login('Reauthorize', account)
            assert (await broker.poll_login(login['id']))['status'] == 'failed'
            assert broker.accounts()['accounts'][0]['email'] == 'cloud-one@example.invalid'
            upstream.account = 'cloud-one'
            assert await connect(broker, 'Updated label', account) == account
            assert broker.accounts()['accounts'][0]['label'] == 'Updated label'
            upstream.response_status = 503
            before = len([r for r in upstream.requests if r.url.path.endswith('/responses')])
            with pytest.raises(HTTPException) as error:
                await generate(broker)
            assert error.value.status_code == 502
            assert 'secret-' not in str(error.value.detail)
            assert len([r for r in upstream.requests if r.url.path.endswith('/responses')]) == before + 1
        finally:
            await broker.close()
    asyncio.run(scenario())
