import copy
import base64
import io
import json
import stat
import tarfile
import threading
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import MagicMock

import pytest
from docker.errors import APIError, NotFound
from fastapi.testclient import TestClient
from fastapi import HTTPException
from requests.exceptions import RequestException
from jsonschema import Draft202012Validator

from controller.app import create_app
from controller.config import Settings
from controller.models import InstanceSpec, ReleaseSpec
from controller.quota import QuotaError, XFSQuota
from controller.service import Controller


ID = 'a' * 32
TOKEN = 'disposable-test-secret'


class Resource:
    def __init__(self, collection, name, labels=None, **kwargs):
        self.collection, self.name, self.id = collection, name, name
        self.attrs = {'Labels': labels or {}, 'Config': {'Labels': labels or {}, 'Image': kwargs.get('image')}, 'Containers': {}}
        self.status = 'created'
        self.options = kwargs
        self.calls = []

    def reload(self):
        pass

    def start(self):
        self.calls.append('start')
        self.status = 'running'

    def stop(self, timeout):
        self.calls.append('stop')
        self.status = 'exited'

    def remove(self, **kwargs):
        self.calls.append('remove')
        del self.collection.items[self.name]

    def update(self, cpu_period=None, cpu_quota=None, mem_limit=None, memswap_limit=None, restart_policy=None):
        for name, value in {'cpu_period': cpu_period, 'cpu_quota': cpu_quota, 'mem_limit': mem_limit,
                            'memswap_limit': memswap_limit, 'restart_policy': restart_policy}.items():
            if value is not None:
                self.options[name] = value

    def wait(self, timeout):
        return {'StatusCode': 0}

    def connect(self, gateway):
        self.attrs['Containers'][gateway.id] = {}

    def disconnect(self, gateway):
        del self.attrs['Containers'][gateway.id]

    def stats(self, stream):
        return {'memory_stats': {'usage': 1234, 'limit': 2048},
                'cpu_stats': {'cpu_usage': {'total_usage': 300}, 'system_cpu_usage': 1000, 'online_cpus': 4},
                'precpu_stats': {'cpu_usage': {'total_usage': 200}, 'system_cpu_usage': 200}}


class Collection:
    def __init__(self):
        self.items = {}

    def get(self, name):
        if name not in self.items:
            raise NotFound('missing')
        return self.items[name]

    def create(self, *args, name=None, labels=None, **kwargs):
        if name is None:
            name = args[0]
        elif args:
            kwargs['image'] = args[0]
        resource = Resource(self, name, labels, **kwargs)
        self.items[name] = resource
        return resource


@pytest.fixture
def setup(tmp_path):
    docker = MagicMock()
    docker.containers, docker.networks, docker.volumes = Collection(), Collection(), Collection()
    docker.containers.create(name='coding-fleet-gateway')
    docker.volumes.create(name='shared-credentials')
    controller_container = docker.containers.create(name='coding-fleet-controller')
    controller_container.attrs['Mounts'] = [{'Type': 'volume', 'Name': 'shared-credentials', 'RW': True,
                                             'Destination': str(tmp_path / 'credentials')}]
    settings = Settings(TOKEN, data_root=tmp_path, quota_mode='development',
                        source_credential_volume='shared-credentials')
    service = Controller(settings, client=docker)
    service.config_validators[docker.images.get().id] = Draft202012Validator({'type': 'object', 'properties': {'model': {'type': 'string'}}})
    app = create_app(settings, service)
    with TestClient(app) as client:
        client.headers['Authorization'] = f'Bearer {TOKEN}'
        yield client, service, docker


def test_auth_health_and_secret_validation(setup):
    client, service, docker = setup
    for token in ('', 'Bearer ', 'Bearer wrong'):
        assert client.get('/v1/system', headers={'Authorization': token}).status_code == 401
    assert client.get('/health', headers={'Authorization': ''}).status_code == 200
    for value in ('', ' ', '\n'):
        with pytest.raises(ValueError):
            Settings(value)
    response = client.put(f'/v1/instances/{ID}', json={'env': {'OPENCHAMBER_UI_PASSWORD': 'TOP-SECRET'}})
    assert response.status_code == 422
    assert 'TOP-SECRET' not in response.text
    assert not docker.networks.items


def test_enterprise_policy_is_read_only_and_adopted_on_restart(setup):
    client, service, docker = setup
    service.put_credential('company', 'test-platform-key')
    service.create_release(ReleaseSpec(id='enterprise-v1', config={'provider': {
        'company': {'options': {'baseURL': 'https://example.invalid/v1'}, 'models': {'coder': {}}}}}, rules={}, skills={}))
    service.activate_release('enterprise-v1')
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 200
    service.action(ID, 'start')
    root = service.settings.data_root / 'credentials' / 'instances' / ID
    first = json.loads((root / 'opencode.json').read_bytes())
    assert 'test-platform-key' not in json.dumps(first)
    first_credentials = json.loads((root / 'credentials.json').read_bytes())
    assert first_credentials['providers']['company'] == 'test-platform-key'
    assert first['policies'] == [
        {'action': 'provider.use', 'resource': '*', 'effect': 'deny'},
        {'action': 'provider.use', 'resource': 'company', 'effect': 'allow'}]
    mount = next(m for m in service.container(ID).options['mounts'] if m['Target'] == '/etc/opencode')
    assert mount['ReadOnly'] is True
    assert mount['VolumeOptions']['Subpath'] == f'instances/{ID}'
    service.put_credential('company', 'rotated-test-key')
    assert json.loads((root / 'opencode.json').read_bytes()) == first
    assert json.loads((root / 'credentials.json').read_bytes()) == first_credentials
    service.action(ID, 'restart')
    assert json.loads((root / 'credentials.json').read_bytes())['providers']['company'] == 'rotated-test-key'


