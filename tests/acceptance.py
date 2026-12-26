"""Real React admin + Chromium + Compose + OpenChamber acceptance; no inference endpoints."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
import traceback
import zipfile

import docker
import httpx
from playwright.async_api import async_playwright, expect
from websockets.asyncio.client import connect

RESULTS = Path('/results')
PREFIX = os.environ['FLEET_PREFIX']
ORIGIN = 'http://fleet.test:8080'
PASSWORD = 'userpass'
RESET_PASSWORD = 'reset888'
TOO_SHORT_PASSWORD = 'short77'
ENV_VALUE = 'dummy-env-value-never-echo'
CREDENTIAL = 'dummy-platform-key-never-log'
ROTATED_CREDENTIAL = 'rotated-platform-key-never-log'
DOCKER = docker.from_env(timeout=30)
FAILURES = []
PRODUCT_IMAGES = ('coding-fleet-gateway:1.0', 'coding-fleet-controller:1.0', 'coding-fleet-runtime:1.0', os.environ.get('CODEX_TEST_IMAGE', 'coding-fleet-codex:1.0'))


def fail(name, error):
    FAILURES.append(name)
    item = {'test': name, 'status': 'FAIL', 'detail': str(error)}
    print(json.dumps(item), flush=True)
    with (RESULTS / 'assertions.jsonl').open('a') as stream:
        stream.write(json.dumps(item) + '\n')


def record(name, detail=None):
    item = {'test': name, 'status': 'PASS', 'detail': detail, 'time': time.time()}
    print(json.dumps(item), flush=True)
    with (RESULTS / 'assertions.jsonl').open('a') as stream:
        stream.write(json.dumps(item) + '\n')


def inventory():
    controller = DOCKER.containers.get(PREFIX + '-controller')
    assert controller.labels['com.docker.compose.project'] == PREFIX
    result = controller.exec_run(['python', '-c', 'import json; print(json.load(open("/srv/coding-fleet/controller/state.json"))["owner"])'])
    assert result.exit_code == 0
    owner = result.output.decode().strip()
    (RESULTS / 'owner.json').write_text(json.dumps({'owner': owner, 'controller_id': controller.id}))
    images = {}
    for tag in PRODUCT_IMAGES:
        image = DOCKER.images.get(tag).id
        images[tag] = image
    for service in ('gateway', 'controller'):
        running = DOCKER.containers.get(PREFIX + '-' + service)
        assert running.attrs['Image'] == images[f'coding-fleet-{service}:1.0']
    assert DOCKER.containers.get(PREFIX + '-codex').attrs['Image'] == images[PRODUCT_IMAGES[-1]]
    (RESULTS / 'images.json').write_text(json.dumps(images, indent=2))
    record('expected_product_images_in_use', images)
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
                if obj.status == 'running':
                    try:
                        native_log = obj.exec_run(['tail', '-n', '500', '/home/openchamber/.local/share/opencode/log/opencode.log'])
                        if native_log.exit_code == 0:
                            (RESULTS / (obj.name + '-opencode.log')).write_bytes(native_log.output)
                    except docker.errors.APIError:
                        print('Native log unavailable; continuing cleanup:', obj.name)
                (RESULTS / (obj.name + '-state.json')).write_text(json.dumps({
                    'state': obj.attrs['State'], 'image': obj.attrs['Image'],
                    'limits': {key: obj.attrs['HostConfig'][key] for key in ('Memory', 'MemorySwap', 'CpuQuota', 'CpuPeriod')},
                }, indent=2))
                obj.remove(force=True)
            elif kind == 'network':
                obj.reload()
                for container_id in obj.attrs.get('Containers', {}):
                    peer = DOCKER.containers.get(container_id)
                    assert peer.name == PREFIX + '-gateway', 'Refuse to detach an unrelated container'
                    obj.disconnect(container_id, force=True)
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
    record('compose_and_credential_volume_resources_removed', PREFIX)


async def api(context, path, method='GET', body=None, status=200, csrf=None):
    headers = {'Origin': ORIGIN}
    if csrf:
        headers['X-CSRF-Token'] = csrf
    response = await context.request.fetch(ORIGIN + path, method=method, data=body, headers=headers, timeout=180000)
    if method == 'GET' and path.startswith('/api/') and response.status == 400:
        fail('application_GET_unexpected_400', path)
        for _ in range(3):
            await asyncio.sleep(1)
            response = await context.request.get(ORIGIN + path, headers=headers, timeout=30000)
            if response.status != 400:
                break
    text = await response.text()
    assert response.status == status, f'{method} {path}: expected {status}, got {response.status}: {text[:400]}'
    for secret in (ENV_VALUE, CREDENTIAL, ROTATED_CREDENTIAL):
        assert secret not in text, f'secret echoed in {path}'
    result = json.loads(text) if text else None
    return result['data'] if path.startswith('/api/') and isinstance(result, dict) and 'data' in result else result


async def model_config(context):
    documents = await api(context, '/api/config?location[directory]=/home/openchamber')
    model = next(entry['info']['model'] for entry in documents
                 if entry['type'] == 'document' and entry.get('path') == '/home/openchamber/.config/opencode/opencode.json')
    return model if isinstance(model, str) else f"{model['providerID']}/{model['model']}"


async def central_login(page, username, password=None):
    await page.goto(ORIGIN + '/fleet/login')
    await expect(page.get_by_role('heading', name='登录开发平台')).to_be_visible()
    await page.get_by_label('账号').fill(username)
    await page.get_by_label('密码').fill(password or (os.environ['ADMIN_PASSWORD'] if username == os.environ['ADMIN_USERNAME'] else PASSWORD))
    button = page.get_by_role('button', name='登录', exact=True)
    await expect(button).to_be_enabled()
    async with page.expect_response(lambda response: response.url == ORIGIN + '/fleet/login' and response.request.method == 'POST') as pending:
        await button.click()
    assert (await pending.value).status == 200
    await page.wait_for_url(lambda url: '/fleet/login' not in url, timeout=30000)


async def navigate(page, label, heading):
    await page.get_by_role('link', name=label, exact=True).click()
    await expect(page.get_by_role('heading', name=heading, exact=True)).to_be_visible()


async def save_draft(page):
    button = page.get_by_role('button', name='保存草稿', exact=True)
    await expect(button).to_be_enabled()
    async with page.expect_response(lambda response: response.url == ORIGIN + '/fleet/api/draft' and response.request.method == 'PUT') as pending:
        await button.click()
    response = await pending.value
    assert response.status == 200, f'draft save returned {response.status}: {await response.text()}'
    await expect(button).to_be_disabled()
    return await response.json()


def skill_zip():
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        files = {
            'fixture/SKILL.md': b'---\nname: acceptance\ndescription: Acceptance binary skill\n---\nRun scripts/check.sh.\n',
            'fixture/scripts/check.sh': b'#!/bin/sh\nprintf "GLOBAL_SKILL_OK\\n"\n',
            'fixture/data.bin': bytes([0, 255, 1, 254, 65]),
        }
        for path, content in files.items():
            info = zipfile.ZipInfo(path)
            info.create_system = 3
            info.external_attr = ((0o100755 if path.endswith('.sh') else 0o100644) << 16)
            archive.writestr(info, content)
    return output.getvalue()


def container_probe(uid, script, environment=None):
    result = DOCKER.containers.get('coding-user-' + uid).exec_run(['node', '-e', script], environment=environment)
    assert result.exit_code == 0, f'container boolean probe failed with exit {result.exit_code}'
    value = json.loads(result.output)
    assert value and all(value.values()), value
    return value


async def wait_backend(context):
    deadline = time.monotonic() + 180
    last = None
    while time.monotonic() < deadline:
        try:
            response = await context.request.get(ORIGIN + '/api/opencode/health', timeout=10000)
            last = f'{response.status}: {(await response.text())[:300]}'
            if response.ok and (await response.json()).get('healthy'):
                return
        except Exception as error:
            last = str(error)
        await asyncio.sleep(2)
    raise AssertionError(f'backend readiness timeout: {last}')


async def instance_cookie_header(context):
    cookies = [cookie for cookie in await context.cookies(ORIGIN)
               if cookie['name'] == 'platform_session' and cookie['domain'] == 'fleet.test']
    assert len(cookies) == 1, [(cookie['name'], cookie['domain'], cookie['path']) for cookie in cookies]
    return 'platform_session=' + cookies[0]['value']


async def terminal(context, command, marker):
    created = await api(context, '/api/terminal/create', 'POST', {'cwd': '/home/openchamber', 'cols': 120, 'rows': 24, 'shell': 'bash'})
    session_id = created['sessionId']
    cookies = await instance_cookie_header(context)
    async with connect(ORIGIN.replace('http:', 'ws:') + '/api/terminal/ws', origin=ORIGIN,
                       additional_headers={'Cookie': cookies}, open_timeout=15, proxy=None) as websocket:
        async def send(payload):
            await websocket.send(b'\x01' + json.dumps({'v': 3, 's': session_id, **payload}).encode())
        await send({'t': 'attach'})
        await send({'t': 'write', 'd': command + '\n'})
        output = ''
        async with asyncio.timeout(30):
            while marker not in output:
                frame = await websocket.recv()
                assert isinstance(frame, bytes) and frame[0] == 1
                message = json.loads(frame[1:])
                assert message.get('t') != 'error', message
                output += message.get('d', '')
        (RESULTS / 'terminal-output.log').open('a').write(output + '\n')
    await api(context, '/api/terminal/' + session_id, 'DELETE')
    return output


async def expect_application(page, context):
    await page.goto(ORIGIN)
    await page.wait_for_url(lambda url: url == ORIGIN + '/' or url == ORIGIN, timeout=30000)
    await wait_backend(context)
    await page.reload()
    await expect(page.locator('#root')).not_to_be_empty(timeout=45000)
    cookies = await context.cookies(ORIGIN)
    sessions = [cookie for cookie in cookies if cookie['name'] == 'platform_session']
    assert len(sessions) == 1 and sessions[0]['domain'] == 'fleet.test', sessions
    assert not any(cookie['name'] in {'platform_handoff', 'oc_ui_session'} for cookie in cookies), cookies


async def admin_configuration(page, admin, csrf):
    await navigate(page, '模型配置', '模型配置')
    await page.get_by_role('button', name='添加 Provider').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('Provider ID').fill('e2e')
    await dialog.get_by_label('显示名称').fill('Acceptance Provider')
    await dialog.get_by_label('Provider 引擎').click()
    await page.get_by_role('option', name='OpenAI Compatible').click()
    await dialog.get_by_label('Base URL').fill('http://127.0.0.1:9/v1')
    await dialog.get_by_label('模型 ID（每行一个）').fill('public-v1\npublic-v2\npersonal')
    await dialog.get_by_label('默认模型 ID（可选）').fill('public-v1')
    await dialog.get_by_text('高级 Provider JSON').click()
    await dialog.get_by_label('高级 Provider JSON').fill('{"options":{"acceptanceExtension":{"preserved":true}}}')
    await page.screenshot(path=str(RESULTS / 'admin-provider-form-filled.png'), full_page=True)
    await dialog.get_by_role('button', name='保存到草稿').click()
    await expect(page.get_by_text('Acceptance Provider')).to_be_visible()

    await navigate(page, 'MCP', 'MCP')
    for identifier, kind in [('remote-e2e', 'remote'), ('local-e2e', 'local')]:
        await page.get_by_role('button', name='添加 MCP').click()
        dialog = page.get_by_role('dialog')
        await dialog.get_by_label('稳定 ID').fill(identifier)
        await dialog.get_by_label('启用', exact=True).uncheck()
        if kind == 'remote':
            await dialog.get_by_label('服务 URL').fill('http://127.0.0.1:9/mcp')
            await dialog.get_by_label('请求头 JSON').fill('{"X-Acceptance":"safe"}')
            await dialog.get_by_label('OAuth 行为').click()
            await page.get_by_role('option', name='使用以下 OAuth 配置').click()
            await dialog.get_by_label('OAuth 配置 JSON').fill('{"clientId":"acceptance-client"}')
        else:
            await dialog.get_by_label('连接类型').click()
            await page.get_by_role('option', name='本地命令').click()
            await dialog.get_by_label('命令与参数（每行一项）').fill('/bin/sh\n-c\nprintf local')
            await dialog.get_by_label('环境变量 JSON').fill('{"E2E_MCP":"safe"}')
        await dialog.get_by_role('button', name='保存到草稿').click()
        await expect(page.get_by_text(identifier, exact=True)).to_be_visible()

    await navigate(page, '公共指令', '公共指令')
    await page.get_by_role('button', name='添加指令').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('稳定 ID').fill('acceptance-rule')
    await dialog.get_by_label('指令正文').fill('Acceptance rule initial')
    await dialog.get_by_role('button', name='保存到草稿').click()
    await page.get_by_label('编辑 acceptance-rule').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('指令正文').fill('Acceptance rule edited')
    await dialog.get_by_role('button', name='保存到草稿').click()

    await navigate(page, 'Agent 提示词', 'Agent 提示词')
    await page.get_by_role('button', name='添加 Agent').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('稳定名称').fill('agent-e2e')
    await dialog.get_by_label('描述').fill('Acceptance agent')
    await dialog.get_by_label('基础提示词（prompt）').fill('Base prompt initial')
    await dialog.get_by_role('button', name='保存到草稿').click()
    card = page.get_by_role('heading', name='agent-e2e').locator('xpath=ancestor::div[contains(@class,"MuiCardContent-root")]')
    await card.get_by_role('button').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('基础提示词（prompt）').fill('Base prompt edited')
    await dialog.get_by_role('button', name='保存到草稿').click()

    await page.get_by_role('button', name='命令', exact=True).click()
    await page.get_by_role('button', name='添加命令').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('稳定名称').fill('command-e2e')
    await dialog.get_by_label('描述').fill('Acceptance command')
    await dialog.get_by_label('命令模板（template）').fill('Run acceptance command with $ARGUMENTS')
    await dialog.get_by_label('执行 Agent（可选）').fill('agent-e2e')
    await dialog.get_by_role('button', name='保存到草稿').click()
    await expect(page.get_by_role('heading', name='command-e2e')).to_be_visible()

    # One in-memory draft survives route changes before the first explicit save.
    await navigate(page, '模型配置', '模型配置')
    await expect(page.get_by_text('Acceptance Provider')).to_be_visible()
    await navigate(page, '公共指令', '公共指令')
    await expect(page.get_by_text('Acceptance rule edited')).to_be_visible()
    await navigate(page, 'Agent 提示词', 'Agent 提示词')
    card = page.get_by_role('heading', name='agent-e2e').locator('xpath=ancestor::div[contains(@class,"MuiCardContent-root")]')
    await card.get_by_role('button').click()
    await expect(page.get_by_role('dialog').get_by_label('基础提示词（prompt）')).to_have_value('Base prompt edited')
    await page.get_by_role('dialog').get_by_role('button', name='取消').click()
    saved = await save_draft(page)
    assert saved['revision'] == 1
    await page.reload()
    card = page.get_by_role('heading', name='agent-e2e').locator('xpath=ancestor::div[contains(@class,"MuiCardContent-root")]')
    await card.get_by_role('button').click()
    await expect(page.get_by_role('dialog').get_by_label('基础提示词（prompt）')).to_have_value('Base prompt edited')
    await page.get_by_role('dialog').get_by_role('button', name='取消').click()
    stored = await api(admin, '/fleet/api/draft')
    assert stored['revision'] == 1
    assert stored['release']['config']['provider']['e2e']['options']['baseURL'] == 'http://127.0.0.1:9/v1'
    assert stored['release']['config']['provider']['e2e']['options']['acceptanceExtension'] == {'preserved': True}
    assert stored['release']['config']['mcp']['remote-e2e']['oauth'] == {'clientId': 'acceptance-client'}
    assert stored['release']['config']['command']['command-e2e']['template'] == 'Run acceptance command with $ARGUMENTS'
    assert 'prompt' not in stored['release']['config']['command']['command-e2e']
    assert CREDENTIAL not in json.dumps(stored)
    record('react_structured_provider_mcp_rule_prompt_shared_draft_save_reload', {'revision': stored['revision']})

    # A second writer advances the CAS while this page keeps an unsaved edit.
    await navigate(page, '公共指令', '公共指令')
    await page.get_by_label('编辑 acceptance-rule').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('指令正文').fill('UI CONFLICT VALUE MUST NOT WIN')
    await dialog.get_by_role('button', name='保存到草稿').click()
    second = await api(admin, '/fleet/api/draft')
    second['release']['rules']['second-writer'] = 'Second writer remains authoritative'
    committed = await api(admin, '/fleet/api/draft', 'PUT', second, csrf=csrf)
    assert committed['revision'] == 2
    async with page.expect_response(lambda response: response.url == ORIGIN + '/fleet/api/draft' and response.request.method == 'PUT') as pending:
        await page.get_by_role('button', name='保存草稿', exact=True).click()
    assert (await pending.value).status == 409
    await expect(page.get_by_text(re.compile('草稿版本冲突'))).to_be_visible()
    await expect(page.get_by_text('UI CONFLICT VALUE MUST NOT WIN')).to_be_visible()
    authoritative = await api(admin, '/fleet/api/draft')
    assert authoritative['release']['rules']['acceptance-rule'] == 'Acceptance rule edited'
    assert authoritative['release']['rules']['second-writer'] == 'Second writer remains authoritative'
    await page.get_by_role('button', name='加载最新版').click()
    await expect(page.get_by_text('Second writer remains authoritative')).to_be_visible()
    record('react_stale_revision_409_keeps_ui_edit_without_overwriting_second_writer')


async def skill_flow(page, admin):
    await navigate(page, 'SKILL', 'SKILL')
    releases_before = await api(admin, '/fleet/api/releases')
    assert releases_before['releases'] == []
    request_paths = []
    page.on('request', lambda request: request_paths.append((request.method, request.url)))
    zip_input = page.locator('input[accept*=".zip"]')
    await zip_input.set_input_files({'name': 'acceptance.zip', 'mimeType': 'application/zip', 'buffer': skill_zip()})
    await expect(page.get_by_text('acceptance', exact=True).first).to_be_visible(timeout=30000)
    await page.get_by_text('scripts/check.sh', exact=True).click()
    mode = page.get_by_role('switch')
    await expect(mode).to_be_checked()
    await mode.uncheck()
    await expect(page.get_by_text('普通文件（0644）')).to_be_visible()
    await mode.check()
    await page.get_by_role('button', name='保存到草稿', exact=True).last.click()

    await page.get_by_text('data.bin', exact=True).click()
    await expect(page.get_by_text('二进制', exact=True)).to_be_visible()
    path = page.get_by_label('相对路径 / 重命名')
    await path.fill('scripts/check.sh')
    await page.get_by_role('button', name='保存到草稿', exact=True).last.click()
    await expect(page.get_by_text('目标路径已存在')).to_be_visible()
    await path.fill('assets/payload.bin')
    await page.get_by_role('button', name='保存到草稿', exact=True).last.click()
    await expect(page.get_by_text('assets/payload.bin', exact=True)).to_be_visible()

    with tempfile.TemporaryDirectory(prefix='webkitdirectory-') as temporary:
        directory = Path(temporary) / 'uploaded-folder-name-is-not-the-skill-name'
        (directory / 'scripts').mkdir(parents=True)
        (directory / 'assets').mkdir()
        (directory / 'SKILL.md').write_text('---\nname: directory-acceptance\ndescription: Browser directory import acceptance\n---\nRun scripts/helper.sh.\n')
        (directory / 'scripts' / 'helper.sh').write_text('#!/bin/sh\nprintf "DIRECTORY_SKILL_OK\\n"\n')
        (directory / 'assets' / 'payload.bin').write_bytes(bytes([222, 173, 190, 239, 0, 65]))
        await page.locator('input[webkitdirectory]').set_input_files(str(directory))
        await expect(page.get_by_text('directory-acceptance', exact=True).first).to_be_visible(timeout=30000)
        await page.get_by_text('scripts/helper.sh', exact=True).click()
        directory_mode = page.get_by_role('switch')
        await expect(directory_mode).not_to_be_checked()
        await directory_mode.check()
        await page.get_by_role('button', name='保存到草稿', exact=True).last.click()
        await page.get_by_text('assets/payload.bin', exact=True).click()
        await expect(page.get_by_text('二进制', exact=True)).to_be_visible()
        await expect(page.get_by_text('6 字节', exact=False)).to_be_visible()

    assert not any('/fleet/api/draft/publish' in url or '/fleet/api/releases' in url and method == 'POST'
                   for method, url in request_paths), request_paths
    assert (await api(admin, '/fleet/api/releases'))['releases'] == []
    await page.screenshot(path=str(RESULTS / 'admin-skills.png'), full_page=True)
    saved = await save_draft(page)
    files = saved['release']['skills']['acceptance']
    assert files['scripts/check.sh']['mode'] == 493
    assert files['assets/payload.bin']['base64'] == 'AP8B/kE='
    directory_files = saved['release']['skills']['directory-acceptance']
    assert set(directory_files) == {'SKILL.md', 'scripts/helper.sh', 'assets/payload.bin'}
    assert directory_files['scripts/helper.sh']['mode'] == 493
    assert directory_files['assets/payload.bin'] == {'base64': '3q2+7wBB', 'mode': 420}
    definition = base64.b64decode(directory_files['SKILL.md']['base64']).decode()
    assert 'name: directory-acceptance' in definition and 'description: Browser directory import acceptance' in definition
    record('react_zip_and_webkitdirectory_skill_paths_binary_modes_collision_and_no_auto_publish')


async def credential_flow(page, admin):
    await navigate(page, '模型认证', '模型认证')
    await page.get_by_role('button', name='添加认证').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('Provider ID').fill('e2e')
    await dialog.get_by_label('API Key').fill(CREDENTIAL)
    async with page.expect_response(lambda response: '/fleet/api/credentials/e2e' in response.url and response.request.method == 'PUT') as pending:
        await dialog.get_by_role('button', name='确认写入').click()
    assert (await pending.value).status == 200
    await expect(page.get_by_text('已配置')).to_be_visible()
    assert CREDENTIAL not in await page.locator('body').inner_text()
    metadata = await api(admin, '/fleet/api/credentials')
    assert metadata['revision'] == 1 and metadata['credentials'][0]['provider'] == 'e2e'
    assert set(metadata['credentials'][0]) <= {'provider', 'configured', 'updated_at'}
    assert CREDENTIAL not in json.dumps(await api(admin, '/fleet/api/draft'))
    for source in await page.locator('script[src]').evaluate_all('(nodes) => nodes.map(node => node.src)'):
        bundle = await admin.request.get(source)
        assert CREDENTIAL not in await bundle.text()
    controller = DOCKER.containers.get(PREFIX + '-controller')
    probe = controller.exec_run(['python', '-c',
        'from pathlib import Path; s=Path("/srv/coding-fleet/controller/state.json").read_text(); print("true" if "dummy-platform-key-never-log" not in s else "false")'])
    assert probe.exit_code == 0 and json.loads(probe.output) is True
    await page.screenshot(path=str(RESULTS / 'admin-credentials.png'), full_page=True)
    record('react_write_only_credentials_metadata_and_secret_absence')


async def publish(page, version, activate=True):
    if '/releases' not in page.url:
        await navigate(page, '版本发布', '版本发布')
    await page.get_by_role('button', name='发布新版本').click()
    dialog = page.get_by_role('dialog')
    await dialog.get_by_label('唯一版本 ID').fill(version)
    if activate:
        await dialog.get_by_label('发布后立即激活（仅在实例下次启动时采用）').check()
    button = dialog.get_by_role('button', name=re.compile('发布版本|保存草稿并发布'))
    async with page.expect_response(lambda response: response.url == ORIGIN + '/fleet/api/draft/publish' and response.request.method == 'POST', timeout=180000) as pending:
        await button.click()
    response = await pending.value
    assert response.status == 200, await response.text()
    value = await response.json()
    assert value['id'] == version and (not activate or value['current'] == version)
    await expect(page.get_by_text(version + ' · 当前')).to_be_visible()
    return value


async def rotate_credential(page):
    await navigate(page, '模型认证', '模型认证')
    await page.get_by_role('button', name='替换密钥').click()
    dialog = page.get_by_role('dialog')
    assert await dialog.get_by_label('Provider ID').input_value() == 'e2e'
    await dialog.get_by_label('API Key').fill(ROTATED_CREDENTIAL)
    async with page.expect_response(lambda response: '/fleet/api/credentials/e2e' in response.url and response.request.method == 'PUT') as pending:
        await dialog.get_by_role('button', name='确认写入').click()
    assert (await pending.value).status == 200


async def main(mode):
    inventory()
    gateway_ip = os.environ['GATEWAY_IP']
    original_resolver = socket.getaddrinfo
    socket.getaddrinfo = lambda host, port, *args, **kwargs: original_resolver(gateway_ip if host == 'fleet.test' else host, port, *args, **kwargs)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=[
            '--no-sandbox', '--disable-dev-shm-usage', '--disable-background-timer-throttling',
            '--disable-renderer-backgrounding', '--no-proxy-server', '--host-resolver-rules=MAP fleet.test ' + gateway_ip,
        ])
        if os.environ.get('FLEET_ACCEPTANCE') == 'codex':
            from codex_acceptance import run
            await run(mode, browser, sys.modules[__name__])
            await browser.close()
            return
        if mode == 'recovery':
            state = json.loads((RESULTS / 'state.json').read_text())
            user = await browser.new_context(storage_state=str(RESULTS / 'user-storage.json'))
            await wait_backend(user)
            app = await user.new_page()
            await app.goto(ORIGIN)
            await expect(app.locator('#root')).not_to_be_empty(timeout=30000)
            if state['session']:
                assert (await api(user, '/api/session/' + state['session']))['id'] == state['session']
                assert await model_config(user) == state['model']
            gateway = DOCKER.containers.get(PREFIX + '-gateway')
            assert gateway.id != state['gateway_id']
            instance = DOCKER.containers.get('coding-user-' + state['uid'])
            assert set(gateway.attrs['NetworkSettings']['Networks']) & set(instance.attrs['NetworkSettings']['Networks'])
            await expect(app.locator('#coding-fleet-toolbar')).to_be_visible()
            await app.screenshot(path=str(RESULTS / 'recovered.png'))
            record('gateway_recreation_recovers_network_cookie_session_model_and_toolbar')
            await browser.close()
            return

        admin = await browser.new_context(viewport={'width': 1440, 'height': 1000})
        page = await admin.new_page()
        admin_errors = []
        page.on('pageerror', lambda error: admin_errors.append(str(error)))
        page.on('dialog', lambda dialog: asyncio.create_task(dialog.accept()))

        assert len(os.environ['ADMIN_PASSWORD']) == len(PASSWORD) == len(RESET_PASSWORD) == 8
        assert len(TOO_SHORT_PASSWORD) == 7
        assert (await api(admin, '/fleet/health'))['status'] == 'ok'
        await api(admin, '/health', status=401)
        await page.goto(ORIGIN + '/fleet/login')
        await expect(page.get_by_role('heading', name='登录开发平台')).to_be_visible()
        await page.screenshot(path=str(RESULTS / 'admin-login.png'), full_page=True)
        await central_login(page, os.environ['ADMIN_USERNAME'])
        await expect(page.get_by_role('heading', name='你好，e2e-admin')).to_be_visible()
        await page.screenshot(path=str(RESULTS / 'admin-overview.png'), full_page=True)
        me = await api(admin, '/fleet/api/me')
        csrf = me['csrf']
        system = await api(admin, '/fleet/api/system')
        assert system['ready'] and system['quota_mode'] == 'development' and not system['quota_enforced']
        invalid = await api(admin, '/fleet/api/draft')
        invalid['release']['config']['notSupportedByRuntimeSchema'] = True
        diagnostic = await api(admin, '/fleet/api/draft', 'PUT', invalid, status=422, csrf=csrf)
        assert isinstance(diagnostic['detail'], list) and diagnostic['detail'], diagnostic
        assert all(item['loc'][:2] == ['body', 'config'] and item['msg'] == '字段无效'
                   for item in diagnostic['detail']), diagnostic
        assert (await api(admin, '/fleet/api/draft'))['revision'] == invalid['revision']
        await api(admin, '/fleet/api/not-a-real-api', status=404)
        await api(admin, '/fleet/assets/not-a-real-asset.js', status=404)
        await api(admin, '/fleet/api/users', 'POST', {
            'username': 'e2e-too-short', 'password': TOO_SHORT_PASSWORD, 'admin': False,
        }, status=422, csrf=csrf)
        record('react_login_overview_health_safe_schema_422_and_reserved_404_boundaries')

        await navigate(page, '账号与实例', '账号与实例')
        users = []
        for username in ('e2e-alice', 'e2e-bob'):
            await page.get_by_role('button', name='创建账号').click()
            dialog = page.get_by_role('dialog')
            await dialog.get_by_label('用户名').fill(username)
            await dialog.get_by_label('初始密码').fill(TOO_SHORT_PASSWORD)
            await expect(dialog.get_by_role('button', name='创建', exact=True)).to_be_disabled()
            await dialog.get_by_label('初始密码').fill(PASSWORD)
            async with page.expect_response(lambda response: response.url == ORIGIN + '/fleet/api/users' and response.request.method == 'POST') as pending:
                await dialog.get_by_role('button', name='创建', exact=True).click()
            response = await pending.value
            assert response.status == 201, await response.text()
            users.append(await response.json())
            await expect(page.get_by_text(username, exact=True).first).to_be_visible()
        uid, other = users[0]['id'], users[1]['id']
        (RESULTS / 'users.json').write_text(json.dumps(users))
        await api(admin, f'/fleet/api/users/{other}/password', 'POST', {
            'password': TOO_SHORT_PASSWORD,
        }, status=422, csrf=csrf)
        await page.get_by_role('button', name=re.compile('^e2e-bob')).click()
        await expect(page.get_by_label('CPU 核数')).to_have_value('2')
        await page.get_by_role('tab', name='账号安全').click()
        await page.get_by_role('button', name='重置密码').click()
        password_dialog = page.get_by_role('dialog')
        await password_dialog.get_by_label('新密码').fill(TOO_SHORT_PASSWORD)
        await expect(password_dialog.get_by_role('button', name='重置', exact=True)).to_be_disabled()
        await password_dialog.get_by_label('新密码').fill(RESET_PASSWORD)
        async with page.expect_response(lambda response: response.url == ORIGIN + f'/fleet/api/users/{other}/password' and response.request.method == 'POST') as pending:
            await password_dialog.get_by_role('button', name='重置', exact=True).click()
        assert (await pending.value).status == 200
        record('password_minimum_rejects_seven_and_accepts_exactly_eight_for_create_and_reset')
        await page.get_by_role('button', name=re.compile('^e2e-alice')).click()
        await expect(page.get_by_label('CPU 核数')).to_have_value('2')
        await page.get_by_label('CPU 核数').fill('1')
        await page.get_by_label('内存 MiB').fill('1024')
        await page.get_by_label('磁盘 GiB').fill('2')
        await page.get_by_label('替换全部环境变量').check()
        await page.get_by_label('环境变量 JSON').fill(json.dumps({'E2E_SECRET': ENV_VALUE, 'OPENCODE_DISABLE_MODELS_FETCH': 'true'}))
        async with page.expect_response(lambda response: f'/fleet/api/instances/{uid}' in response.url and response.request.method == 'PUT') as pending:
            await page.get_by_role('button', name='保存实例配置').click()
        assert (await pending.value).status == 200
        await expect(page.get_by_label('替换全部环境变量')).not_to_be_checked()
        assert await page.get_by_label('环境变量 JSON').count() == 0
        safe_record = await api(admin, f'/fleet/api/instances/{uid}')
        assert safe_record['cpu'] == 1 and safe_record['memory_mb'] == 1024
        assert not {'env', 'backend_password', 'backend_url'} & safe_record.keys()
        await page.screenshot(path=str(RESULTS / 'admin-accounts.png'), full_page=True)
        record('react_create_two_accounts_quota_env_opt_in_and_secret_non_readback')

        await admin_configuration(page, admin, csrf)
        await skill_flow(page, admin)
        await credential_flow(page, admin)

        route_headings = {
            'providers': '模型配置', 'mcp': 'MCP', 'rules': '公共指令', 'prompts': 'Agent 提示词',
            'skills': 'SKILL', 'credentials': '模型认证', 'releases': '版本发布', 'accounts': '账号与实例',
        }
        for route, heading in route_headings.items():
            await page.goto(f'{ORIGIN}/fleet/{route}')
            await page.reload()
            await expect(page.get_by_role('heading', name=heading, exact=True)).to_be_visible()
            if route not in {'skills', 'credentials', 'accounts'}:
                await page.screenshot(path=str(RESULTS / f'admin-{route}.png'), full_page=True)
        assert not admin_errors, admin_errors
        record('react_admin_deep_link_refresh_all_pages_and_desktop_screenshots', {'page_errors': admin_errors})

        mobile = await admin.new_page()
        mobile_errors = []
        mobile.on('pageerror', lambda error: mobile_errors.append(str(error)))
        await mobile.set_viewport_size({'width': 390, 'height': 844})
        await mobile.goto(ORIGIN + '/fleet/')
        await mobile.get_by_role('button', name='打开导航').click()
        await expect(mobile.get_by_role('link', name='版本发布', exact=True)).to_be_visible()
        await mobile.screenshot(path=str(RESULTS / 'admin-mobile-drawer.png'), full_page=True)
        assert not mobile_errors, mobile_errors
        await mobile.close()
        record('react_mobile_drawer_visible_without_page_errors')

        await page.goto(ORIGIN + '/fleet/releases')
        published_v1 = await publish(page, 'v1')
        release_v1 = await api(admin, '/fleet/api/releases/v1')
        assert release_v1['config']['model'] == 'e2e/public-v1'
        assert release_v1['rules']['acceptance-rule'] == 'Acceptance rule edited'
        assert release_v1['config']['agent']['agent-e2e']['prompt'] == 'Base prompt edited'
        assert release_v1['config']['command']['command-e2e']['template'] == 'Run acceptance command with $ARGUMENTS'
        assert release_v1['skills']['acceptance']['scripts/check.sh']['mode'] == 493
        assert CREDENTIAL not in json.dumps(release_v1)
        await page.screenshot(path=str(RESULTS / 'admin-releases.png'), full_page=True)
        record('react_atomic_draft_publish_v1_revision_and_immutable_readback', published_v1)

        user = await browser.new_context()
        user_page = await user.new_page()
        await central_login(user_page, 'e2e-alice')
        await expect(user_page.get_by_role('heading', name='你好，e2e-alice')).to_be_visible()
        await expect(user_page.get_by_text('已停止', exact=True)).to_be_visible()
        await api(admin, f'/fleet/api/instances/{uid}/start', 'POST', {}, csrf=csrf)
        app_errors = []
        user_page.on('pageerror', lambda error: app_errors.append(str(error)))
        await expect_application(user_page, user)
        applied_release = None
        for _ in range(30):
            applied_release = (await api(admin, f'/fleet/api/instances/{uid}'))['applied_release']
            if applied_release == 'v1':
                break
            await asyncio.sleep(1)
        assert applied_release == 'v1'
        native = container_probe(uid, '''
const fs=require('fs');const auth=JSON.parse(fs.readFileSync('/etc/opencode/credentials.json'));
const state=fs.readFileSync('/home/openchamber/.config/coding-fleet/current/state.json','utf8');
const config=fs.readFileSync('/home/openchamber/.config/coding-fleet/current/opencode.json','utf8');
console.log(JSON.stringify({native:Boolean(auth.providers.e2e),stateClean:!state.includes('dummy-platform-key-never-log'),configClean:!config.includes('dummy-platform-key-never-log')}));
''')
        skill = container_probe(uid, '''
const fs=require('fs');const root='/home/openchamber/.config/coding-fleet/current/skills/acceptance/';
const binary=fs.readFileSync(root+'assets/payload.bin');const mode=fs.statSync(root+'scripts/check.sh').mode;
console.log(JSON.stringify({scriptExecutable:Boolean(mode&0o111),binaryExact:binary.equals(Buffer.from([0,255,1,254,65]))}));
''')
        (RESULTS / 'runtime-probes.json').write_text(json.dumps({'native_credentials': native, 'skill_files': skill}, indent=2))
        record('new_instance_native_credential_and_published_binary_executable_skill')

        toolbar = user_page.locator('#coding-fleet-toolbar')
        await expect(toolbar).to_be_visible()
        await toolbar.get_by_role('button', name='展开平台操作', exact=True).click()
        management_link = toolbar.locator('a')
        logout_button = toolbar.get_by_role('button', name='退出开发平台登录', exact=True)
        await expect(management_link).to_be_visible()
        await expect(management_link).to_have_text('管理后台')
        await expect(management_link).to_have_attribute('aria-label', '打开管理后台')
        await expect(logout_button).to_be_visible()
        await expect(logout_button).to_have_text('退出登录')
        await expect(logout_button).to_have_attribute('aria-label', '退出开发平台登录')
        await user_page.screenshot(path=str(RESULTS / 'openchamber-toolbar.png'), animations='disabled', timeout=120000)
        box = await toolbar.evaluate('(element) => { const box = element.getBoundingClientRect(); return {x: box.x, y: box.y, width: box.width, height: box.height} }')
        viewport = user_page.viewport_size
        assert box and viewport and 0 <= box['x'] <= 24 and box['y'] >= 0 and box['y'] + box['height'] <= viewport['height']
        await management_link.click()
        await user_page.wait_for_url(re.compile(r'/fleet/?$'))
        await expect(user_page.get_by_role('heading', name='你好，e2e-alice')).to_be_visible()
        await user_page.goto(ORIGIN)
        await expect(toolbar).to_be_visible()
        assert not app_errors, app_errors
        record('openchamber_edge_toolbar_management_link_visible_clickable', {'page_errors': app_errors})

        assert await model_config(user) == 'e2e/public-v1'
        enterprise = await api(user, '/api/openchamber/enterprise-policy')
        assert enterprise['enterpriseMode'] is True
        await api(user, '/api/credential', 'POST', {}, status=403)
        session = await api(user, '/api/session', 'POST', {'title': 'Acceptance persistent session', 'location': {'directory': '/home/openchamber'}})
        session_id = session['id']
        await terminal(user, "printf '%s%s\\n' FLEET_ SHELL_OK; test \"$E2E_SECRET\" = dummy-env-value-never-echo && printf '%s%s\\n' ENV_ PRESENT; printf persisted > /home/openchamber/e2e-marker", 'ENV_PRESENT')
        await terminal(user, "mkdir -p /home/openchamber/e2e-project/.opencode/skills/custom-dir; printf '%s\\n' '---' 'name: acceptance' 'description: Project override' '---' 'PROJECT_SKILL_WINS' > /home/openchamber/e2e-project/.opencode/skills/custom-dir/SKILL.md; printf '%s%s\\n' SKILL_ WRITTEN", 'SKILL_WRITTEN')
        matches = []
        for _ in range(40):
            skills = await api(user, '/api/skill?location[directory]=/home/openchamber/e2e-project')
            matches = [item for item in skills if item['name'] == 'acceptance']
            if len(matches) == 1 and 'e2e-project' in matches[0]['path']:
                break
            await asyncio.sleep(0.25)
        assert len(matches) == 1 and 'e2e-project' in matches[0]['path'], matches
        cookie = await instance_cookie_header(user)
        async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
            async with client.stream('GET', ORIGIN + '/api/event', headers={'Cookie': cookie, 'Origin': ORIGIN}) as stream:
                assert stream.status_code == 200 and 'text/event-stream' in stream.headers['content-type']
                async with asyncio.timeout(20):
                    async for line in stream.aiter_lines():
                        if line.startswith('data:'):
                            assert json.loads(line[5:])
                            break
                    else:
                        raise AssertionError('SSE ended without data')
        await terminal(user, "node -e \"const fs=require('fs');const p=process.env.HOME+'/.config/opencode/opencode.json';const c=JSON.parse(fs.readFileSync(p));c.model='e2e/personal';fs.writeFileSync(p+'.tmp',JSON.stringify(c));fs.renameSync(p+'.tmp',p)\" && printf '%s%s\\n' MODEL_ SAVED", 'MODEL_SAVED')
        container_probe(uid, "const fs=require('fs');console.log(JSON.stringify({saved:JSON.parse(fs.readFileSync('/home/openchamber/.config/opencode/opencode.json')).model==='e2e/personal'}))")
        for _ in range(20):
            if await model_config(user) == 'e2e/personal':
                break
            await asyncio.sleep(0.25)
        saved_model = await model_config(user)
        assert saved_model == 'e2e/personal', saved_model
        record('openchamber_session_terminal_ws_sse_personal_model_and_project_skill_priority')
        await user_page.close()

        bob = await browser.new_context()
        bob_page = await bob.new_page()
        await central_login(bob_page, 'e2e-bob', RESET_PASSWORD)
        bob_me = await api(bob, '/fleet/api/me')
        await api(bob, f'/fleet/api/instances/{uid}', status=403)
        await api(bob, f'/fleet/api/instances/{uid}/stop', 'POST', {}, status=403, csrf=bob_me['csrf'])
        await api(bob, '/fleet/api/users', status=403)
        alice_me = await api(user, '/fleet/api/me')
        await api(user, f'/fleet/api/instances/{uid}/stop', 'POST', {}, csrf=alice_me['csrf'])
        await api(admin, f'/fleet/api/instances/{other}', 'PUT', {'cpu': 1, 'memory_mb': 1024, 'disk_gb': 1,
                  'env': {'OPENCODE_DISABLE_MODELS_FETCH': 'true'}}, csrf=csrf)
        await api(bob, f'/fleet/api/instances/{other}/start', 'POST', {}, csrf=bob_me['csrf'])
        await wait_backend(bob)
        await bob_page.goto(ORIGIN)
        await expect(bob_page.locator('#root')).not_to_be_empty(timeout=45000)
        bob_sessions = await api(bob, '/api/session?directory=/home/openchamber')
        assert session_id not in {item['id'] for item in bob_sessions}
        await terminal(bob, "test ! -e /home/openchamber/e2e-marker && printf '%s%s\\n' BOB_ ISOLATED", 'BOB_ISOLATED')
        await bob_page.screenshot(path=str(RESULTS / 'bob-openchamber.png'))
        await api(bob, f'/fleet/api/instances/{other}/stop', 'POST', {}, csrf=bob_me['csrf'])
        await api(user, f'/fleet/api/instances/{uid}/start', 'POST', {}, csrf=alice_me['csrf'])
        await wait_backend(user)
        assert (await api(user, '/api/session/' + session_id))['id'] == session_id
        await bob.close()
        record('same_origin_two_context_backend_session_home_and_lifecycle_isolation')

        # Change the structured model default, save, and publish v2 through draft/publish.
        await page.goto(ORIGIN + '/fleet/providers', wait_until='domcontentloaded')
        await expect(page.get_by_role('heading', name='模型配置', exact=True)).to_be_visible(timeout=30000)
        revision_before_v2 = (await api(admin, '/fleet/api/draft'))['revision']
        await page.get_by_label('编辑 e2e').click()
        dialog = page.get_by_role('dialog')
        await expect(dialog.get_by_label('Provider ID')).to_have_value('e2e')
        await expect(dialog.get_by_label('默认模型 ID（可选）')).to_have_value('public-v1')
        await dialog.get_by_label('默认模型 ID（可选）').fill('public-v2')
        await dialog.get_by_role('button', name='保存到草稿').click()
        await page.evaluate("history.pushState({}, '', '/fleet/releases'); dispatchEvent(new PopStateEvent('popstate'))")
        await expect(page.get_by_role('heading', name='版本发布', exact=True)).to_be_visible()
        await publish(page, 'v2')
        assert (await api(admin, '/fleet/api/draft'))['revision'] == revision_before_v2 + 1
        assert (await api(admin, '/fleet/api/releases/v2'))['config']['model'] == 'e2e/public-v2'
        running = await api(admin, f'/fleet/api/instances/{uid}')
        assert running['applied_release'] == 'v1', running
        assert await model_config(user) == 'e2e/personal'
        await rotate_credential(page)
        metadata = await api(admin, '/fleet/api/credentials')
        assert metadata['revision'] == 2 and CREDENTIAL not in json.dumps(metadata) and ROTATED_CREDENTIAL not in json.dumps(metadata)
        before_restart = DOCKER.containers.get('coding-user-' + uid).id
        await api(admin, f'/fleet/api/instances/{uid}/restart', 'POST', {}, csrf=csrf)
        await wait_backend(user)
        await asyncio.sleep(5)
        restarted = await api(admin, f'/fleet/api/instances/{uid}')
        assert restarted['applied_release'] == 'v2' and DOCKER.containers.get('coding-user-' + uid).id == before_restart
        container_probe(uid, '''
const fs=require('fs');const auth=JSON.parse(fs.readFileSync('/etc/opencode/credentials.json'));
console.log(JSON.stringify({rotated:auth.providers.e2e===process.env.EXPECTED}));
''', {'EXPECTED': ROTATED_CREDENTIAL})
        assert (await api(user, '/api/session/' + session_id))['id'] == session_id
        assert await model_config(user) == 'e2e/personal'
        record('v2_activation_keeps_running_v1_then_restart_applies_v2_and_rotated_credential')

        await page.goto(ORIGIN + '/fleet/accounts')
        await page.get_by_role('button', name=re.compile('^e2e-alice')).click()
        await expect(page.get_by_label('磁盘 GiB')).to_have_value('2')
        await page.get_by_label('磁盘 GiB').fill('3')
        assert not await page.get_by_label('替换全部环境变量').is_checked()
        async with page.expect_response(lambda response: f'/fleet/api/instances/{uid}' in response.url and response.request.method == 'PUT') as pending:
            await page.get_by_role('button', name='保存实例配置').click()
        assert (await pending.value).status == 200
        before_rebuild = DOCKER.containers.get('coding-user-' + uid).id
        await api(admin, f'/fleet/api/instances/{uid}/rebuild', 'POST', {}, csrf=csrf)
        await wait_backend(user)
        await asyncio.sleep(5)
        rebuilt = DOCKER.containers.get('coding-user-' + uid)
        assert rebuilt.id != before_rebuild
        assert rebuilt.attrs['HostConfig']['Memory'] == 1024 * 1024**2
        assert rebuilt.attrs['HostConfig']['CpuQuota'] / rebuilt.attrs['HostConfig']['CpuPeriod'] == 1
        assert (await api(user, '/api/session/' + session_id))['id'] == session_id
        assert await model_config(user) == 'e2e/personal'
        await terminal(user, "test \"$(cat /home/openchamber/e2e-marker)\" = persisted && test \"$E2E_SECRET\" = dummy-env-value-never-echo && printf '%s%s\\n' PERSIST_ OK", 'PERSIST_OK')
        stats = await api(admin, f'/fleet/api/instances/{uid}/stats')
        assert stats['disk_enforced'] is False
        record('rebuild_preserves_session_personal_model_home_env_credentials_and_quota_semantics')

        logout_page = await user.new_page()
        await logout_page.goto(ORIGIN)
        await expect(logout_page.locator('#coding-fleet-toolbar')).to_be_visible()
        old_cookie = await instance_cookie_header(user)
        async with logout_page.expect_response(lambda response: response.url == ORIGIN + '/fleet/logout' and response.request.method == 'POST') as pending:
            await logout_page.get_by_role('button', name='展开平台操作', exact=True).click()
            await logout_page.get_by_role('button', name='退出开发平台登录', exact=True).click()
        assert (await pending.value).status == 200
        await logout_page.wait_for_url(ORIGIN + '/fleet/login', timeout=20000)
        await expect(logout_page.get_by_role('heading', name='登录开发平台')).to_be_visible()
        assert not await logout_page.get_by_label('密码').input_value()
        replay = await playwright.request.new_context(extra_http_headers={'Cookie': old_cookie, 'Origin': ORIGIN})
        response = await replay.get(ORIGIN + '/fleet/api/me')
        assert response.status == 401
        await replay.dispose()
        record('toolbar_direct_logout_uses_csrf_returns_react_login_and_rejects_old_cookie')

        await central_login(logout_page, 'e2e-alice')
        await user.storage_state(path=str(RESULTS / 'user-storage.json'))
        for container_name in (PREFIX + '-gateway', PREFIX + '-controller'):
            logs = DOCKER.containers.get(container_name).logs().decode(errors='replace')
            assert all(secret not in logs for secret in (ENV_VALUE, CREDENTIAL, ROTATED_CREDENTIAL))
        assert not admin_errors and not app_errors, {'admin': admin_errors, 'application': app_errors}
        (RESULTS / 'state.json').write_text(json.dumps({
            'uid': uid, 'other': other, 'session': session_id, 'model': 'e2e/personal',
            'gateway_id': DOCKER.containers.get(PREFIX + '-gateway').id, 'failures': FAILURES,
        }))
        record('readable_logs_secret_free_and_initial_phase_complete', {'page_errors': []})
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
        with (RESULTS / 'failures.log').open('a') as stream:
            traceback.print_exc(file=stream)
        raise
