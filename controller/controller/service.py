import copy
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.types import LogConfig, Mount
from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from requests.exceptions import RequestException

from .quota import QuotaError, XFSQuota
from .models import RELEASE_ID
from .storage import State, atomic_write, sync_directory


class Controller:
    def __init__(self, settings, client=None, quota=None):
        self.settings = settings
        self.state = State(settings)
        # Fixed API version avoids contacting Docker during health/startup.
        self.docker = client or docker.DockerClient(base_url=os.environ.get('DOCKER_HOST', 'unix:///var/run/docker.sock'),
                                                   version='1.45', timeout=settings.docker_timeout)
        self.quota = quota or XFSQuota(settings)
        self.release_lock = threading.RLock()
        self.config_validators = {}
        self.read_docker = client or docker.DockerClient(
            base_url=os.environ.get('DOCKER_HOST', 'unix:///var/run/docker.sock'), version='1.45', timeout=5)
        self.gateway_lock = threading.Lock()
        self.gateway_cache = None
        self.gateway_connections = {}
        self.release_cache = {}
        self.closing = threading.Event()

    def close(self):
        self.closing.set()
        if self.read_docker is not self.docker:
            self.read_docker.close()
        self.docker.close()
        self.state.close()

    def labels(self, instance_id):
        return {'io.coding-fleet.project': 'coding-fleet',
                'io.coding-fleet.controller': self.state.data['owner'],
                'io.coding-fleet.instance': instance_id}

    def owned(self, obj, instance_id):
        labels = obj.attrs.get('Labels') or obj.attrs.get('Config', {}).get('Labels') or {}
        if any(labels.get(k) != v for k, v in self.labels(instance_id).items()):
            raise HTTPException(409, 'Resource name occupied by a foreign Docker resource; manual reconciliation required')
        return obj

    def get_resource(self, collection, name, instance_id):
        try:
            return self.owned(collection.get(name), instance_id)
        except NotFound:
            return None

    def container(self, instance_id):
        return self.get_resource(self.docker.containers, f'coding-user-{instance_id}', instance_id)

    def system(self):
        errors = []
        quota_enforced = False
        if self.settings.quota_mode == 'xfs':
            try:
                self.quota.preflight()
                quota_enforced = True
            except QuotaError as exc:
                errors.append(str(exc))
            except (OSError, ValueError, KeyError):
                errors.append('Unable to verify XFS; verify xfsprogs, mounts and quota permissions')
        try:
            self.docker.ping()
            self.docker.images.get(self.settings.image)
            self.docker.containers.get(self.settings.gateway)
            if self.settings.source_release_volume:
                self.docker.volumes.get(self.settings.source_release_volume)
        except Exception:
            errors.append('Docker, configured runtime image, gateway or shared release volume unavailable; pre-create them')
        if self.settings.quota_mode == 'xfs' or self.settings.source_release_volume:
            try:
                controller = self.docker.containers.get(self.settings.controller_container)
                mounts = controller.attrs.get('Mounts', [])
                if self.settings.quota_mode == 'xfs':
                    valid = any(mount.get('Type') == 'bind' and mount.get('RW')
                                and mount.get('Source') == mount.get('Destination') == str(self.settings.data_root)
                                for mount in mounts)
                    if not valid:
                        errors.append('DATA_ROOT requires an RW bind at the SAME absolute host/controller path')
                else:
                    valid = any(mount.get('Type') == 'volume' and mount.get('RW')
                                and mount.get('Name') == self.settings.source_release_volume
                                and mount.get('Destination') == str(self.settings.data_root / 'releases')
                                for mount in mounts)
                    if not valid:
                        errors.append('Mount SOURCE_RELEASE_VOLUME RW at DATA_ROOT/releases inside controller')
            except Exception:
                errors.append('Cannot inspect controller storage mounts; set CONTROLLER_CONTAINER to its Docker name/ID')
        return {'quota_mode': self.settings.quota_mode, 'quota_enforced': quota_enforced,
                'ready': not errors, 'errors': errors, 'image': self.settings.image,
                'data_root': str(self.settings.data_root)}

    def preflight(self):
        result = self.system()
        if not result['ready']:
            raise HTTPException(503, '; '.join(result['errors']))

    def load(self, instance_id, include_deleted=False):
        with self.state.lock:
            record = self.state.data['instances'].get(instance_id)
            if record is None or (record.get('deleted') and not include_deleted):
                raise HTTPException(404, 'Instance not found')
            return copy.deepcopy(record)

    def save(self, record):
        with self.state.lock:
            self.state.data['instances'][record['id']] = copy.deepcopy(record)
            self.state.save()

    def record(self, instance_id):
        with self.state.instance_lock(instance_id):
            record = self.load(instance_id)
            container = self.container(instance_id)
            status = 'missing' if container is None else ('running' if container.status == 'running' else 'stopped')
            error = record.get('error')
            if container:
                state = container.attrs.get('State', {})
                exit_code = state.get('ExitCode', 0)
                stopped_run = {'id': container.id, 'started_at': state.get('StartedAt'), 'finished_at': state.get('FinishedAt')}
                intentionally_stopped = container.status == 'exited' and record.get('stopped_run') == stopped_run
                if state.get('OOMKilled') and not intentionally_stopped:
                    error = error or 'Runtime exceeded its memory limit; increase memory or reduce workload, then restart'
                elif (not intentionally_stopped and container.status in {'exited', 'dead', 'restarting'}
                      and isinstance(exit_code, int) and exit_code not in {0, 143}):
                    error = error or f'Runtime exited with code {exit_code}; check personal configuration and home permissions, then restart or rebuild'
                elif container.status == 'running' and state.get('Health', {}).get('Status') == 'unhealthy':
                    error = error or 'Runtime health check failed; check configuration and available resources, then restart or rebuild'
                if container.status == 'running':
                    try:
                        self.reconcile_gateway(instance_id)
                    except HTTPException as exc:
                        if exc.status_code == 409:
                            raise
                        error = error or 'Gateway network unavailable; automatic reconciliation will retry on the next record request'
                    except (DockerException, RequestException, OSError):
                        error = error or 'Gateway network unavailable; automatic reconciliation will retry on the next record request'
            result = {key: record[key] for key in ('id', 'cpu', 'memory_mb', 'disk_gb', 'env', 'backend_password')}
            result.update(status='error' if error else status,
                          backend_url=f'http://coding-user-{instance_id}:3000',
                          image=container.attrs.get('Config', {}).get('Image', self.settings.image) if container else self.settings.image,
                          applied_release=self.applied_release(instance_id, container) if container else None)
            if error:
                result['error'] = error
            return result

    def applied_release(self, instance_id, container):
        # Parent `current` is resolved by Docker inside the container's namespace.
        # Bypass the final state.json alias; only accept a regular file in the tar.
        state = container.attrs.get('State', {})
        key = (container.id, state.get('StartedAt'), container.status)
        cached = self.release_cache.get(instance_id)
        if cached and cached[0] == key and time.monotonic() < cached[1]:
            return cached[2]
        release = None
        chunks = None
        try:
            chunks, metadata = self.read_docker.api.get_archive(
                container.id, '/home/openchamber/.config/coding-fleet/current/state.json', chunk_size=8192)
            if (metadata.get('linkTarget') or metadata.get('mode', 0) & (1 << 31)
                    or not 0 < metadata.get('size', 0) <= 4 * 1024 ** 2):
                raise ValueError('Not a bounded regular state file')
            archive = bytearray()
            deadline = time.monotonic() + 5
            for chunk in chunks:
                archive.extend(chunk)
                if len(archive) > 4 * 1024 ** 2 + 65536 or time.monotonic() > deadline:
                    raise ValueError('State archive exceeds limit')
            with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as tar:
                members = tar.getmembers()
                if len(members) != 1 or members[0].name != 'state.json' or not members[0].isfile():
                    raise ValueError('Unexpected state archive member')
                member = members[0]
                if not 0 < member.size <= 4 * 1024 ** 2:
                    raise ValueError('State file exceeds limit')
                data = json.load(tar.extractfile(member))
            if isinstance(data, dict):
                value = data.get('applied_release', data.get('release'))
                if isinstance(value, str) and re.fullmatch(RELEASE_ID, value) and value != 'current':
                    release = value
        except (DockerException, RequestException, OSError, ValueError, TypeError, KeyError, tarfile.TarError, RecursionError):
            # Never log personal state, daemon response text or parsing exceptions.
            pass
        finally:
            if chunks is not None and hasattr(chunks, 'close'):
                chunks.close()
        self.release_cache[instance_id] = (key, time.monotonic() + 5, release)
        return release

    def reconcile_gateway(self, instance_id, network=None, force=False):
        with self.state.instance_lock(instance_id):
            self.load(instance_id)  # A concurrent DELETE cannot resurrect a network.
            with self.gateway_lock:
                cached = self.gateway_cache
                if force or not cached or time.monotonic() >= cached[0]:
                    gateway = self.docker.containers.get(self.settings.gateway)
                    self.gateway_cache = (time.monotonic() + 5, gateway)
                else:
                    gateway = cached[1]
            connected = self.gateway_connections.get(instance_id)
            if network is None and connected and connected[0] == gateway.id and time.monotonic() < connected[1]:
                return
            network = network or self.get_resource(self.docker.networks, f'coding-net-{instance_id}', instance_id)
            if network is None:
                raise HTTPException(503, 'Managed instance network missing; rebuild the instance')
            self.owned(network, instance_id)
            network.reload()
            if gateway.id not in network.attrs.get('Containers', {}):
                try:
                    network.connect(gateway)
                except APIError:
                    # Another administrator may have attached this exact endpoint.
                    network.reload()
                    if gateway.id not in network.attrs.get('Containers', {}):
                        with self.gateway_lock:
                            self.gateway_cache = None
                        raise
            self.gateway_connections[instance_id] = (gateway.id, time.monotonic() + 5)

    def reconcile_all(self):
        with self.state.lock:
            ids = [key for key, value in self.state.data['instances'].items() if not value.get('deleted')]
        for instance_id in ids:
            if self.closing.is_set():
                break
            try:
                with self.state.instance_lock(instance_id):
                    self.load(instance_id)
                    container = self.container(instance_id)
                    if container:
                        container.update(restart_policy={'Name': 'unless-stopped'})
                        if container.status == 'running':
                            self.reconcile_gateway(instance_id)
            except (DockerException, RequestException, HTTPException, OSError):
                # Startup remains available; GET/start retries reconciliation.
                continue

    def list_instances(self):
        with self.state.lock:
            ids = [key for key, value in self.state.data['instances'].items() if not value.get('deleted')]
        records = []
        for instance_id in ids:
            try:
                records.append(self.record(instance_id))
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
        return records

    def prepare_home(self, record):
        instance_id = record['id']
        root = self.settings.data_root / 'users' / instance_id
        if root.is_symlink():
            raise HTTPException(409, 'User root must not be a symlink')
        marker = root / '.controller-owner'
        if root.exists():
            if not marker.is_file() or marker.is_symlink() or marker.read_text() != self.state.data['owner']:
                raise HTTPException(409, 'Existing personal directory is not owned by this controller; explicit migration required')
        else:
            if record.get('quota_initialized') or record.get('home_initialized'):
                raise HTTPException(409, 'Personal storage root is missing; restore retained data before retrying')
            root.mkdir(mode=0o755)
            atomic_write(marker, self.state.data['owner'].encode())
        if self.settings.quota_mode == 'development':
            name = f'coding-home-{instance_id}'
            volume = self.get_resource(self.docker.volumes, name, instance_id)
            if volume is None:
                if record.get('home_initialized'):
                    raise HTTPException(409, 'Personal home volume is missing; restore it before retrying')
                volume = self.docker.volumes.create(name=name, labels=self.labels(instance_id))
                self.owned(volume, instance_id)
            mount = Mount('/home/openchamber', name, type='volume', no_copy=True)
            if not record.get('home_initialized'):
                initializer_name = f'coding-home-init-{instance_id}'
                initializer = self.get_resource(self.docker.containers, initializer_name, instance_id)
                if initializer:
                    initializer.remove(force=True)
                initializer = self.docker.containers.create(
                    self.settings.image, name=initializer_name, labels=self.labels(instance_id),
                    entrypoint=['/bin/sh', '-c'], command=['chown 1000:1000 /home/openchamber && chmod 700 /home/openchamber'],
                    user='0:0', mounts=[mount], network_mode='none', read_only=True,
                    cap_drop=['ALL'], cap_add=['CHOWN', 'FOWNER'], security_opt=['no-new-privileges:true'],
                    mem_limit=64 * 1024 ** 2, memswap_limit=64 * 1024 ** 2,
                    nano_cpus=100000000, pids_limit=16, shm_size=8 * 1024 ** 2,
                    log_config=LogConfig(type='local', config={'max-size': '1m', 'max-file': '2'}))
                try:
                    initializer.start()
                    if initializer.wait(timeout=self.settings.docker_timeout)['StatusCode'] != 0:
                        raise HTTPException(503, 'Home volume initialization failed; check configured runtime shell/coreutils')
                    record['home_initialized'] = True
                    self.save(record)
                finally:
                    self.owned(initializer, instance_id).remove(force=True)
            return mount
        home = root / 'home'
        if home.is_symlink():
            raise HTTPException(409, 'Home must not be a symlink')
        if not home.exists():
            if record.get('quota_initialized'):
                raise HTTPException(409, 'Personal home is missing; restore it before retrying')
            home.mkdir(mode=0o700)
            os.chown(home, 1000, 1000)
        self.quota.provision(record, root, initialize=not record.get('quota_initialized'))
        record['quota_initialized'] = True
        self.save(record)
        return Mount('/home/openchamber', str(home), type='bind')

    def network(self, instance_id):
        name = f'coding-net-{instance_id}'
        network = self.get_resource(self.docker.networks, name, instance_id)
        if network is None:
            network = self.docker.networks.create(name, driver='bridge', labels=self.labels(instance_id))
            self.owned(network, instance_id)
        self.reconcile_gateway(instance_id, network=network, force=True)
        return network

    def ensure_container(self, record):
        instance_id = record['id']
        home = self.prepare_home(record)
        existing = self.container(instance_id)
        if existing:
            self.network(instance_id)
            existing.update(cpu_period=100000, cpu_quota=int(record['cpu'] * 100000),
                            mem_limit=record['memory_mb'] * 1024 ** 2,
                            memswap_limit=record['memory_mb'] * 1024 ** 2,
                            restart_policy={'Name': 'unless-stopped'})
            return existing
        network_name = f'coding-net-{instance_id}'
        had_network = self.get_resource(self.docker.networks, network_name, instance_id) is not None
        try:
            network = self.network(instance_id)
            source = self.settings.source_release_volume or str(self.settings.data_root / 'releases')
            release = Mount('/platform/releases', source, type='volume' if self.settings.source_release_volume else 'bind', read_only=True)
            env = dict(record['env'])
            env.update(OPENCHAMBER_UI_PASSWORD=record['backend_password'], OPENCHAMBER_HOST='0.0.0.0',
                       OPENCHAMBER_PORT='3000', HOME='/home/openchamber')
            return self.docker.containers.create(
                self.settings.image, name=f'coding-user-{instance_id}', hostname=f'coding-user-{instance_id}',
                labels=self.labels(instance_id), environment=env, mounts=[home, release],
                network=network.name, user='1000:1000', init=True, detach=True,
                cpu_period=100000, cpu_quota=int(record['cpu'] * 100000), mem_limit=record['memory_mb'] * 1024 ** 2,
                memswap_limit=record['memory_mb'] * 1024 ** 2, pids_limit=512,
                read_only=True, cap_drop=['ALL'], security_opt=['no-new-privileges:true'],
                tmpfs={'/tmp': 'rw,nosuid,nodev,size=268435456,mode=1777',
                       '/run': 'rw,nosuid,nodev,noexec,size=16777216,mode=755'},
                shm_size=64 * 1024 ** 2, log_config=LogConfig(type='local', config={'max-size': '10m', 'max-file': '3'}),
                restart_policy={'Name': 'unless-stopped'},
            )
        except Exception:
            # A timed-out create may have succeeded. Retain ambiguous containers and all homes.
            if not had_network:
                try:
                    if self.container(instance_id) is None:
                        self.remove_network(instance_id)
                except Exception:
                    pass
            raise

    def put(self, instance_id, spec):
        with self.state.instance_lock(instance_id):
            self.preflight()
            with self.state.lock:
                record = copy.deepcopy(self.state.data['instances'].get(instance_id))
                if record is None:
                    project_id = self.state.data['next_project_id']
                    if project_id > self.settings.project_id_end:
                        raise HTTPException(409, 'Reserved project ID range exhausted')
                    if self.settings.quota_mode == 'xfs':
                        self.quota.assert_available(project_id)
                    self.state.data['next_project_id'] += 1
                    record = {'id': instance_id, 'project_id': project_id,
                              'backend_password': secrets.token_urlsafe(32)}
                changes = spec.model_dump()
                if 'env' not in spec.model_fields_set:
                    changes['env'] = record.get('env', {})
                record.update(changes)
                record.pop('deleted', None)
                record.pop('error', None)
                self.save(record)  # Allocation survives any subsequent failure and is never reused.
            try:
                self.ensure_container(record)
            except Exception:
                record['error'] = 'Provisioning or limit update failed; personal data retained; retry after fixing preflight/resource conflict'
                self.save(record)
                raise
            self.save(record)
            return self.record(instance_id)

    def current_release(self):
        marker = self.settings.data_root / 'releases/current'
        return marker.read_text().strip() if marker.exists() else None

    def action(self, instance_id, action):
        with self.state.instance_lock(instance_id):
            self.release_cache.pop(instance_id, None)
            record = self.load(instance_id)
            try:
                if action != 'stop':
                    self.preflight()
                container = self.container(instance_id)
                if action == 'stop':
                    if container:
                        container.stop(timeout=10)
                        container.reload()
                        state = container.attrs.get('State', {})
                        record['stopped_run'] = {'id': container.id, 'started_at': state.get('StartedAt'),
                                                 'finished_at': state.get('FinishedAt')}
                else:
                    record.pop('stopped_run', None)
                    self.save(record)
                    if action == 'rebuild' and container:
                        container.stop(timeout=10)
                        container.remove()
                        container = None
                    if action == 'restart' and container:
                        container.stop(timeout=10)
                    container = self.ensure_container(record)
                    container.reload()
                    if container.status != 'running':
                        # Serialize controller release activation against Docker start.
                        with self.release_lock:
                            container.start()
                record.pop('error', None)
                self.save(record)
                return self.record(instance_id)
            except Exception:
                record['error'] = 'Lifecycle action failed; personal data retained; retry or rebuild after reconciliation'
                self.save(record)
                raise

    def remove_network(self, instance_id):
        network = self.get_resource(self.docker.networks, f'coding-net-{instance_id}', instance_id)
        if network:
            try:
                gateway = self.docker.containers.get(self.settings.gateway)
            except NotFound:
                gateway = None
            network.reload()
            if gateway and gateway.id in network.attrs.get('Containers', {}):
                network.disconnect(gateway)
            network.remove()  # Never force-disconnect unexpected foreign endpoints.

    def delete(self, instance_id):
        with self.state.instance_lock(instance_id):
            self.release_cache.pop(instance_id, None)
            self.gateway_connections.pop(instance_id, None)
            record = self.load(instance_id, include_deleted=True)
            container = self.container(instance_id)
            if container:
                container.stop(timeout=10)
                container.remove()
            self.remove_network(instance_id)
            record['deleted'] = True
            self.save(record)
            return {'id': instance_id, 'deleted': True, 'data_preserved': True}

    def stats(self, instance_id):
        with self.state.instance_lock(instance_id):
            record = self.load(instance_id)
            container = self.container(instance_id)
            result = {'cpu_percent': None, 'memory_bytes': None, 'memory_limit_bytes': None,
                      'disk_used_bytes': None, 'disk_limit_bytes': record['disk_gb'] * 1024 ** 3,
                      'disk_enforced': False, 'status': 'missing' if not container else
                      ('running' if container.status == 'running' else 'stopped')}
            if self.settings.quota_mode == 'xfs':
                try:
                    self.quota.preflight()
                    used, hard = self.quota.usage(record['project_id'])
                    result.update(disk_used_bytes=used, disk_limit_bytes=hard,
                                  disk_enforced=bool(record.get('quota_initialized') and hard > 0))
                except QuotaError:
                    pass
            if container and container.status == 'running':
                data = container.stats(stream=False)
                mem = data.get('memory_stats', {})
                result.update(memory_bytes=mem.get('usage'), memory_limit_bytes=mem.get('limit'))
                cpu, previous = data.get('cpu_stats', {}), data.get('precpu_stats', {})
                delta = cpu.get('cpu_usage', {}).get('total_usage', 0) - previous.get('cpu_usage', {}).get('total_usage', 0)
                system = cpu.get('system_cpu_usage', 0) - previous.get('system_cpu_usage', 0)
                count = cpu.get('online_cpus') or len(cpu.get('cpu_usage', {}).get('percpu_usage', []))
                if system > 0 and delta >= 0 and count:
                    result['cpu_percent'] = delta / system * count * 100
            return result

    def list_releases(self):
        with self.release_lock:
            releases = []
            for path in sorted((self.settings.data_root / 'releases').iterdir()):
                if not path.name.startswith('.') and path.is_dir() and not path.is_symlink() and (path / 'release.json').is_file():
                    releases.append({'id': path.name, 'created_at': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()})
            return {'current': self.current_release(), 'releases': releases}

    def create_release(self, spec):
        with self.release_lock:
            parent = self.settings.data_root / 'releases'
            target = parent / spec.id
            if target.exists() or target.is_symlink():
                raise HTTPException(409, 'Release ID is immutable and already exists')
            self.validate_config(spec.config)
            temporary = tempfile.mkdtemp(prefix='.pending-', dir=parent)
            staging = Path(temporary)
            try:
                atomic_write(staging / 'release.json', json.dumps(spec.model_dump(), allow_nan=False).encode(), 0o444)
                os.chmod(staging, 0o555)
                os.rename(staging, target)
                sync_directory(parent)
            finally:
                if staging.exists():
                    os.chmod(staging, 0o700)
                    shutil.rmtree(staging)
            return {'id': spec.id}

    def validate_config(self, config):
        """Read the exact configured runtime's schema without executing that image."""
        image_id = self.docker.images.get(self.settings.image).id
        validator = self.config_validators.get(image_id)
        if validator is None:
            validator_id = secrets.token_hex(16)
            container = self.docker.containers.create(
                image_id, name=f'coding-schema-{validator_id}', labels=self.labels(validator_id),
                network_mode='none', read_only=True, user='1000:1000', cap_drop=['ALL'],
                security_opt=['no-new-privileges:true'], mem_limit=128 * 1024 ** 2,
                memswap_limit=128 * 1024 ** 2, nano_cpus=100000000, pids_limit=16)
            try:
                chunks, _ = container.get_archive('/opt/coding-fleet/config.schema.json')
                archive = bytearray()
                for chunk in chunks:
                    archive.extend(chunk)
                    if len(archive) > 2 * 1024 * 1024:
                        raise HTTPException(503, 'Runtime configuration schema exceeds 2 MiB')
                with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                    member = tar.getmember('config.schema.json')
                    if not member.isfile() or member.size > 1024 * 1024:
                        raise HTTPException(503, 'Runtime configuration schema is not a bounded regular file')
                    schema = json.load(tar.extractfile(member))
                model_schema = {'$schema': 'https://json-schema.org/draft/2020-12/schema',
                                '$defs': {'Model': {'type': 'string'}}}
                registry = Registry().with_resource('https://models.dev/model-schema.json', Resource.from_contents(model_schema))
                Draft202012Validator.check_schema(schema)
                validator = Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
                self.config_validators[image_id] = validator
            finally:
                self.owned(container, validator_id).remove()
        if not validator.is_valid(config):
            raise HTTPException(422, 'Invalid OpenCode config for configured runtime image')

    def activate_release(self, release_id):
        from .models import ReleaseSpec
        with self.release_lock:
            path = self.settings.data_root / 'releases' / release_id
            if path.is_symlink() or not (path / 'release.json').is_file():
                raise HTTPException(404, 'Release not found')
            try:
                release = ReleaseSpec.model_validate_json((path / 'release.json').read_bytes())
                if release.id != release_id:
                    raise ValueError('mismatched ID')
            except ValueError:
                raise HTTPException(409, 'Stored release is invalid; active marker unchanged') from None
            self.validate_config(release.config)
            atomic_write(path.parent / 'current', (release_id + '\n').encode(), 0o444)
            return {'current': release_id}