def test_native_provider_snapshot_keeps_keys_out_of_config(setup):
    client, service, docker = setup
    service.create_release(ReleaseSpec(id='native-policy', config={'providers': {
        'company': {'package': '@opencode/ai/providers/openai-compatible',
                    'settings': {'apiKey': 'native-private-key', 'baseURL': 'https://example.invalid/v1'}}}}, rules={}, skills={}))
    service.activate_release('native-policy')
    service.prepare_model_policy(ID)
    root = service.settings.data_root / 'credentials' / 'instances' / ID
    assert 'native-private-key' not in (root / 'opencode.json').read_text()
    assert json.loads((root / 'credentials.json').read_bytes())['providers']['company'] == 'native-private-key'
    assert 'native-private-key' not in json.dumps(service.get_release('native-policy'))


def test_codex_snapshot_uses_instance_proxy_key_and_keeps_other_providers(setup):
    client, service, docker = setup
    service.settings = replace(service.settings, codex_broker_url='http://codex-broker:8091')
    response = MagicMock()
    response.content = b'{}'
    response.json.return_value = {'enabled': True, 'models': {'codex-test': {'name': 'Codex Test'}}}
    service.codex_client = MagicMock()
    service.codex_client.get.return_value = response
    service.put_credential('team', 'fake-team-key')
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 200
    service.action(ID, 'start')
    root = service.settings.data_root / 'credentials' / 'instances' / ID
    policy = json.loads((root / 'opencode.json').read_bytes())
    credentials = json.loads((root / 'credentials.json').read_bytes())
    assert set(policy['provider']) == {'team'}
    assert policy['providers']['fleet-codex']['settings']['baseURL'] == 'http://coding-fleet-gateway:8080/fleet/models/codex/v1'
    assert policy['providers']['fleet-codex']['settings']['transport'] == 'http'
    proxy_key = credentials['providers']['fleet-codex']
    assert proxy_key == f"cfm_{ID}_{service.model_access(ID)['token']}"
    assert proxy_key not in json.dumps(policy)
    assert 'model_proxy_token' not in service.record(ID)
    before = (root / 'opencode.json').read_bytes()
    service.codex_client.get.side_effect = RequestException('unavailable')
    with pytest.raises(HTTPException):
        service.prepare_model_policy(ID)
    assert (root / 'opencode.json').read_bytes() == before


def test_codex_provider_name_is_reserved(setup):
    client, service, docker = setup
    assert client.put('/v1/credentials/fleet-codex', json={'key': 'not-the-proxy-key'}).status_code == 422
    with pytest.raises(HTTPException):
        service.validate_config({'provider': {'fleet-codex': {}}})


@pytest.mark.parametrize('env', [{'OPENCODE_CONFIG_CONTENT': '{}'}, {'HOME': '/x'}, {'PATH': '/x'}, {'TMPDIR': '/tmp'},
                                 {'PLATFORM_FOO': 'x'}, {'LD_PRELOAD': 'x'}, {'bad-key': 'x'},
                                 {'OPENAI_API_KEY': 'a' * 8193}])
def test_reserved_env(setup, env):
    client, *_ = setup
    assert client.put(f'/v1/instances/{ID}', json={'env': env}).status_code == 422


def test_lifecycle_desired_env_resources_and_stable_identity(setup):
    client, service, docker = setup
    spec = {'cpu': 1.5, 'memory_mb': 512, 'disk_gb': 3,
            'env': {'OPENAI_API_KEY': 'test-a', 'ANTHROPIC_API_KEY': 'test-b', 'OPENCODE_EXPERIMENTAL': '1'}}
    response = client.put(f'/v1/instances/{ID}', json=spec)
    assert response.status_code == 200, response.text
    password = response.json()['backend_password']
    assert len(password) >= 40
    container = service.container(ID)
    options = container.options
    assert options['environment']['OPENCHAMBER_UI_PASSWORD'] == password
    assert options['read_only'] and options['cap_drop'] == ['ALL']
    assert options['mem_limit'] == options['memswap_limit'] == 512 * 1024 ** 2
    assert options['cpu_period'] == 100000 and options['cpu_quota'] == 150000 and options['pids_limit'] == 512
    assert options['security_opt'] == ['no-new-privileges:true']
    assert options['shm_size'] == 67108864 and 'size=' in options['tmpfs']['/tmp']
    assert options['environment']['TMPDIR'] == '/run/opencode-tmp'
    assert {'exec', 'nosuid', 'nodev', 'uid=1000', 'gid=1000', 'mode=700', 'size=67108864'} <= set(options['tmpfs']['/run/opencode-tmp'].split(','))
    assert 'exec' not in options['tmpfs']['/tmp'].split(',')
    assert options['log_config']['Type'] == 'local'
    assert options['mounts'][1]['ReadOnly']
    assert 'ports' not in options
    assert client.post(f'/v1/instances/{ID}/start').json()['status'] == 'running'
    spec['env']['OPENAI_API_KEY'] = 'updated'
    assert client.put(f'/v1/instances/{ID}', json=spec).status_code == 200
    assert container.options['environment']['OPENAI_API_KEY'] == 'test-a'
    assert client.post(f'/v1/instances/{ID}/restart').status_code == 200
    assert service.container(ID) is container and container.calls[-2:] == ['stop', 'start']
    assert client.post(f'/v1/instances/{ID}/rebuild').status_code == 200
    rebuilt = service.container(ID)
    assert rebuilt is not container and rebuilt.options['environment']['OPENAI_API_KEY'] == 'updated'
    assert rebuilt.options['environment']['OPENCHAMBER_UI_PASSWORD'] == password
    assert client.post(f'/v1/instances/{ID}/stop').json()['status'] == 'stopped'
    project = service.load(ID)['project_id']
    marker = service.settings.data_root / 'users' / ID / 'personal-marker'
    marker.write_text('keep')
    assert client.delete(f'/v1/instances/{ID}').status_code == 200
    assert client.get(f'/v1/instances/{ID}').status_code == 404
    assert docker.volumes.get(f'coding-home-{ID}')
    assert client.put(f'/v1/instances/{ID}', json=spec).status_code == 200
    assert service.load(ID)['project_id'] == project
    assert service.load(ID)['backend_password'] == password and marker.read_text() == 'keep'


