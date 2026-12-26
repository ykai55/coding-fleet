"""Shared Codex path against a fake OAuth/Responses upstream, including native OpenCode."""
import asyncio
import json
import os

import httpx
from playwright.async_api import expect


async def run(mode, browser, suite):
    origin, results = suite.ORIGIN, suite.RESULTS
    if mode == 'recovery':
        state = json.loads((results / 'state.json').read_text())
        user = await browser.new_context(storage_state=str(results / 'user-storage.json'))
        await suite.wait_backend(user)
        assert (await suite.api(user, '/api/session/' + state['session']))['id'] == state['session']
        generated = await suite.api(user, '/api/experimental/generate', 'POST', {
            'model': {'providerID': 'fleet-codex', 'id': 'codex-test'}, 'prompt': 'After gateway restart'})
        assert generated['text'] == 'shared-codex-ok'
        suite.record('codex_gateway_recreation_preserves_login_session_and_model_access')
        await user.close()
        return

    admin = await browser.new_context()
    page = await admin.new_page()
    await suite.central_login(page, os.environ['ADMIN_USERNAME'])
    csrf = (await suite.api(admin, '/fleet/api/me'))['csrf']
    await suite.api(admin, '/fleet/api/releases', 'POST', {'id': 'legacy-and-codex', 'rules': {}, 'skills': {},
        'config': {'model': 'other-test/legacy', 'provider': {'other-test': {'npm': '@ai-sdk/openai-compatible',
            'options': {'baseURL': 'http://127.0.0.1:9/v1'}, 'models': {'legacy': {'name': 'Legacy Model'}}}}}}, status=201, csrf=csrf)
    await suite.api(admin, '/fleet/api/releases/legacy-and-codex/activate', 'POST', {}, csrf=csrf)
    await suite.api(admin, '/fleet/api/credentials/other-test', 'PUT', {'key': 'dummy-other-provider'}, csrf=csrf)
    await page.goto(origin + '/fleet/credentials')
    await expect(page.get_by_role('heading', name='共享 Codex 账号')).to_be_visible()
    await page.get_by_role('button', name='连接 Codex', exact=True).click()
    await page.get_by_label('账号名称').fill('Shared fixture')
    await page.get_by_role('button', name='获取授权码').click()
    await expect(page.get_by_text('ONE-TIME', exact=True)).to_be_visible()
    await expect(page.get_by_role('link', name='打开 OpenAI 授权页')).to_have_attribute('href', 'https://auth.openai.com/codex/device')
    async with httpx.AsyncClient(trust_env=False, timeout=30) as fixture:
        headers = {'Authorization': 'Bearer ' + os.environ['CONTROLLER_TOKEN']}
        response = await fixture.post('http://codex-broker:8091/fixture/authorize', headers=headers)
        assert response.status_code == 200
        await expect(page.get_by_text('授权成功', exact=True)).to_be_visible(timeout=20000)
        await page.get_by_role('button', name='关闭', exact=True).click()
        await expect(page.get_by_text('当前共享账号', exact=True)).to_be_visible()
        await expect(page.get_by_text('cloud-one@example.invalid · 1 个模型')).to_be_visible()
        await page.screenshot(path=str(results / 'codex-connected.png'), full_page=True)
        accounts = await suite.api(admin, '/fleet/api/codex/accounts')
        assert 'secret-access-' not in json.dumps(accounts) and 'secret-refresh-' not in json.dumps(accounts)
        account_id = accounts['active_id']
        suite.record('codex_admin_device_authorization_and_metadata_only_ui')

        created = await suite.api(admin, '/fleet/api/users', 'POST', {
            'username': 'codex-user', 'password': suite.PASSWORD, 'admin': False}, status=201, csrf=csrf)
        uid = created['id']
        await suite.api(admin, f'/fleet/api/instances/{uid}', 'PUT', {
            'cpu': 1, 'memory_mb': 1536, 'disk_gb': 2, 'env': {'OPENCODE_DISABLE_MODELS_FETCH': 'true'}}, csrf=csrf)
        await suite.api(admin, f'/fleet/api/instances/{uid}/start', 'POST', {}, csrf=csrf)
        user = await browser.new_context()
        user_page = await user.new_page()
        await suite.central_login(user_page, 'codex-user')
        await suite.expect_application(user_page, user)
        await suite.api(user, '/fleet/api/codex/accounts', status=403)
        await suite.api(user, '/fleet/api/codex/logins', 'POST', {'label': 'forbidden'}, status=403,
                        csrf=(await suite.api(user, '/fleet/api/me'))['csrf'])
        model_list = []
        for _ in range(50):
            model_list = await suite.api(user, '/api/model?location[directory]=/home/openchamber')
            if any(model['providerID'] == 'fleet-codex' for model in model_list):
                break
            await asyncio.sleep(.1)
        assert any(model['providerID'] == 'fleet-codex' and model['id'] == 'codex-test' for model in model_list)
        assert any(model['providerID'] == 'other-test' and model['id'] == 'legacy' for model in model_list)
        config = await suite.api(user, '/api/config?location[directory]=/home/openchamber')
        assert 'secret-access-' not in json.dumps(config) and 'secret-refresh-' not in json.dumps(config)
        generated = await suite.api(user, '/api/experimental/generate', 'POST', {
            'model': {'providerID': 'fleet-codex', 'id': 'codex-test', 'variant': 'high'}, 'prompt': 'Verify shared Codex'})
        assert generated['text'] == 'shared-codex-ok', generated
        suite.record('codex_native_opencode_request_through_gateway_uses_shared_oauth')

        container = suite.DOCKER.containers.get('coding-user-' + uid)
        snapshot = container.exec_run(['node', '-e',
            "console.log(JSON.stringify(JSON.parse(require('fs').readFileSync('/etc/opencode/credentials.json')).providers['fleet-codex']))"])
        assert snapshot.exit_code == 0
        access = json.loads(snapshot.output)
        assert access.startswith('cfm_' + uid + '_')
        suite.container_probe(uid, '''
const fs=require('fs');const db=fs.readFileSync(process.env.HOME+'/.local/share/opencode/opencode.db');
console.log(JSON.stringify({noOAuth:!db.includes(Buffer.from('secret-access-cloud-one'))&&!db.includes(Buffer.from('secret-refresh-cloud-one'))}));
''')
        model_path = origin + '/fleet/models/codex/v1/responses'
        payload = {'model': 'codex-test', 'input': 'test', 'stream': True, 'store': True, 'max_output_tokens': 10}
        assert (await fixture.post(model_path, json=payload)).status_code == 401
        assert (await fixture.post(model_path, json=payload, headers={'Authorization': 'Bearer ' + access, 'Origin': origin})).status_code == 403
        assert (await fixture.post('http://codex-broker:8091/fixture/expire', headers=headers)).status_code == 200
        async def call(number):
            response = await fixture.post(model_path, json=payload, headers={
                'Authorization': 'Bearer ' + access, 'X-Opencode-Session': 'sticky-' + str(number)})
            assert response.status_code == 200, response.text
            assert 'shared-codex-ok' in response.text
        await asyncio.gather(*(call(i) for i in range(8)))
        observations = (await fixture.get('http://codex-broker:8091/fixture/observations', headers=headers)).json()
        assert observations['refreshes'] == 1, observations
        assert observations['oauth_only'] and observations['store_disabled'] and observations['output_limit_omitted'] and observations['reasoning_seen'], observations
        suite.record('codex_concurrent_proxy_requests_refresh_once_and_oauth_stays_central')

        await suite.api(admin, f'/fleet/api/codex/accounts/{account_id}', 'PATCH', {'disabled': True}, csrf=csrf)
        denied = await fixture.post(model_path, json=payload, headers={'Authorization': 'Bearer ' + access, 'X-Opencode-Session': 'sticky-0'})
        assert denied.status_code == 403
        await suite.api(admin, f'/fleet/api/codex/accounts/{account_id}', 'PATCH', {'disabled': False}, csrf=csrf)
        await suite.api(admin, f'/fleet/api/codex/accounts/{account_id}', 'PATCH', {'active': True}, csrf=csrf)
        await call(0)
        session = await suite.api(user, '/api/session', 'POST', {'title': 'Codex persistence', 'location': {'directory': '/home/openchamber'}})
        broker = suite.DOCKER.containers.get(suite.PREFIX + '-codex')
        broker.restart(timeout=10)
        for _ in range(60):
            try:
                response = await fixture.get('http://codex-broker:8091/health')
                if response.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(.5)
        await call(0)
        suite.record('codex_account_disable_and_broker_restart_preserve_authority_and_bindings')
        await user.storage_state(path=str(results / 'user-storage.json'))
        (results / 'state.json').write_text(json.dumps({'uid': uid, 'session': session['id']}))
        await user.close()
    await admin.close()
