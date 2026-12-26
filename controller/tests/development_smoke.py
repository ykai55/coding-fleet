"""Run only in a disposable controller test container with its own data/release volumes.

Uses a disposable replaceable gateway endpoint. No host filesystem/quota writes.
"""
import json
import os
import secrets
import time
from dataclasses import replace

import docker
import httpx
from requests.exceptions import RequestException
from fastapi.testclient import TestClient
from fastapi.responses import JSONResponse

from controller.app import create_app
from controller.config import Settings


def main():
    settings = Settings.from_env()
    assert settings.quota_mode == 'development' and settings.source_release_volume and settings.source_credential_volume
    instance_id = secrets.token_hex(16)
    docker_client = docker.DockerClient(version='1.45', timeout=30)
    runner = docker_client.containers.get(settings.controller_container)
    settings = replace(settings, gateway=f'void-controller-gateway-{instance_id}')

    def create_gateway():
        return docker_client.containers.run(
            runner.attrs['Config']['Image'], name=settings.gateway, detach=True,
            entrypoint=['python', '-c'], command=['import time; time.sleep(600)'],
            network=list(runner.attrs['NetworkSettings']['Networks'])[0],
            user='1000:1000', read_only=True, cap_drop=['ALL'], security_opt=['no-new-privileges:true'],
            mem_limit=128 * 1024 ** 2, memswap_limit=128 * 1024 ** 2, pids_limit=32,
            labels={'io.coding-fleet.test': instance_id})

    gateway = create_gateway()
    app = create_app(settings)
    service = app.state.controller
    @app.exception_handler(docker.errors.DockerException)
    @app.exception_handler(RequestException)
    @app.exception_handler(OSError)
    async def debug_disposable_error(request, exc):
        message = str(exc)
        for record in service.state.data['instances'].values():
            for secret in [record['backend_password'], *record['env'].values()]:
                if secret:
                    message = message.replace(secret, '[REDACTED]')
        print('DISPOSABLE DOCKER ERROR: ' + message, flush=True)
        return JSONResponse({'detail': 'Disposable Docker smoke failed'}, 503)
    owner = service.state.data['owner']
    print(f'SMOKE instance={instance_id} owner={owner}', flush=True)

    with TestClient(app) as client:
        client.headers['Authorization'] = f'Bearer {settings.token}'

        def call(method, path, **kwargs):
            response = client.request(method, path, **kwargs)
            assert response.is_success, (method, path, response.status_code, response.text)
            return response.json()

        base = f'/v1/instances/{instance_id}'

        def ready():
            deadline = time.monotonic() + 150
            container = service.container(instance_id)
            while time.monotonic() < deadline:
                container.reload()
                if container.status != 'running':
                    logs = container.logs(tail=40).decode(errors='replace')
                    record = service.load(instance_id)
                    for secret in [record['backend_password'], *record['env'].values()]:
                        if secret:
                            logs = logs.replace(secret, '[REDACTED]')
                    print(logs, flush=True)
                    raise AssertionError('Runtime exited during startup')
                if container.attrs.get('State', {}).get('Health', {}).get('Status') == 'healthy':
                    return container
                time.sleep(2)
            raise AssertionError('Runtime health deadline exceeded')

        def runtime_json(container, expression):
            result = container.exec_run(['node', '-e', expression], user='1000:1000',
                                        environment={'NODE_NO_WARNINGS': '1'})
            assert result.exit_code == 0, 'Runtime assertion command failed'
            return json.loads(result.output)

        try:
            assert call('GET', '/v1/system')['quota_enforced'] is False
            invalid = client.post('/v1/releases', json={'id': 'invalid', 'config': {'model': 42}})
            assert invalid.status_code == 422
            for release_id in ('smoke-v1', 'smoke-v2'):
                if any(item['id'] == release_id for item in call('GET', '/v1/releases')['releases']):
                    continue
                call('POST', '/v1/releases', json={'id': release_id, 'config': {},
                                                  'rules': {'smoke-rule': release_id}, 'skills': {}})
            call('POST', '/v1/releases/smoke-v1/activate')
            call('PUT', '/v1/credentials/smoke-provider', json={'key': 'disposable-platform-auth'})
            assert 'disposable-platform-auth' not in json.dumps(call('GET', '/v1/credentials'))
            result = call('PUT', base, json={'cpu': 1, 'memory_mb': 1024, 'disk_gb': 2, 'env': {'OPENAI_API_KEY': 'disposable-no-model-call'}})
            password = result['backend_password']
            call('POST', base + '/start')
            container = ready()
            config = container.attrs['HostConfig']
            assert config['ReadonlyRootfs'] and config['Memory'] == config['MemorySwap'] == 1073741824
            assert config['CpuPeriod'] == 100000 and config['CpuQuota'] == 100000 and config['PidsLimit'] == 512
            assert config['LogConfig']['Type'] == 'local' and config['ShmSize'] == 67108864
            assert config['RestartPolicy']['Name'] == 'unless-stopped'
            assert config['CapDrop'] == ['ALL'] and not container.attrs['NetworkSettings']['Ports'].get('3000/tcp')
            mounts = {mount['Destination']: mount for mount in container.attrs['Mounts']}
            assert mounts['/home/openchamber']['Type'] == 'volume'
            assert mounts['/platform/releases']['Name'] == settings.source_release_volume
            assert mounts['/platform/releases']['RW'] is False
            assert mounts['/platform/credentials']['Name'] == settings.source_credential_volume
            assert mounts['/platform/credentials']['RW'] is False
            # OpenCode 2.2 keeps platform credentials in its native credential
            # table; it no longer mirrors them into the legacy auth.json.
            native_auth = runtime_json(container, "const {DatabaseSync}=require('node:sqlite');const db=new DatabaseSync('/home/openchamber/.local/share/opencode/opencode.db',{readOnly:true});console.log(JSON.stringify(db.prepare(\"SELECT integration_id, connector_id, active FROM credential WHERE active=1\").all()))")
            assert any(row.get('integration_id') == 'coding-fleet.smoke-provider'
                       or row.get('connector_id') == 'coding-fleet.smoke-provider' for row in native_auth), native_auth
            assert runtime_json(container, "const fs=require('fs');fs.writeFileSync('/home/openchamber/smoke-personal','keep');console.log(JSON.stringify({uid:process.getuid(),state:JSON.parse(fs.readFileSync('/home/openchamber/.config/coding-fleet/state.json'))}))")['uid'] == 1000
            url = result['backend_url']
            def gateway_probe():
                probe = gateway.exec_run(['python', '-c',
                    "import httpx,os,sys; c=httpx.Client(base_url=sys.argv[1],timeout=15,trust_env=False); "
                    "assert c.get('/api/session').status_code==401; "
                    "assert c.post('/auth/session',json={'password':os.environ['SMOKE_PASSWORD']}).status_code==200; "
                    "assert c.get('/auth/session').status_code==200; print('GATEWAY_AUTH_PASS')", url],
                    environment={'SMOKE_PASSWORD': password}, user='1000:1000')
                assert probe.exit_code == 0, 'Gateway DNS/password probe failed'

            gateway_probe()
            assert call('GET', base)['applied_release'] == 'smoke-v1'
            backend_id = container.id
            old_gateway_id = gateway.id
            gateway.remove(force=True)
            gateway = create_gateway()
            assert gateway.id != old_gateway_id
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                call('GET', base)  # Proxy access is enough; no instance lifecycle action.
                network = docker_client.networks.get(f'coding-net-{instance_id}')
                if gateway.id in network.attrs.get('Containers', {}):
                    break
                time.sleep(1)
            else:
                raise AssertionError('Recreated gateway was not automatically attached')
            gateway_probe()
            assert service.container(instance_id).id == backend_id
            print('PASS: gateway replacement automatically reconciled by record GET; backend unchanged', flush=True)
            before = runtime_json(container, "console.log(require('fs').readFileSync('/home/openchamber/.config/coding-fleet/state.json','utf8'))")
            assert 'smoke-v1' in json.dumps(before)
            call('POST', '/v1/releases/smoke-v2/activate')
            assert call('GET', base)['applied_release'] == 'smoke-v1'
            unchanged = runtime_json(container, "console.log(require('fs').readFileSync('/home/openchamber/.config/coding-fleet/state.json','utf8'))")
            assert before == unchanged
            old_container_id = container.id
            call('POST', base + '/restart')
            container = ready()
            assert container.id == old_container_id
            after = runtime_json(container, "console.log(require('fs').readFileSync('/home/openchamber/.config/coding-fleet/state.json','utf8'))")
            assert 'smoke-v2' in json.dumps(after)
            assert call('GET', base)['applied_release'] == 'smoke-v2'
            call('PUT', base, json={'cpu': 1, 'memory_mb': 1024, 'disk_gb': 2, 'env': {'OPENAI_API_KEY': 'updated-disposable'}})
            assert call('PUT', base, json={'cpu': 1, 'memory_mb': 1024, 'disk_gb': 3})['env'] == {'OPENAI_API_KEY': 'updated-disposable'}
            call('POST', base + '/rebuild')
            container = ready()
            assert container.id != old_container_id
            assert runtime_json(container, "const fs=require('fs');console.log(JSON.stringify({marker:fs.readFileSync('/home/openchamber/smoke-personal','utf8'),env:process.env.OPENAI_API_KEY}))") == {'marker': 'keep', 'env': 'updated-disposable'}
            assert call('GET', base)['backend_password'] == password
            stats = call('GET', base + '/stats')
            assert stats['disk_enforced'] is False and stats['disk_used_bytes'] is None
            assert stats['memory_bytes'] > 0
            call('POST', base + '/stop')
            stopped = call('GET', base)
            assert stopped['status'] == 'stopped', {'status': stopped['status'], 'error': stopped.get('error')}
            call('DELETE', base)
            assert docker_client.volumes.get(f'coding-home-{instance_id}')
            print('PASS: real runtime auth, named home/release volumes, release adoption on restart, rebuild/env/data preservation, resources, stats, stop/delete', flush=True)
        finally:
            # Delete only resources matching both this controller and this exact random ID.
            try:
                service.delete(instance_id)
            except Exception:
                print('Lifecycle cleanup unavailable; falling back to exact owned resource cleanup', flush=True)
            labels = service.labels(instance_id)
            for container in docker_client.containers.list(all=True, filters={'label': [f'{key}={value}' for key, value in labels.items()]}):
                container.remove(force=True)
            volume = None
            try:
                volume = docker_client.volumes.get(f'coding-home-{instance_id}')
            except docker.errors.NotFound:
                pass
            if volume:
                assert all(volume.attrs['Labels'].get(key) == value for key, value in labels.items())
                volume.remove()
            service.remove_network(instance_id)
            gateway.remove(force=True)
            print('CLEANUP: disposable instance container/network/home volume removed', flush=True)
    docker_client.close()


if __name__ == '__main__':
    main()