def test_atomic_state_persistence_and_process_lock(setup):
    client, service, docker = setup
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 200
    original = service.load(ID)
    with pytest.raises(ValueError, match='one controller'):
        Controller(service.settings, client=docker)
    service.state.close()
    restored = Controller(service.settings, client=docker)
    try:
        assert restored.load(ID) == original
        assert restored.state.file.stat().st_mode & 0o777 == 0o600
    finally:
        restored.state.close()


def test_failed_provisioning_preserves_data_and_cleans_network(setup, monkeypatch):
    client, service, docker = setup
    original = docker.containers.create

    def fail(*args, **kwargs):
        raise APIError('oops SECRET backend_password=secret')

    monkeypatch.setattr(docker.containers, 'create', fail)
    response = client.put(f'/v1/instances/{ID}', json={})
    assert response.status_code == 503 and 'SECRET' not in response.text
    assert not docker.networks.items
    assert docker.volumes.get(f'coding-home-{ID}')
    assert service.load(ID)['error']
    marker = service.settings.data_root / 'users' / ID / 'keep'
    marker.write_text('personal')
    monkeypatch.setattr(docker.containers, 'create', original)
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 200
    assert marker.read_text() == 'personal'


@pytest.mark.parametrize('resource,name', [('containers', 'coding-user-'), ('networks', 'coding-net-'), ('volumes', 'coding-home-')])
def test_never_modify_foreign_resources(setup, resource, name):
    client, service, docker = setup
    foreign = getattr(docker, resource).create(name=name + ID, labels={'owner': 'foreign'})
    response = client.put(f'/v1/instances/{ID}', json={})
    assert response.status_code == 409
    assert foreign.calls == []
    assert getattr(docker, resource).get(name + ID) is foreign


def test_foreign_home_preserved(setup):
    client, service, docker = setup
    root = service.settings.data_root / 'users' / ID
    root.mkdir()
    (root / 'data').write_text('existing personal data')
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 409
    assert (root / 'data').read_text() == 'existing personal data'
    assert not docker.networks.items


