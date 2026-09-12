"""Real Chromium + Compose + OpenChamber acceptance; no inference endpoints."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time
import traceback

import docker
import httpx
from playwright.async_api import async_playwright, expect
from websockets.asyncio.client import connect

RESULTS = Path('/results')
PREFIX = os.environ['FLEET_PREFIX']
ORIGIN = 'http://fleet.test:8080'
PASSWORD = 'disposable-user-password'
ENV_VALUE = 'dummy-env-value-never-echo'
DOCKER = docker.from_env(timeout=30)
FAILURES = []


def fail(name, error):
    FAILURES.append(name)
    item = {'test': name, 'status': 'FAIL', 'detail': str(error)}
    print(json.dumps(item), flush=True)
    with (RESULTS / 'assertions.jsonl').open('a') as f:
        f.write(json.dumps(item) + '\n')


def record(name, detail=None):
    item = {'test': name, 'status': 'PASS', 'detail': detail, 'time': time.time()}
    print(json.dumps(item), flush=True)
    with (RESULTS / 'assertions.jsonl').open('a') as f:
        f.write(json.dumps(item) + '\n')


def inventory():
    controller = DOCKER.containers.get(PREFIX + '-controller')
    assert controller.labels['com.docker.compose.project'] == PREFIX
    result = controller.exec_run(['python', '-c', 'import json; print(json.load(open("/srv/coding-fleet/controller/state.json"))["owner"])'])
    assert result.exit_code == 0
    owner = result.output.decode().strip()
    (RESULTS / 'owner.json').write_text(json.dumps({'owner': owner, 'controller_id': controller.id}))
    return owner


def cleanup():
    if not (RESULTS / 'owner.json').exists():
        try:
            inventory()
        except docker.errors.NotFound:
            print('No controller/resources were created')
            return
    owner = json.loads((RESULTS / 'owner.json').read_text())['owner']
    filters = {'label': ['io.coding-fleet.controller=' + owner, 'io.coding-fleet.project=coding-fleet']}
    resources = []
    for kind, collection in [('container', DOCKER.containers), ('network', DOCKER.networks), ('volume', DOCKER.volumes)]:
        objects = collection.list(all=True, filters=filters) if kind == 'container' else collection.list(filters=filters)
        for obj in objects:
            resources.append({'kind': kind, 'id': obj.id, 'name': obj.name, 'labels': obj.attrs.get('Labels') or obj.attrs.get('Config', {}).get('Labels')})
            (RESULTS / 'cleanup-resources.json').write_text(json.dumps(resources, indent=2))
            print('REMOVE', kind, obj.id, obj.name)
            if kind == 'container':
                (RESULTS / (obj.name + '.log')).write_bytes(obj.logs())
                (RESULTS / (obj.name + '-state.json')).write_text(json.dumps({'state': obj.attrs['State'], 'image': obj.attrs['Image'], 'limits': {key: obj.attrs['HostConfig'][key] for key in ('Memory', 'MemorySwap', 'CpuQuota', 'CpuPeriod')}}, indent=2))
                obj.remove(force=True)
            elif kind == 'network':
                obj.reload()
                for cid in obj.attrs.get('Containers', {}):
                    peer = DOCKER.containers.get(cid)
                    assert peer.name == PREFIX + '-gateway', 'Refuse to detach an unrelated container'
                    obj.disconnect(cid, force=True)
                obj.remove()
            else:
                obj.remove()
    assert not DOCKER.containers.list(all=True, filters=filters)
    assert not DOCKER.networks.list(filters=filters)
    assert not DOCKER.volumes.list(filters=filters)
    record('owned_dynamic_resources_removed', resources)


def verify_cleanup():
    filters = {'label': 'com.docker.compose.project=' + PREFIX}
    assert not DOCKER.containers.list(all=True, filters=filters)
    assert not DOCKER.networks.list(filters=filters)
    assert not DOCKER.volumes.list(filters=filters)
    record('compose_resources_removed', PREFIX)


async def api(context, origin, path, method='GET', body=None, status=200, csrf=None):
    headers = {'Origin': origin}
    if csrf:
        headers['X-CSRF-Token'] = csrf
    response = await context.request.fetch(origin + path, method=method, data=body, headers=headers, timeout=180000)
    if method == 'GET' and path.startswith('/api/') and response.status == 400:
        fail('application_GET_unexpected_400', path)
        for _ in range(3):
            await asyncio.sleep(1)
            response = await context.request.get(origin + path, headers=headers, timeout=30000)
            if response.status != 400:
                break
    text = await response.text()
    assert response.status == status, f'{method} {path}: expected {status}, got {response.status}: {text[:400]}'
    assert ENV_VALUE not in text, f'env secret echoed in {path}'
    return json.loads(text) if text else None


async def central_login(page, username):
    await page.goto(ORIGIN + '/_platform/login')
    await page.locator('#login input[name=username]').fill(username)
    await page.locator('#login input[name=password]').fill(os.environ['ADMIN_PASSWORD'] if username == os.environ['ADMIN_USERNAME'] else PASSWORD)
    async with page.expect_response(lambda r: r.url == ORIGIN + '/_platform/login' and r.request.method == 'POST') as result:
        await page.locator('#login button').click()
    assert (await result.value).status == 200
    await page.wait_for_url(lambda u: '/_platform/login' not in u, timeout=30000)


async def expect_application(page, context, navigate):
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    await navigate()
    await page.wait_for_url(lambda u: u == ORIGIN + '/' or u == ORIGIN, timeout=30000)
    await wait_backend(context)
    await page.reload()
    await expect(page.locator('#root')).not_to_be_empty(timeout=45000)
    assert not any(url.startswith(ORIGIN + '/_platform/login') for url in requests), requests
    assert not any('/_platform/consume' in url for url in requests), requests
    assert '?' not in page.url and '#' not in page.url, page.url
    cookies = await context.cookies(ORIGIN)
    sessions = [cookie for cookie in cookies if cookie['name'] == 'platform_session']
    assert len(sessions) == 1 and sessions[0]['domain'] == 'fleet.test', sessions
    assert not any(cookie['name'] == 'platform_handoff' for cookie in cookies), cookies
    return requests


async def form(page, selector, path):
    async with page.expect_response(lambda r: path in r.url and r.request.method in ('POST', 'PUT'), timeout=180000) as pending:
        await page.locator(selector + ' button').click()
    response = await pending.value
    assert response.ok, f'form {selector}: {response.status} {await response.text()}'
    await expect(page.locator(selector + ' button')).to_be_enabled(timeout=30000)
    return await response.json()


async def wait_backend(context):
    deadline = time.monotonic() + 180
    last = None
    while time.monotonic() < deadline:
        try:
            response = await context.request.get(ORIGIN + '/api/opencode/health', timeout=10000)
            last = response.status
            if response.ok and (await response.json()).get('healthy'):
                return
        except Exception as exc:
            last = str(exc)
        await asyncio.sleep(2)
    raise AssertionError(f'backend readiness timeout: {last}')


async def instance_cookie_header(context):
    cookies = [cookie for cookie in await context.cookies(ORIGIN)
               if cookie['name'] == 'platform_session' and cookie['domain'] == 'fleet.test']
    assert len(cookies) == 1, [(cookie['name'], cookie['domain'], cookie['path']) for cookie in cookies]
    return 'platform_session=' + cookies[0]['value']


async def terminal(context, command, marker):
    created = await api(context, ORIGIN, '/api/terminal/create', 'POST', {'cwd': '/home/openchamber', 'cols': 120, 'rows': 24, 'shell': 'bash'})
    sid = created['sessionId']
    cookies = await instance_cookie_header(context)
    async with connect(ORIGIN.replace('http:', 'ws:') + '/api/terminal/ws', origin=ORIGIN, additional_headers={'Cookie': cookies}, open_timeout=15, proxy=None) as ws:
        async def send(payload):
            await ws.send(b'\x01' + json.dumps({'v': 3, 's': sid, **payload}).encode())
        await send({'t': 'attach'})
        await send({'t': 'write', 'd': command + '\n'})
        output = ''
        async with asyncio.timeout(30):
            while marker not in output:
                frame = await ws.recv()
                assert isinstance(frame, bytes) and frame[0] == 1
                message = json.loads(frame[1:])
                assert message.get('t') != 'error', message
                output += message.get('d', '')
        # Markers are split in shell input so terminal echo cannot satisfy them.
        (RESULTS / 'terminal-output.log').open('a').write(output + '\n')
    await api(context, ORIGIN, '/api/terminal/' + sid, 'DELETE')
    return output


async def main(mode):
    inventory()
    ip = os.environ['GATEWAY_IP']
    # Python HTTP/WS clients use the same fake hostname mapping as Chromium.
    import socket
    original_resolver = socket.getaddrinfo
    socket.getaddrinfo = lambda host, port, *a, **kw: original_resolver(ip if host == 'fleet.test' else host, port, *a, **kw)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-dev-shm-usage',
            '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--no-proxy-server',
            '--host-resolver-rules=MAP fleet.test ' + ip])
        # Playwright APIRequestContext uses Node DNS.
        with open('/etc/hosts', 'a') as f:
            f.write(f'\n{ip} fleet.test\n')
        admin = await browser.new_context()
        page = await admin.new_page()
        page.on('dialog', lambda d: asyncio.create_task(d.accept()))
        if mode == 'recovery':
            state = json.loads((RESULTS / 'state.json').read_text())
            user = await browser.new_context(storage_state=str(RESULTS / 'user-storage.json'))
            await wait_backend(user)
            app = await user.new_page()
            await app.goto(ORIGIN)
            await expect(app.locator('#root')).not_to_be_empty(timeout=30000)
            assert '/_platform/login' not in app.url
            if state['session']:
                assert (await api(user, ORIGIN, '/api/session/' + state['session']))['id'] == state['session']
            assert (await api(user, ORIGIN, '/api/global/config'))['model'] == state['model']
            gateway = DOCKER.containers.get(PREFIX + '-gateway')
            assert gateway.id != state['gateway_id']
            instance = DOCKER.containers.get('coding-user-' + state['uid'])
            assert set(gateway.attrs['NetworkSettings']['Networks']) & set(instance.attrs['NetworkSettings']['Networks'])
            record('gateway_recreation_network_recovery_and_session_cookie_persistence')
            await app.screenshot(path=str(RESULTS / 'recovered.png'))
            await browser.close()
            return

        assert (await api(admin, ORIGIN, '/_platform/health'))['status'] == 'ok'
        await api(admin, ORIGIN, '/health', status=401)
        record('public_platform_health_and_unauthenticated_application_health_boundary')
        await central_login(page, os.environ['ADMIN_USERNAME'])
        await expect(page.locator('#create-user')).to_be_visible()
        assert page.url.startswith(ORIGIN + '/_platform/')
        record('real_browser_central_admin_form_login_and_management')
        me = await api(admin, ORIGIN, '/_platform/api/me')
        csrf = me['csrf']
        system = await api(admin, ORIGIN, '/_platform/api/system')
        assert system['ready'] and system['quota_mode'] == 'development' and not system['quota_enforced']
        users = []
        for username in ('e2e-alice', 'e2e-bob'):
            await page.locator('#create-user input[name=username]').fill(username)
            await page.locator('#create-user input[name=password]').fill(PASSWORD)
            users.append(await form(page, '#create-user', '/_platform/api/users'))
        uid, other = users[0]['id'], users[1]['id']
        (RESULTS / 'users.json').write_text(json.dumps(users))
        user = await browser.new_context()
        user_page = await user.new_page()
        await central_login(user_page, 'e2e-alice')
        assert user_page.url.startswith(ORIGIN + '/_platform/?notice=missing')
        await expect(user_page.locator('#own-status')).to_be_visible()
        record('central_dashboard_for_missing_instance')
        # Wait for async selection loading to replace a sentinel before editing.
        await page.locator('#configure input[name=memory_mb]').fill('555')
        await page.locator('#selected-user').select_option(uid)
        await expect(page.locator('#configure input[name=memory_mb]')).to_have_value('2048')
        await page.locator('#configure input[name=cpu]').fill('1')
        await page.locator('#configure input[name=memory_mb]').fill('1024')
        await page.locator('#configure input[name=disk_gb]').fill('2')
        await page.locator('#replace-env').check()
        await page.locator('#configure textarea[name=env]').fill(json.dumps({'E2E_SECRET': ENV_VALUE, 'OPENCODE_DISABLE_MODELS_FETCH': 'true'}))
        await form(page, '#configure', '/_platform/api/instances/' + uid)
        await expect(page.locator('#replace-env')).not_to_be_checked()
        assert await page.locator('#configure textarea[name=env]').input_value() == '{}'
        safe_record = await api(admin, ORIGIN, f'/_platform/api/instances/{uid}')
        assert safe_record['cpu'] == 1 and safe_record['memory_mb'] == 1024
        assert not {'env', 'backend_password', 'backend_url'} & safe_record.keys()
        assert 'E2E_SECRET' not in json.dumps(safe_record)
        record('browser_create_two_accounts_configure_quotas_secret_not_echoed')
        await user_page.goto(ORIGIN)
        assert user_page.url.startswith(ORIGIN + '/_platform/?notice=stopped')
        await expect(user_page.locator('#own-actions')).to_be_visible()
        record('central_dashboard_for_stopped_instance')

        async def release(version):
            body = {'id': version, 'config': {'model': 'e2e/public-' + version, 'provider': {'e2e': {'npm': '@ai-sdk/openai-compatible', 'name': 'Acceptance only', 'options': {'baseURL': 'http://127.0.0.1:9/v1', 'apiKey': 'dummy-provider-key'}, 'models': {name: {'name': name} for name in ('public-v1', 'public-v2', 'personal')}}}}, 'rules': {'acceptance': 'Acceptance ' + version}, 'skills': {'acceptance': {'SKILL.md': '---\nname: acceptance\ndescription: Acceptance skill\n---\nPublic ' + version}}}
            await page.locator('#publish textarea').fill(json.dumps(body))
            await form(page, '#publish', '/_platform/api/releases')
            await page.locator('#release-id').select_option(version)
            await form(page, '#activate', '/activate')
        await release('v1')
        await api(admin, ORIGIN, f'/_platform/api/instances/{uid}/start', 'POST', {}, csrf=csrf)
        app = user_page
        errors = []
        app.on('pageerror', lambda error: errors.append(str(error)))
        await expect_application(app, user, lambda: app.goto(ORIGIN))
        record('same_origin_session_routes_to_running_instance_without_handoff')

        auto_requests = []
        app.on('request', lambda request: auto_requests.append(request.url))
        await app.goto(ORIGIN + '/_platform/')
        await expect(app.locator('#own-actions')).to_be_visible()
        central_me = await api(user, ORIGIN, '/_platform/api/me')
        await api(user, ORIGIN, '/_platform/logout', 'POST', {}, csrf=central_me['csrf'])
        await central_login(app, 'e2e-alice')
        await app.wait_for_url(lambda u: u == ORIGIN + '/' or u == ORIGIN, timeout=30000)
        assert (await api(user, ORIGIN, '/_platform/api/session'))['authenticated'] is True
        assert not any('/_platform/consume' in url for url in auto_requests)
        assert '?' not in app.url and '#' not in app.url
        record('initial_central_login_auto_redirects_to_running_instance_and_management_remains_accessible')

        await app.close()
        errors.clear()
        app = await user.new_page()
        app.on('pageerror', lambda error: errors.append(str(error)))
        await app.goto(ORIGIN)
        await expect(app.locator('#root')).not_to_be_empty(timeout=45000)
        await expect(app.locator('body')).not_to_contain_text('登录开发平台')
        await expect(app.locator('script[src$="/_platform/bridge.js"]')).to_have_count(1)
        await app.screenshot(path=str(RESULTS / 'openchamber.png'))
        (RESULTS / 'rendered-body.txt').write_text(await app.locator('body').inner_text())
        assert len(await app.locator('#root').inner_text()) > 30
        assert not any(c['name'] == 'oc_ui_session' for c in await user.cookies())
        assert (await api(user, ORIGIN, '/auth/session')).get('authenticated') is True
        application_health = await user.request.get(ORIGIN + '/health', headers={'Origin': ORIGIN})
        assert application_health.ok, f'application health returned {application_health.status}'
        assert ENV_VALUE not in await application_health.text()
        assert not errors, errors
        record('real_openchamber_render_single_login_bridge_injected_application_health_no_backend_cookie', {'page_errors': errors})
        await app.close()

        bob = await browser.new_context()
        bobpage = await bob.new_page()
        await central_login(bobpage, 'e2e-bob')
        assert bobpage.url.startswith(ORIGIN + '/_platform/?notice=missing')
        bobme = await api(bob, ORIGIN, '/_platform/api/me')
        await api(bob, ORIGIN, f'/_platform/api/instances/{uid}', status=403)
        await api(bob, ORIGIN, f'/_platform/api/instances/{uid}/stop', 'POST', {}, status=403, csrf=bobme['csrf'])
        await api(bob, ORIGIN, '/_platform/api/users', status=403)
        record('two_account_management_authorization_rejected')

        config = await api(user, ORIGIN, '/api/global/config')
        assert config['model'] == 'e2e/public-v1'
        session_id = None
        try:
            session = await api(user, ORIGIN, '/api/session?directory=/home/openchamber', 'POST', {'title': 'Acceptance persistent session'})
            session_id = session['id']
            record('real_session_api_create')
        except AssertionError as exc:
            fail('real_session_api_create', exc)
            try:
                session = await api(user, ORIGIN, '/api/session?directory=/home/openchamber', 'POST')
                session_id = session['id']
                record('real_session_api_empty_body_create')
            except AssertionError as empty_error:
                fail('real_session_api_empty_body_create', empty_error)
            # Compare framing at the actual backend, never print its credentials.
            probe = DOCKER.containers.get('coding-user-' + uid).exec_run(['node', '--input-type=module', '-e', '''
import http from 'node:http';
const auth = await fetch('http://127.0.0.1:3000/auth/session', {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({password:process.env.OPENCHAMBER_UI_PASSWORD})});
const cookie = auth.headers.get('set-cookie').split(';')[0];
for (const chunked of [false,true]) {
 const body=JSON.stringify({title:'Framing diagnostic only'});
 await new Promise((resolve,reject)=>{const req=http.request('http://127.0.0.1:3000/api/session?directory=/home/openchamber',{method:'POST',headers:{cookie,'content-type':'application/json',...(chunked?{'transfer-encoding':'chunked'}:{'content-length':Buffer.byteLength(body)})}},res=>{console.log(JSON.stringify({chunked,status:res.statusCode}));res.resume();res.on('end',resolve)});req.on('error',reject);req.end(body)});
}
'''])
            (RESULTS / 'body-framing-probe.log').write_bytes(probe.output)
            print('FRAMING_PROBE_EXIT', probe.exit_code, probe.output.decode())
        await terminal(user, "printf '%s%s\\n' FLEET_ SHELL_OK; test \"$E2E_SECRET\" = dummy-env-value-never-echo && printf '%s%s\\n' ENV_ PRESENT; printf persisted > /home/openchamber/e2e-marker", 'ENV_PRESENT')
        record('real_terminal_binary_websocket_shell_and_environment')
        await terminal(user, "mkdir -p /home/openchamber/e2e-project/.opencode/skills/custom-dir; printf '%s\\n' '---' 'name: acceptance' 'description: Project override' '---' 'PROJECT_SKILL_WINS' > /home/openchamber/e2e-project/.opencode/skills/custom-dir/SKILL.md; printf '%s%s\\n' SKILL_ WRITTEN", 'SKILL_WRITTEN')
        try:
            skills = await api(user, ORIGIN, '/api/skill?directory=/home/openchamber/e2e-project')
            match = [skill for skill in skills if skill['name'] == 'acceptance']
            assert len(match) == 1 and 'e2e-project' in match[0]['location'], match
            record('real_skill_api_project_priority_over_public')
        except AssertionError as exc:
            fail('real_skill_api_project_priority_over_public', exc)

        alice_me = await api(user, ORIGIN, '/_platform/api/me')
        await api(user, ORIGIN, f'/_platform/api/instances/{uid}/stop', 'POST', {}, csrf=alice_me['csrf'])
        alice_stopped = await user.new_page()
        await alice_stopped.goto(ORIGIN)
        assert alice_stopped.url.startswith(ORIGIN + '/_platform/?notice=stopped')
        await alice_stopped.close()
        await api(admin, ORIGIN, f'/_platform/api/instances/{other}', 'PUT',
                  {'cpu': 1, 'memory_mb': 1024, 'disk_gb': 1,
                   'env': {'OPENCODE_DISABLE_MODELS_FETCH': 'true'}}, csrf=csrf)
        await api(bob, ORIGIN, f'/_platform/api/instances/{other}/start', 'POST', {}, csrf=bobme['csrf'])
        await wait_backend(bob)
        await bobpage.goto(ORIGIN)
        await expect(bobpage.locator('#root')).not_to_be_empty(timeout=45000)
        assert (await api(bob, ORIGIN, '/api/global/config'))['model'] == 'e2e/public-v1'
        if session_id:
            bob_sessions = await api(bob, ORIGIN, '/api/session?directory=/home/openchamber')
            assert session_id not in {item['id'] for item in bob_sessions}, bob_sessions
        await terminal(bob, "test ! -e /home/openchamber/e2e-marker && printf '%s%s\\n' BOB_ ISOLATED", 'BOB_ISOLATED')
        await bobpage.screenshot(path=str(RESULTS / 'bob-openchamber.png'))
        await api(bob, ORIGIN, f'/_platform/api/instances/{other}/stop', 'POST', {}, csrf=bobme['csrf'])
        await api(user, ORIGIN, f'/_platform/api/instances/{uid}/start', 'POST', {}, csrf=alice_me['csrf'])
        await wait_backend(user)
        if session_id:
            assert (await api(user, ORIGIN, '/api/session/' + session_id))['id'] == session_id
        record('same_origin_independent_contexts_route_to_isolated_account_backends')
        await bob.close()

        cookie = await instance_cookie_header(user)
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
                async with client.stream('GET', ORIGIN + '/api/event?directory=/home/openchamber', headers={'Cookie': cookie, 'Origin': ORIGIN}) as stream:
                    assert stream.status_code == 200 and 'text/event-stream' in stream.headers['content-type'], f'SSE status={stream.status_code}'
                    async with asyncio.timeout(20):
                        async for line in stream.aiter_lines():
                            if line.startswith('data:'):
                                event = json.loads(line[5:])
                                assert event
                                record('real_sse_first_event', event.get('type'))
                                break
                        else:
                            raise AssertionError('SSE ended without data')
        except (AssertionError, TimeoutError, httpx.HTTPError) as exc:
            fail('real_sse_first_event', exc)
        personal = False
        try:
            await api(user, ORIGIN, '/api/global/config', 'PATCH', {'model': 'e2e/personal'})
            await wait_backend(user)
            assert (await api(user, ORIGIN, '/api/global/config'))['model'] == 'e2e/personal'
            personal = True
            record('personal_model_edit_through_real_application_config_api')
        except AssertionError as exc:
            fail('personal_model_edit_through_real_application_config_api', exc)
        await release('v2')
        await asyncio.sleep(6)
        state = await api(admin, ORIGIN, f'/_platform/api/instances/{uid}')
        assert state['applied_release'] == 'v1'
        try:
            assert (await api(user, ORIGIN, '/api/global/config'))['model'] == ('e2e/personal' if personal else 'e2e/public-v1')
        except AssertionError as exc:
            fail('running_config_after_activation', exc)
        record('release_v2_activation_does_not_apply_to_running_instance')

        for action in ('restart', 'rebuild'):
            if action == 'rebuild':
                await page.locator('#configure input[name=disk_gb]').fill('3')
                assert not await page.locator('#replace-env').is_checked()
                await form(page, '#configure', f'/_platform/api/instances/{uid}')
            before_id = DOCKER.containers.get('coding-user-' + uid).id
            await api(admin, ORIGIN, f'/_platform/api/instances/{uid}/{action}', 'POST', {}, csrf=csrf)
            await wait_backend(user)
            await asyncio.sleep(6)
            state = await api(admin, ORIGIN, f'/_platform/api/instances/{uid}')
            assert state['applied_release'] == 'v2', state
            try:
                assert (await api(user, ORIGIN, '/api/global/config'))['model'] == ('e2e/personal' if personal else 'e2e/public-v2')
            except AssertionError as exc:
                fail(action + '_application_config', exc)
            if session_id:
                assert (await api(user, ORIGIN, '/api/session/' + session_id))['id'] == session_id
                record(action + '_session_persistence', session_id)
            instance = DOCKER.containers.get('coding-user-' + uid)
            assert (instance.id == before_id) == (action == 'restart')
            assert instance.attrs['HostConfig']['Memory'] == 1024 * 1024**2
            assert instance.attrs['HostConfig']['CpuQuota'] / instance.attrs['HostConfig']['CpuPeriod'] == 1
            await terminal(user, "test \"$(cat /home/openchamber/e2e-marker)\" = persisted && test \"$E2E_SECRET\" = dummy-env-value-never-echo && printf '%s%s\\n' PERSIST_ OK", 'PERSIST_OK')
            stats = await api(admin, ORIGIN, f'/_platform/api/instances/{uid}/stats')
            assert stats['disk_enforced'] is False
            record(action + '_preserves_home_env_and_applies_v2', {'session_persistence': bool(session_id), 'personal_model_persistence': personal, 'previous_container_id': before_id, 'container_id': instance.id})

        app = await user.new_page()
        await app.goto(ORIGIN)
        await expect(app.locator('#root')).not_to_be_empty(timeout=30000)
        await app.wait_for_function('window.__codingFleetBridge === true')
        await app.bring_to_front()
        userme = await api(user, ORIGIN, '/_platform/api/me')
        await api(user, ORIGIN, '/_platform/logout', 'POST', {}, csrf=userme['csrf'])
        revoked_status = await app.evaluate("fetch('/_platform/api/session', {credentials:'same-origin', cache:'no-store'}).then(r => r.status)")
        assert revoked_status == 401, revoked_status
        try:
            await app.wait_for_url(lambda url: url.startswith(ORIGIN + '/_platform/login'), timeout=20000)
            await expect(app.locator('#login')).to_be_visible()
            assert not await app.locator('input[name=password]').input_value()
            record('same_origin_family_logout_revokes_application_and_bridge_returns_to_login')
        except Exception as exc:
            fail('same_origin_family_logout_revokes_application_and_bridge_returns_to_login',
                 f'application session returned {revoked_status}, but browser remained at {app.url}: {exc}')
            await app.goto(ORIGIN + '/_platform/login')
        await central_login(app, 'e2e-alice')
        await user.storage_state(path=str(RESULTS / 'user-storage.json'))
        (RESULTS / 'state.json').write_text(json.dumps({'uid': uid, 'session': session_id, 'model': 'e2e/personal' if personal else 'e2e/public-v2', 'gateway_id': DOCKER.containers.get(PREFIX + '-gateway').id, 'failures': FAILURES}))
        record('initial_phase_complete')
        await browser.close()


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'verify-cleanup':
            verify_cleanup()
        elif sys.argv[1] == 'cleanup':
            cleanup()
        else:
            asyncio.run(main(sys.argv[1]))
    except Exception:
        with (RESULTS / 'failures.log').open('a') as f:
            traceback.print_exc(file=f)
        raise