def test_stats_no_recursive_disk_scan(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    stats = client.get(f'/v1/instances/{ID}/stats').json()
    assert stats['cpu_percent'] == 50 and stats['memory_bytes'] == 1234
    assert stats['disk_used_bytes'] is None and stats['disk_enforced'] is False


def test_preflight_unavailable_before_provisioning(setup):
    client, service, docker = setup
    docker.ping.side_effect = APIError('daemon unavailable')
    assert client.get('/health').status_code == 200
    assert client.get('/v1/system').json()['ready'] is False
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 503
    assert service.state.data['instances'] == {} and f'coding-home-{ID}' not in docker.volumes.items


def test_release_validation_atomic_immutable_and_activate(setup):
    client, service, docker = setup
    payload = {'id': 'v1', 'config': {'model': 'test/model'}, 'rules': {'style': 'Be concise'},
               'skills': {'example': {'SKILL.md': '---\nname: example\ndescription: test\n---\nDo stuff', 'scripts/foo.sh': 'true'}}}
    assert client.post('/v1/releases', json=payload).status_code == 200
    assert client.post('/v1/releases', json={**payload, 'id': 'draft'}).status_code == 422
    assert client.post('/v1/releases', json=payload).status_code == 409
    assert client.post('/v1/releases/v1/activate').json() == {'current': 'v1'}
    assert client.get('/v1/releases').json()['current'] == 'v1'
    for path in ('../evil', '/evil', 'x//y', 'x/./y', 'a\\b', 'scripts/foo.sh/child'):
        invalid = copy.deepcopy(payload)
        invalid['id'] = 'v2'
        invalid['skills']['example'][path] = 'invalid'
        assert client.post('/v1/releases', json=invalid).status_code == 422
    invalid = copy.deepcopy(payload)
    invalid['id'] = 'v2'
    invalid['skills']['example']['SKILL.md'] = '---\nname: other\n---\n'
    assert client.post('/v1/releases', json=invalid).status_code == 422
    assert client.post('/v1/releases/missing/activate').status_code == 404
    assert service.current_release() == 'v1'
    assert json.loads((service.settings.data_root / 'releases/v1/release.json').read_text()) == payload


def test_draft_cas_initializes_from_active_and_release_readback(setup):
    client, *_ = setup
    release = {'id': 'v1', 'config': {'model': 'test/model'}, 'rules': {'style': 'one'}, 'skills': {}}
    assert client.post('/v1/releases', json=release).status_code == 200
    assert client.post('/v1/releases/v1/activate').status_code == 200
    assert client.get('/v1/releases/v1').json() == release
    draft = client.get('/v1/draft').json()
    assert draft == {'revision': 0, 'release': {**release, 'id': 'draft'}}
    changed = copy.deepcopy(draft)
    changed['release']['rules']['style'] = 'two'
    saved = client.put('/v1/draft', json=changed)
    assert saved.status_code == 200 and saved.json()['revision'] == 1
    assert client.put('/v1/draft', json=changed).status_code == 409
    assert client.get('/v1/releases/v1').json()['rules']['style'] == 'one'


def test_draft_publish_is_revision_guarded_exact_and_optionally_activates(setup):
    client, service, _ = setup
    draft = client.get('/v1/draft').json()
    draft['release']['config'] = {'model': 'test/draft'}
    draft['release']['rules'] = {'style': 'published snapshot'}
    saved = client.put('/v1/draft', json=draft).json()
    stale = client.post('/v1/draft/publish', json={'revision': draft['revision'], 'id': 'stale'})
    assert stale.status_code == 409
    assert not (service.settings.data_root / 'releases/stale').exists()
    published = client.post('/v1/draft/publish', json={'revision': saved['revision'], 'id': 'from-draft'})
    assert published.json() == {'id': 'from-draft'} and service.current_release() is None
    expected = copy.deepcopy(saved['release'])
    expected['id'] = 'from-draft'
    assert client.get('/v1/releases/from-draft').json() == expected
    activated = client.post('/v1/draft/publish', json={
        'revision': saved['revision'], 'id': 'active-draft', 'activate': True})
    assert activated.json() == {'id': 'active-draft', 'current': 'active-draft'}
    assert service.current_release() == 'active-draft'


def test_legacy_provider_api_keys_migrate_without_disclosure_or_overwrite(setup):
    client, service, _ = setup
    assert client.put('/v1/credentials/collision', json={'key': 'newer-key'}).status_code == 200
    legacy = {'id': 'legacy', 'config': {'provider': {
        'raw': {'options': {'apiKey': 'legacy-raw-secret', 'baseURL': 'http://127.0.0.1:9'}},
        'collision': {'options': {'apiKey': 'stale-secret'}},
        'env-ref': {'options': {'apiKey': '{env:TEAM_API_KEY}'}},
        'file-ref': {'options': {'apiKey': '{file:/home/openchamber/key}'}}
    }, 'command': {'generic': {'apiKey': 'ordinary-non-provider-field'}}}, 'rules': {}, 'skills': {}}
    directory = service.settings.data_root / 'releases/legacy'
    directory.mkdir()
    (directory / 'release.json').write_text(json.dumps(legacy))
    (service.settings.data_root / 'releases/current').write_text('legacy\n')
    response = client.get('/v1/releases/legacy')
    assert response.status_code == 200
    public = response.json()
    assert 'legacy-raw-secret' not in response.text and 'stale-secret' not in response.text
    assert 'apiKey' not in public['config']['provider']['raw']['options']
    assert public['config']['provider']['env-ref']['options']['apiKey'] == '{env:TEAM_API_KEY}'
    assert public['config']['provider']['file-ref']['options']['apiKey'] == '{file:/home/openchamber/key}'
    assert public['config']['command']['generic']['apiKey'] == 'ordinary-non-provider-field'
    draft = client.get('/v1/draft')
    assert draft.status_code == 200 and 'legacy-raw-secret' not in draft.text
    defaults = json.loads((service.settings.data_root / 'credentials/defaults.json').read_text())
    assert defaults['providers']['raw']['key'] == 'legacy-raw-secret'
    assert defaults['providers']['collision']['key'] == 'newer-key'
    assert 'env-ref' not in defaults['providers'] and 'file-ref' not in defaults['providers']
    assert client.post('/v1/releases/legacy/activate').status_code == 200
    assert json.loads((directory / 'release.json').read_text()) == legacy
    assert client.delete('/v1/credentials/raw').status_code == 200
    assert client.get('/v1/releases/legacy').status_code == 200
    assert 'raw' not in json.loads((service.settings.data_root / 'credentials/defaults.json').read_text())['providers']


def zip_bytes(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        for name, body, mode in entries:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(info, body)
    return base64.b64encode(output.getvalue()).decode()


def test_skill_import_directory_and_zip_preserve_name_unicode_binary_and_mode(setup):
    client, *_ = setup
    skill = '---\nname: native-name\ndescription: imported\n---\nUse it.\n'
    directory = client.post('/v1/skills/import', json={'format': 'directory', 'files': {
        'ignored-wrapper/SKILL.md': skill,
        'ignored-wrapper/docs/说明.txt': 'hello',
        'ignored-wrapper/bin/tool': {'base64': base64.b64encode(b'\x00\xff').decode(), 'mode': 493},
    }})
    assert directory.status_code == 200, directory.text
    assert directory.json()['name'] == 'native-name'
    assert directory.json()['files']['bin/tool']['mode'] == 493
    archive = zip_bytes([('wrap/SKILL.md', skill, 0o644), ('wrap/scripts/run.sh', b'#!/bin/sh\n', 0o755),
                         ('wrap/data.bin', b'\x00\xff', 0o644)])
    imported = client.post('/v1/skills/import', json={'format': 'zip', 'data': archive})
    assert imported.status_code == 200, imported.text
    body = imported.json()
    assert body['files']['scripts/run.sh']['mode'] == 493
    assert body['files']['data.bin'] == {'base64': 'AP8=', 'mode': 420}


def test_zip_import_normalizes_nfd_unicode_and_rejects_normalized_duplicates(setup):
    client, *_ = setup
    skill = b'---\nname: unicode\ndescription: unicode\n---\n'
    nfc = 'wrap/docs/caf\u00e9.txt'
    nfd = unicodedata.normalize('NFD', nfc)
    imported = client.post('/v1/skills/import', json={'format': 'zip', 'data': zip_bytes([
        ('wrap/SKILL.md', skill, 0o644), (nfd, b'ok', 0o644)])})
    assert imported.status_code == 200, imported.text
    assert 'docs/caf\u00e9.txt' in imported.json()['files']
    conflict = client.post('/v1/skills/import', json={'format': 'zip', 'data': zip_bytes([
        ('wrap/SKILL.md', skill, 0o644), (nfd, b'one', 0o644), (nfc, b'two', 0o644)])})
    assert conflict.status_code == 422


def test_skill_import_rejects_traversal_duplicates_links_and_limits(setup):
    client, *_ = setup
    skill = b'---\nname: bad\ndescription: bad\n---\n'
    for entries in [[('../SKILL.md', skill, 0o644)],
                    [('SKILL.md', skill, 0o644), ('SKILL.md', skill, 0o644)],
                    [('a/SKILL.md', skill, 0o644), ('b/SKILL.md', skill, 0o644)]]:
        assert client.post('/v1/skills/import', json={'format': 'zip', 'data': zip_bytes(entries)}).status_code == 422
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        info = zipfile.ZipInfo('SKILL.md')
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, '/etc/passwd')
    encoded = base64.b64encode(output.getvalue()).decode()
    assert client.post('/v1/skills/import', json={'format': 'zip', 'data': encoded}).status_code == 422
    huge = {'format': 'directory', 'files': {'SKILL.md': skill.decode(), 'large.bin': {
        'base64': base64.b64encode(b'x' * (4 * 1024 * 1024 + 1)).decode(), 'mode': 420}}}
    assert client.post('/v1/skills/import', json=huge).status_code == 422


def test_credentials_are_write_only_versioned(setup):
    client, service, _ = setup
    secret = 'fake-secret-never-echo'
    response = client.put('/v1/credentials/openai', json={'key': secret})
    assert response.status_code == 200 and secret not in response.text
    listed = client.get('/v1/credentials')
    assert listed.json()['revision'] == 1 and listed.json()['credentials'][0]['provider'] == 'openai'
    assert secret not in listed.text
    defaults = service.settings.data_root / 'credentials/defaults.json'
    assert defaults.stat().st_mode & 0o777 == 0o640
    assert json.loads(defaults.read_text())['providers']['openai']['key'] == secret
    assert client.delete('/v1/credentials/openai').json() == {'provider': 'openai', 'configured': False}
    assert client.get('/v1/credentials').json() == {'revision': 2, 'credentials': []}
    migrated = client.post('/v1/releases', json={'id': 'secret', 'config': {
        'provider': {'another': {'options': {'apiKey': secret}}}}})
    assert migrated.status_code == 200 and secret not in migrated.text
    assert 'apiKey' not in client.get('/v1/releases/secret').json()['config']['provider']['another']['options']


def test_request_limits_and_injection(setup):
    client, *_ = setup
    assert client.post('/v1/releases', content=b'x' * (32 * 1024 * 1024 + 1)).status_code == 413
    assert client.put(f'/v1/instances/{ID}', content=b'x' * (3 * 1024 * 1024 + 1)).status_code == 413
    for payload in ({'image': 'evil'}, {'mounts': []}, {'cpu': 0}, {'memory_mb': -1}, {'disk_gb': 0}):
        assert client.put(f'/v1/instances/{ID}', json=payload).status_code == 422
    assert client.put('/v1/instances/not-valid', json={}).status_code == 422


def test_lifecycle_serialized_per_instance(setup, monkeypatch):
    client, service, docker = setup
    service.put(ID, InstanceSpec())
    first_entered, release_first, second_entered = threading.Event(), threading.Event(), threading.Event()
    original = service.ensure_container

    def blocked(record):
        if not first_entered.is_set():
            first_entered.set()
            assert release_first.wait(5)
        else:
            second_entered.set()
        return original(record)

    monkeypatch.setattr(service, 'ensure_container', blocked)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(service.action, ID, 'start')
        assert first_entered.wait(5)
        second = pool.submit(service.action, ID, 'restart')
        assert not second_entered.wait(0.1)
        release_first.set()
        assert first.result()['status'] == second.result()['status'] == 'running'


def test_xfs_parsing_enforcement_and_readback(tmp_path, monkeypatch):
    settings = Settings(TOKEN, data_root=tmp_path, inode_limit=123)
    quota = XFSQuota(settings)
    quota.command = MagicMock(return_value='#10000  1024  0  2097152  00 [------]\n')
    assert quota.usage(10000) == (1048576, 2147483648)
    quota.command.return_value = 'garbage'
    with pytest.raises(QuotaError):
        quota.usage(10000)
    quota.preflight = MagicMock()
    quota.command.side_effect = ['Setting up project',
                                'Checking project 10000 (path test)...\nProcessed 1 (/dev/null and cmdline) paths for project 10000 with recursion depth infinite (-1).\n',
                                '', '#10000 4 0 2097152', '#10000 2 0 123']
    quota.provision({'project_id': 10000, 'disk_gb': 2}, tmp_path, True)
    commands = [call.args[0] for call in quota.command.call_args_list]
    assert any('bhard=2147483648' in command and 'ihard=123' in command for command in commands)


@pytest.mark.parametrize('fstype,options,state', [('btrfs', 'rw', ''), ('xfs', 'rw,pqnoenforce', ''),
                                                ('xfs', 'rw,prjquota', 'Accounting: ON\nEnforcement: OFF')])
def test_xfs_fail_closed(tmp_path, fstype, options, state):
    quota = XFSQuota(Settings(TOKEN, data_root=tmp_path))
    quota.run = MagicMock(return_value=json.dumps({'filesystems': [{'fstype': fstype, 'options': options}]}))
    quota.command = MagicMock(return_value=state)
    with pytest.raises(QuotaError):
        quota.preflight()


def test_xfs_zero_exit_stderr_is_failure(tmp_path, monkeypatch):
    import subprocess
    quota = XFSQuota(Settings(TOKEN, data_root=tmp_path))
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, '', 'permission denied'))
    with pytest.raises(QuotaError):
        quota.run(['xfs_quota'])


def test_xfs_service_fail_closed_and_report_real_counters(setup, monkeypatch):
    client, service, docker = setup
    service.settings = replace(service.settings, quota_mode='xfs', source_credential_volume='')
    self_container = docker.containers.create(name='coding-fleet-controller')
    root = str(service.settings.data_root)
    self_container.attrs['Mounts'] = [{'Type': 'bind', 'Source': root, 'Destination': root, 'RW': True}]
    quota = MagicMock(spec=XFSQuota)
    service.quota = quota
    quota.preflight.side_effect = QuotaError('Enforcement OFF')
    assert client.get('/v1/system').json()['quota_enforced'] is False
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 503
    assert not (service.settings.data_root / 'users' / ID).exists()
    assert not quota.provision.called and f'coding-home-{ID}' not in docker.volumes.items
    quota.preflight.side_effect = None
    monkeypatch.setattr('controller.service.os.chown', lambda *args: None)
    assert client.put(f'/v1/instances/{ID}', json={'disk_gb': 2}).status_code == 200
    record, user_root = quota.provision.call_args.args
    assert record['project_id'] > 0 and user_root.name == ID
    assert quota.provision.call_args.kwargs == {'initialize': True}
    assert service.container(ID).options['mounts'][0]['Type'] == 'bind'
    quota.usage.return_value = (987654, 2147483648)
    stats = client.get(f'/v1/instances/{ID}/stats').json()
    assert stats['disk_used_bytes'] == 987654 and stats['disk_limit_bytes'] == 2147483648 and stats['disk_enforced'] is True
    assert client.put(f'/v1/instances/{ID}', json={'disk_gb': 3}).status_code == 200
    assert quota.provision.call_args.kwargs == {'initialize': False}
    quota.preflight.side_effect = QuotaError('Enforcement OFF')
    assert client.get(f'/v1/instances/{ID}/stats').json()['disk_enforced'] is False
    assert client.post(f'/v1/instances/{ID}/start').status_code == 503
    assert client.post(f'/v1/instances/{ID}/stop').status_code == 200


def test_required_controller_shared_mount_verified(setup):
    client, service, docker = setup
    service.settings = replace(service.settings, source_release_volume='shared-releases')
    docker.volumes.create(name='shared-releases')
    controller = docker.containers.create(name='coding-fleet-controller')
    assert client.get('/v1/system').json()['ready'] is False
    controller.attrs['Mounts'] = [
        {'Type': 'volume', 'Name': 'shared-releases', 'RW': True,
         'Destination': str(service.settings.data_root / 'releases')},
        {'Type': 'volume', 'Name': 'shared-credentials', 'RW': True,
         'Destination': str(service.settings.data_root / 'credentials')}]
    assert client.get('/v1/system').json()['ready'] is True


def test_missing_initialized_home_is_not_silently_recreated(setup):
    client, service, docker = setup
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 200
    assert client.delete(f'/v1/instances/{ID}').status_code == 200
    docker.volumes.get(f'coding-home-{ID}').remove()
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 409
    assert f'coding-home-{ID}' not in docker.volumes.items


def test_runtime_config_and_yaml_compatibility(setup):
    client, service, docker = setup
    assert client.post('/v1/releases', json={'id': 'invalid', 'config': {'model': 42}}).status_code == 422
    assert not (service.settings.data_root / 'releases/invalid').exists()
    for body in ('---\nname: example\nname: other\n---\n',
                 '---\nname: example\ndescription: 42\n---\n',
                 '---\nname: &alias example\ndescription: *alias\n---\n'):
        assert client.post('/v1/releases', json={'id': 'invalid', 'skills': {'example': {'SKILL.md': body}}}).status_code == 422
    assert client.post('/v1/releases', json={'id': 'invalid', 'config': {'provider': {'__proto__': {}}}}).status_code == 422


def test_runtime_schema_errors_are_bounded_located_and_never_echo_values(setup):
    client, service, docker = setup
    schema = {'type': 'object', 'properties': {'provider': {'type': 'object', 'additionalProperties': {
        'type': 'object', 'properties': {'known': {'type': 'string'}}, 'additionalProperties': False
    }}}, 'additionalProperties': False}
    service.config_validators[docker.images.get().id] = Draft202012Validator(schema)
    secret = 'old-secret-scalar-value'
    providers = {f'team-{index}': {'unknownField': secret} for index in range(12)}
    response = client.post('/v1/releases', json={'id': 'diagnostic', 'config': {'provider': providers}})
    assert response.status_code == 422
    detail = response.json()['detail']
    assert 1 <= len(detail) <= 8
    assert all(item['loc'][:3] == ['body', 'config', 'provider'] for item in detail)
    assert all(item['msg'] == 'Unknown field is not supported' for item in detail)
    assert all(item['type'] == 'value_error' for item in detail)
    assert secret not in response.text and 'unknownField' not in response.text


def test_unexpected_errors_do_not_log_secret_tracebacks(setup, monkeypatch, caplog):
    client, service, docker = setup
    def fail():
        raise RuntimeError('secret-that-must-not-be-logged')
    monkeypatch.setattr(service, 'list_instances', fail)
    response = client.get('/v1/instances')
    assert response.status_code == 500
    assert 'secret-that-must-not-be-logged' not in response.text + caplog.text
    assert 'RuntimeError' in caplog.text


def test_delete_with_gateway_already_removed(setup):
    client, service, docker = setup
    assert client.put(f'/v1/instances/{ID}', json={}).status_code == 200
    docker.containers.get(service.settings.gateway).remove()
    assert client.delete(f'/v1/instances/{ID}').status_code == 200
    assert not docker.networks.items
    assert docker.volumes.get(f'coding-home-{ID}')


def test_omitted_env_survives_quota_update_and_rebuild(setup):
    client, service, docker = setup
    assert client.put(f'/v1/instances/{ID}', json={'env': {'OPENAI_API_KEY': 'keep-key'}}).status_code == 200
    response = client.put(f'/v1/instances/{ID}', json={'cpu': 3, 'memory_mb': 4096, 'disk_gb': 25})
    assert response.status_code == 200 and response.json()['env'] == {'OPENAI_API_KEY': 'keep-key'}
    assert client.post(f'/v1/instances/{ID}/rebuild').status_code == 200
    assert service.container(ID).options['environment']['OPENAI_API_KEY'] == 'keep-key'
    assert client.put(f'/v1/instances/{ID}', json={'env': {}}).json()['env'] == {}
    assert client.post(f'/v1/instances/{ID}/rebuild').status_code == 200
    assert 'OPENAI_API_KEY' not in service.container(ID).options['environment']
    assert client.put('/v1/instances/' + 'b' * 32, json={}).json()['env'] == {}
    assert client.put(f'/v1/instances/{ID}', json={'env': None}).status_code == 422


def test_record_reconnects_recreated_gateway_with_bounded_cache(setup, monkeypatch):
    client, service, docker = setup
    clock = [100.0]
    monkeypatch.setattr('controller.service.time.monotonic', lambda: clock[0])
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    network = docker.networks.get(f'coding-net-{ID}')
    old_gateway = docker.containers.get(service.settings.gateway)
    old_gateway.remove()
    gateway = docker.containers.create(name=service.settings.gateway)
    gateway.id = 'replacement-container-id'
    network.attrs['Containers'].clear()  # Docker removes the old endpoint with its container.
    lookup = MagicMock(wraps=docker.containers.get)
    monkeypatch.setattr(docker.containers, 'get', lookup)
    clock[0] += 6
    with ThreadPoolExecutor(4) as pool:
        records = list(pool.map(lambda _: service.record(ID), range(12)))
    assert all(record['status'] == 'running' for record in records)
    assert gateway.id in network.attrs['Containers']
    assert sum(call.args == (service.settings.gateway,) for call in lookup.call_args_list) == 1
    assert service.container(ID).calls == ['start']  # No user lifecycle action was needed.
    network.attrs['Containers'].clear()
    clock[0] += 6
    assert service.record(ID)['status'] == 'running'
    assert gateway.id in network.attrs['Containers']


def test_startup_reconciliation_preserves_stops_and_foreign_resources(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    network = docker.networks.get(f'coding-net-{ID}')
    network.attrs['Containers'].clear()
    service.gateway_connections.clear()
    container = service.container(ID)
    container.options['restart_policy'] = {'Name': 'no'}
    service.reconcile_all()
    assert docker.containers.get(service.settings.gateway).id in network.attrs['Containers']
    assert container.options['restart_policy'] == {'Name': 'unless-stopped'}
    client.post(f'/v1/instances/{ID}/stop')
    service.reconcile_all()
    assert container.status == 'exited' and container.calls[-1] == 'stop'
    container.attrs['Labels'] = {'owner': 'foreign'}
    container.attrs['Config']['Labels'] = {'owner': 'foreign'}
    container.options['restart_policy'] = {'Name': 'no'}
    service.reconcile_all()
    assert container.options['restart_policy'] == {'Name': 'no'}


def test_record_never_attaches_gateway_to_foreign_network(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    service.gateway_connections.clear()
    foreign = docker.networks.create(name=f'coding-net-{ID}', labels={'owner': 'foreign'})
    assert client.get(f'/v1/instances/{ID}').status_code == 409
    assert not foreign.attrs['Containers']


def state_archive(data, kind=tarfile.REGTYPE):
    content = json.dumps(data).encode()
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w') as tar:
        member = tarfile.TarInfo('state.json')
        member.type = kind
        member.size = len(content) if kind == tarfile.REGTYPE else 0
        member.linkname = '/etc/private.json' if kind != tarfile.REGTYPE else ''
        tar.addfile(member, io.BytesIO(content) if kind == tarfile.REGTYPE else None)
    return iter([output.getvalue()]), {'size': len(content), 'mode': 0o600, 'linkTarget': ''}


def test_actual_release_only_is_returned_cached_and_invalidated(setup, monkeypatch):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    service.release_cache.clear()
    clock = [100.0]
    monkeypatch.setattr('controller.service.time.monotonic', lambda: clock[0])
    docker.api.get_archive.side_effect = lambda *args, **kwargs: state_archive(
        {'release': 'actual-v1', 'config': {'apiKey': 'PRIVATE-STATE-SECRET'}})
    docker.api.get_archive.reset_mock()
    response = client.get(f'/v1/instances/{ID}')
    assert response.json()['applied_release'] == 'actual-v1'
    assert 'PRIVATE-STATE-SECRET' not in response.text
    assert client.get(f'/v1/instances/{ID}').json()['applied_release'] == 'actual-v1'
    assert docker.api.get_archive.call_count == 1
    docker.api.get_archive.side_effect = lambda *args, **kwargs: state_archive({'applied_release': 'actual-v2'})
    assert client.post(f'/v1/instances/{ID}/restart').json()['applied_release'] == 'actual-v2'
    service.container(ID).attrs['State'] = {'StartedAt': 'new-daemon-start-time'}
    docker.api.get_archive.side_effect = lambda *args, **kwargs: state_archive({'release': 'after-host-reboot'})
    assert client.get(f'/v1/instances/{ID}').json()['applied_release'] == 'after-host-reboot'
    clock[0] += 6
    docker.api.get_archive.side_effect = NotFound('missing personal state')
    assert client.get(f'/v1/instances/{ID}').json()['applied_release'] is None


@pytest.mark.parametrize('data,kind', [({'release': '../../private'}, tarfile.REGTYPE),
                                     ({'release': {'secret': 'hidden'}}, tarfile.REGTYPE),
                                     ({'release': 'safe'}, tarfile.SYMTYPE),
                                     ({'release': 'safe'}, tarfile.LNKTYPE)])
def test_state_archive_invalid_values_and_links_are_not_exposed(setup, data, kind):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    service.release_cache.clear()
    docker.api.get_archive.side_effect = lambda *args, **kwargs: state_archive(data, kind)
    assert client.get(f'/v1/instances/{ID}').json()['applied_release'] is None


def test_oversized_state_is_rejected_before_streaming(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    service.release_cache.clear()
    stream = MagicMock()
    docker.api.get_archive.return_value = (stream, {'size': 4 * 1024 ** 2 + 1})
    assert client.get(f'/v1/instances/{ID}').json()['applied_release'] is None
    stream.__iter__.assert_not_called()
    stream.close.assert_called_once()


@pytest.mark.parametrize('exit_code,expect_error', [(1, True), (127, True), (0, False), (143, False)])
def test_runtime_startup_failure_is_actionable_and_scrubbed(setup, exit_code, expect_error):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    container = service.container(ID)
    container.status = 'exited'
    container.attrs['State'] = {'ExitCode': exit_code, 'Error': 'secret-in-daemon-error',
                                'Health': {'Status': 'starting', 'Log': [{'Output': 'secret-in-log'}]}}
    response = client.get(f'/v1/instances/{ID}')
    assert ('error' in response.json()) == expect_error
    if expect_error:
        assert response.json()['status'] == 'error' and 'configuration' in response.json()['error']
    assert 'secret-in-' not in response.text


def test_runtime_health_and_oom_errors_are_sanitized(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    container = service.container(ID)
    container.attrs['State'] = {'Health': {'Status': 'unhealthy', 'Log': [{'Output': 'credential'}]}}
    assert 'health check failed' in client.get(f'/v1/instances/{ID}').json()['error']
    container.status = 'exited'
    container.attrs['State'] = {'OOMKilled': True}
    assert 'memory limit' in client.get(f'/v1/instances/{ID}').json()['error']


@pytest.mark.parametrize('health,expected_status', [('healthy', 'running'), ('unhealthy', 'error')])
def test_running_instance_with_oom_flag_uses_current_health(setup, health, expected_status):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    container = service.container(ID)
    container.attrs['State'] = {'OOMKilled': True, 'ExitCode': 0, 'Health': {'Status': health}}

    response = client.get(f'/v1/instances/{ID}')
    assert response.status_code == 200
    assert response.json()['status'] == expected_status
    if health == 'healthy':
        assert 'error' not in response.json()
    else:
        assert 'health check failed' in response.json()['error']


def test_new_controller_startup_reconciles_existing_running_instance(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    gateway = docker.containers.get(service.settings.gateway)
    gateway.remove()
    replacement = docker.containers.create(name=service.settings.gateway)
    replacement.id = 'new-gateway-after-controller-restart'
    network = docker.networks.get(f'coding-net-{ID}')
    network.attrs['Containers'].clear()
    service.state.close()
    restored = Controller(service.settings, client=docker)
    complete = threading.Event()
    original = restored.reconcile_all

    def reconcile():
        try:
            original()
        finally:
            complete.set()

    restored.reconcile_all = reconcile
    with TestClient(create_app(service.settings, restored)) as restarted:
        assert restarted.get('/health').status_code == 200
        assert complete.wait(5)
        assert replacement.id in network.attrs['Containers']
        assert restored.container(ID).calls == ['start']


def test_intentional_stop_does_not_mask_a_later_failed_run(setup):
    client, service, docker = setup
    client.put(f'/v1/instances/{ID}', json={})
    client.post(f'/v1/instances/{ID}/start')
    container = service.container(ID)
    container.attrs['State'] = {'ExitCode': 137, 'StartedAt': 'first-start', 'FinishedAt': 'first-finish',
                                'Health': {'Status': 'unhealthy'}}
    assert client.post(f'/v1/instances/{ID}/stop').json()['status'] == 'stopped'
    assert client.get(f'/v1/instances/{ID}').json()['status'] == 'stopped'
    container.attrs['State'].update(StartedAt='later-start', FinishedAt='later-finish')
    assert client.get(f'/v1/instances/{ID}').json()['status'] == 'error'
